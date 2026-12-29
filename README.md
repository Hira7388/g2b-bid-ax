# g2b-bid-ax — 입찰 전결

나라장터 용역 입찰공고를 매일 모아 규칙과 LLM으로 판정하고, 사람이 봐야 할 것만 결재함에 남기는 도구다. 1인 프로젝트이며 회사 1곳(팀 1개)의 사내 사용을 가정한다. 회사 프로필은 가상이다.

```
n8n(매일 08:30) → Python API → 나라장터 수집 → 규칙 → Gemini 판정 → 근거 검증 → Slack 알림
                                                                          └→ 결재함 화면(동의·수정)
```

- **전결(자동 처리)**: 규칙으로 제외했거나, LLM이 `지원 검토`라고 했고 인용한 근거가 공고 값과 일치한 것
- **결재함(사람 확인)**: 규칙을 통과한 나머지. LLM 호출이 실패해도 여기로 온다
- **결정**: 정한 공고는 잠기고 `결정 바꾸기`로만 고친다(이력이 남는다). `보류`는 결재 대기에 남는다
- **규칙 제외**: 취소공고, 금액 범위 밖, 참가 불가 지역, 분류가 `ICT 서비스`가 아니고 제목에 SW 단어도 없는 공고

- 문서: [기획서](docs/입찰전결_기획서_v3.0.pdf), [상세 설계서](docs/입찰전결_상세설계서_v3.0.pdf), [공개 로드맵](docs/ROADMAP.md), [보안 정책](SECURITY.md)

## 규칙만, LLM만, 규칙+LLM 비교

사람이 라벨을 붙인 공고 100건을 동결한 조건에서 1회 실행한 결과다(두 번째 버전).

| 지표 | 규칙만 | LLM만 | 규칙+LLM |
|---|---|---|---|
| `지원 검토` F1 | 0.48 | 0.78 | 0.80 |
| LLM 호출 | 0 | 100 | 54 |

- `규칙+LLM`: 놓친 지원 검토 0/17, 전결 중 틀린 비율 7/69(10.1%, 목표 10% 이하에 미달), 사람이 볼 비율 31%
- `LLM만`과의 F1 차이는 95% 구간 [+0.00, +0.07]로 구별할 수 없다. 규칙을 앞에 두는 이득은 호출 수가 적다는 것과 확정 조건을 빠짐없이 적용한다는 것이다
- 첫 번째 버전은 분류명 조건 때문에 지원 검토 2건을 놓쳤고 전결 오류가 13.4%였다. 오류를 고친 뒤 새 표본으로 다시 쟀다
- 한계: 라벨러 1명, 프로필 1개, 표본이 작다

- 기록: [성공 기준](docs/eval/success_criteria.md), [실행 정책](docs/eval/run_policy.md), [라벨 기준](docs/eval/label_criteria.md), [v1 결과](docs/eval/results-4576e1c11a52.md), [v2 결과](docs/eval/results-v2-22dc7f900e9f.md), [담당자용 요약](docs/eval/summary.md), [Before/After 시간 기록](docs/eval/time_record.md)
- 설계: [구조](docs/design/architecture.md), [API 필드](docs/design/api-fields.md), [결정 기록](docs/adr/README.md)

`docs/eval/lock_manifest.json`의 해시는 비공개 작업 저장소의 파일 기준이라, 공개본에서 정리한 파일과는 일부가 다르다.

## 설치

Python 3.12 이상이 필요하다(확인한 버전은 3.14). 테스트는 네트워크와 키 없이 돌아간다.

```bash
git clone https://github.com/Hira7388/g2b-bid-ax.git
cd g2b-bid-ax
python -m venv .venv
```

가상환경을 켠다. Windows PowerShell은 `.venv\Scripts\Activate.ps1`, macOS·Linux는 `source .venv/bin/activate`.

```bash
pip install -e ".[dev,app]" -c constraints.txt
python -m pytest -q
```

## 설정

`.env.example`을 `.env`로 복사해 값을 채운다.

