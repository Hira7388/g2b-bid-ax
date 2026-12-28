<#
노트북 서버에 main의 최신 코드를 반영한다. 실패하면 이전 커밋으로 되돌리고 다시 켠다.

  powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1            # 새 커밋이 있을 때만
  powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1 -Force     # 새 커밋이 없어도, 08:30 전후에도
  powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1 -SkipTests
  ... -RollbackTo <커밋>   # 이미 git pull을 했을 때: 실패하면 pull 전의 이 커밋으로 되돌린다

순서: 확인 -> 끄기 -> 코드 받기 -> 설치 -> ops.db 백업 -> 테스트 -> 켜기 -> 새 버전이 도는지 확인
#>
param(
    [switch]$Force,
    [switch]$SkipTests,
    [string]$RollbackTo = "",
    [string]$Api = "http://127.0.0.1:8000",
    [string]$Screen = "http://127.0.0.1:8501"
)
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }  # git·python의 한글 출력
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
$services = @(
    @{ Task = "g2b-ax-api";    Health = "$Api/health" },
    @{ Task = "g2b-ax-screen"; Health = "$Screen/_stcore/health" })

function Invoke-Step([string]$What, [scriptblock]$Command) {
    Write-Host "== $What"
    & $Command | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$What 실패(종료 코드 $LASTEXITCODE)" }
}

function Test-Up([string]$Url) {
    try { Invoke-RestMethod $Url -TimeoutSec 3 | Out-Null; return $true } catch { return $false }
}

function Wait-Until([scriptblock]$Condition, [int]$Seconds) {
    $end = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $end) { if (& $Condition) { return $true }; Start-Sleep -Milliseconds 500 }
    return $false
}

function Install-Packages { & $python -m pip install -q --disable-pip-version-check -e ".[dev,app]" -c constraints.txt }

function Start-Services {
    foreach ($s in $registered) {
        Start-ScheduledTask -TaskName $s.Task
        $health = $s.Health
        if (-not (Wait-Until { Test-Up $health } 60)) { throw "$($s.Task)이(가) 60초 안에 켜지지 않음: $health" }
        Write-Host "   켜짐: $($s.Task)"
    }
}

function Stop-Services {
    foreach ($s in $registered) {
        Stop-ScheduledTask -TaskName $s.Task
        $health = $s.Health
        if (-not (Wait-Until { -not (Test-Up $health) } 20)) {
            throw "$($s.Task)을(를) 껐는데 아직 응답함: 손으로 켠 창이 있으면 닫고 다시 실행하세요"
        }
    }
}

# --- 확인: 여기까지는 아무것도 바꾸지 않는다
$now = Get-Date
if (-not $Force -and $now.TimeOfDay -ge [TimeSpan]"08:20" -and $now.TimeOfDay -le [TimeSpan]"09:00") {
    throw "08:30 자동 실행과 겹칠 수 있습니다. 09:00 뒤에 하거나 -Force를 붙이세요"
}
if (-not (Test-Path $python)) { throw "가상환경이 없습니다: README의 설치 순서로 .venv를 만드세요" }
if ((git branch --show-current) -ne "main") { throw "main 브랜치가 아닙니다" }
if (git status --porcelain --untracked-files=no) { throw "커밋하지 않은 변경이 있습니다. 서버에서는 코드를 고치지 않습니다" }
Invoke-Step "원격 확인" { git fetch -q origin main }
$old = git rev-parse HEAD
if ($RollbackTo) {
    $old = git rev-parse --verify --quiet "$RollbackTo^{commit}"
    if ($LASTEXITCODE -ne 0) { throw "되돌릴 커밋을 찾을 수 없습니다: $RollbackTo" }
}
$new = git rev-parse origin/main
if ($old -eq $new -and -not $Force) { Write-Host "이미 최신입니다: $($old.Substring(0,7))"; exit 0 }
git merge-base --is-ancestor $old $new
if ($LASTEXITCODE -ne 0) { throw "서버의 main이 원격과 갈라졌습니다. 자동으로 고치지 않습니다" }
$registered = @($services | Where-Object { Get-ScheduledTask -TaskName $_.Task -ErrorAction SilentlyContinue })
foreach ($s in $services) {
    if ($registered.Task -contains $s.Task) { continue }
    # 손으로 켠 창은 끌 수 없다. 그대로 두면 옛 코드가 돌고 있는데 완료라고 알리게 된다
    if (Test-Up $s.Health) { throw "$($s.Task)이(가) 작업 스케줄러에 없는데 응답합니다. 손으로 켠 창을 닫고 다시 실행하세요" }
    Write-Host "   등록 안 됨, 건너뜀: $($s.Task)"
}

# --- 반영
try {
    Write-Host "== 끄기"
    Stop-Services
    Invoke-Step "코드 받기 $($old.Substring(0,7)) -> $($new.Substring(0,7))" { git merge -q --ff-only $new }
    Invoke-Step "의존성 설치" { Install-Packages }
    Invoke-Step "ops.db 백업" {
        & $python -c "from datetime import datetime; from g2b_ax.backup import backup_db; from g2b_ax.config import Settings; d = Settings.load().data_dir; print('  ', backup_db(d / 'ops.db', d / 'backups', datetime.now()) or 'ops.db 없음')"
    }
    if (-not $SkipTests) { Invoke-Step "테스트" { & $python -m pytest -q --no-header --tb=line --disable-warnings -p no:cacheprovider } }
    Write-Host "== 켜기"
    Start-Services
    if ($registered.Task -contains "g2b-ax-api") {
        $running = (Invoke-RestMethod "$Api/health").version
        if ($running -eq "unknown") { Write-Host "주의: API가 git을 찾지 못해 도는 버전을 확인하지 못했습니다" -ForegroundColor Yellow }
        elseif ($running -ne $new.Substring(0, 7)) { throw "도는 버전($running)이 받은 버전과 다릅니다" }
    }
} catch {
    Write-Host "!! 실패: $_" -ForegroundColor Red
    Write-Host "== 이전 버전으로 되돌리기: $($old.Substring(0,7))"
    foreach ($s in $registered) { Stop-ScheduledTask -TaskName $s.Task -ErrorAction SilentlyContinue }
    git reset -q --keep $old
    if ($LASTEXITCODE -ne 0) { Write-Host "!! 되돌리지 못했습니다. 서비스는 꺼져 있습니다. git status를 확인하세요" -ForegroundColor Red; exit 2 }
    if (Test-Path constraints.txt) { Install-Packages | Out-Host } else { & $python -m pip install -q -e ".[dev,app]" | Out-Host }
    if ($LASTEXITCODE -ne 0) { Write-Host "!! 이전 버전의 의존성을 설치하지 못했습니다. 서비스는 꺼져 있습니다" -ForegroundColor Red; exit 2 }
    try { Start-Services } catch { Write-Host "!! $_" -ForegroundColor Red; exit 2 }
    Write-Host "이전 버전으로 다시 켰습니다. 원인을 고친 뒤 다시 실행하세요"
    Write-Host "ops.db는 되돌리지 않았습니다. 데이터가 이상하면 위에 나온 백업으로 복구하세요"
    exit 1
}
if (-not (Test-Path ".streamlit\secrets.toml")) { Write-Host "주의: .streamlit\secrets.toml이 없어 결재함은 이 PC에서만 열립니다" -ForegroundColor Yellow }
Write-Host "완료: $($new.Substring(0,7)) $(git log -1 --format=%s)" -ForegroundColor Green