| 키 | 필요 | 어디서 |
|---|---|---|
| `G2B_SERVICE_KEY` | 수집할 때 | 공공데이터포털 개발계정의 일반 인증키(Decoding) |
| `GEMINI_API_KEY` | 판정할 때 | Google AI Studio |
| `SLACK_WEBHOOK_URL` | 선택 | Slack 수신 웹훅. 비우면 전송하지 않는다 |
| `API_TOKEN` | API 사용 시 필수 권장 | 직접 정한 32자 이상 무작위 문자열. 넣으면 API의 POST에 `X-Token` 헤더가 필요하다(현재 버전은 127.0.0.1 전용, 외부 공개 금지) |
| `SCREEN_URL` | 선택 | 결재함 화면의 https 주소. 넣으면 Slack 알림에 "결재함 열기" 링크가 붙는다 |
| `G2B_DATA_DIR` | 선택 | 데이터 폴더. 비우면 저장소의 `data/` |

회사 프로필은 `config/profile.p1.yaml`, 규칙은 `config/rules.v1.yaml`, 판정 프롬프트는 `config/prompts/judge.v1.md`다. 화면의 `회사 소개` 탭에서 금액·지역·하는 일을 바꿀 수도 있다.

## 실행

```bash
python -m g2b_ax.run_daily --no-slack                            # 새 공고를 수집·판정(Slack 전송만 끔)
python -m uvicorn g2b_ax.api:app --host 127.0.0.1 --port 8000    # n8n이 호출하는 API
streamlit run app/streamlit_app.py --server.address 127.0.0.1    # 결재함 화면
python -m g2b_ax.mcp_server                                      # MCP 서버(stdio)
```

`run_daily`는 처리한 공고를 운영 DB에 저장해 다음 실행에서 뺀다. 시험할 때는 `G2B_DATA_DIR`를 다른 폴더로 지정한다. 자동 실행은 [`workflows/`](workflows/README.md)를 본다.

## 평가를 직접 해 보려면

공고 스냅샷과 라벨은 저장소에 없으므로 위 수치를 그대로 재현할 수는 없다. 평가 코드는 다음 순서로 쓴다.

1. `G2B_DATA_DIR`에 `snapshot.db`(`g2b_ax.store.build_snapshot`)를 만들고 `python scripts/collect_regions.py`로 지역을 받는다
2. `python scripts/make_label_set.py`로 표본을 뽑고 `streamlit run app/label_app.py`로 라벨을 붙인다
3. `python scripts/run_eval.py --split dev`
4. 성공 기준(`docs/eval/success_criteria.md`)과 평가용 ID 해시(`docs/eval/eval_ids.sha256`)를 커밋하고, `bash scripts/freeze_eval.sh` 뒤 `lock_manifest.json`을 커밋한다
5. `python scripts/run_eval.py --split eval` (1회)

`docs/eval/`에 남아 있는 결과 파일이 있으면 잠금이 실행을 거부한다. 자신의 데이터로 평가하려면 `src/g2b_ax/evaluate.py`의 `EVAL_VERSION`을 올린다.

## 보안과 한계

- 현재 버전은 1인·소팀 로컬(`127.0.0.1`) 운영 기준이다. API 포트(`8000`)는 외부 인터넷에 직접 노출하지 말고, API 사용 시 32자 이상의 `API_TOKEN` 설정을 권장한다(자세한 내용은 [SECURITY.md](SECURITY.md) 참고)
- 키와 웹훅 주소는 저장소에 두지 않는다
- 판정할 때 공고 항목과 회사 소개가 Gemini API로 전송된다. 사내 비밀은 회사 소개에 적지 않는다
- API와 화면은 `127.0.0.1`에만 연다
- 팀 로그인(Google OAuth)은 선택이다. `.streamlit/secrets.toml.example`을 `secrets.toml`로 복사해 채우면 켜지고, 허용한 이메일만 들어오며 결정한 사람이 남는다. 파일이 없으면 로그인 없는 로컬 모드이고 다른 PC에서 온 접속은 막는다([ADR-0012](docs/adr/0012-team-login-google-oidc.md), [ADR-0013](docs/adr/0013-laptop-as-server.md))
- 근거 검증은 인용이 공고에 실제로 있는지만 본다. 판정이 맞는지는 보장하지 않으므로 원문을 확인한다
- 판정은 첨부 파일을 읽지 않는다. 결재함·자동 지원 검토에서 버튼을 누르면 그 첨부(hwpx·pdf) 1개의 글자를 화면에 보여 준다([ADR-0011](docs/adr/0011-attachment-on-demand.md)). hwp와 스캔 문서는 직접 열어야 한다
- 팀 1개, 용역 공고만 다룬다

## 데이터

조달청 나라장터 입찰공고정보서비스(공공데이터포털)를 각자의 키로 호출한다. 공고 데이터는 배포하지 않는다.

## 라이선스

MIT
