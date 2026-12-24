"""평가: 세 조건의 지표, Wilson 구간, 쌍체 부트스트랩, 그리고 평가용(eval) 1회 실행 잠금.

잠금은 실수와 무인 반복 실행을 막기 위한 것이다. 사용자가 일부러 커밋을 고치거나 기록을 지우면 막지 못한다.
"""
import hashlib
import json
import math
import random
import subprocess
import time
from datetime import datetime
from pathlib import Path

from .models import Notice, ReviewItem
from .review_queue import final_label
from .rules import apply_rules, Rules
from .sampling import eval_ids_hash

POSITIVE = "지원 검토"
LABELS = {"지원 검토", "제외", "애매"}
CRITERIA = "docs/eval/success_criteria.md"
MANIFEST = "docs/eval/lock_manifest.json"
EVAL_IDS_FILE = "docs/eval/eval_ids.sha256"
EVAL_VERSION = "v2"  # 버전마다 새 평가용 데이터로 1회. 이전 버전의 기록(v1: eval_runs.json, results-<해시>.md)은 남긴다
RUNS_FILE = f"eval_runs_{EVAL_VERSION}.json"
RESULTS_PREFIX = f"results-{EVAL_VERSION}-"
STATIC_FROZEN = [
    "src/g2b_ax/config.py", "src/g2b_ax/models.py", "src/g2b_ax/collector.py", "src/g2b_ax/normalize.py",
    "src/g2b_ax/store.py", "src/g2b_ax/rules.py", "src/g2b_ax/llm.py", "src/g2b_ax/evidence.py",
    "src/g2b_ax/review_queue.py", "src/g2b_ax/sampling.py", "src/g2b_ax/eligibility.py", "src/g2b_ax/evaluate.py", "scripts/run_eval.py",
    "docs/eval/label_criteria.md",
]


# ---------- 통계 ----------
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """비율 k/n의 Wilson 95% 구간. n=0이면 None."""
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    center = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, center - half), min(1.0, center + half)


def f1_score(gold: list[str], pred: list[str], positive: str = POSITIVE) -> float:
    tp = sum(g == positive and p == positive for g, p in zip(gold, pred))
    fp = sum(g != positive and p == positive for g, p in zip(gold, pred))
    fn = sum(g == positive and p != positive for g, p in zip(gold, pred))
    return 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.0


def paired_bootstrap_f1_diff(gold: list[str], pred_a: list[str], pred_b: list[str], *,
                             n_boot: int = 1000, seed: int = 20261226) -> tuple[float, float, float]:
    """F1(A) - F1(B)의 점추정과 95% 구간. 같은 표본 항목을 짝으로 다시 뽑는다(복원추출)."""
    rng = random.Random(seed)
    n = len(gold)
    diffs = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        g = [gold[i] for i in idx]
        diffs.append(f1_score(g, [pred_a[i] for i in idx]) - f1_score(g, [pred_b[i] for i in idx]))
    diffs.sort()
    point = f1_score(gold, pred_a) - f1_score(gold, pred_b)
    return point, diffs[int(0.025 * n_boot)], diffs[int(0.975 * n_boot) - 1]


def class_metrics(gold: list[str], pred: list[str]) -> dict:
    tp = sum(g == POSITIVE and p == POSITIVE for g, p in zip(gold, pred))
    pred_pos = sum(p == POSITIVE for p in pred)
    gold_pos = sum(g == POSITIVE for g in gold)
    n = len(gold)
    return {
        "precision": (tp, pred_pos), "recall": (tp, gold_pos), "f1": f1_score(gold, pred),
        "ambiguous": (sum(p == "애매" for p in pred), n),
    }


# ---------- 조건별 예측 ----------
def rules_only_labels(notices: list, rules: Rules) -> dict[str, str]:
    return {n.notice_id: (POSITIVE if apply_rules(n, rules).decision == "pass" else "제외") for n in notices}


def evaluate(gold: dict[str, str], conditions: dict[str, dict[str, str]], items: list[ReviewItem],
             llm_stats: dict | None = None, seed: int = 20261226) -> dict:
    """gold: id->정답 라벨. conditions: 조건 이름 -> (id->예측 라벨). items: 규칙+LLM 결과(전결/결재함 계산용)."""
    ids = sorted(gold)
    g = [gold[i] for i in ids]
    out = {"n": len(ids), "base_rate": (sum(x == POSITIVE for x in g), len(g)), "conditions": {}, "llm_stats": llm_stats or {}}
    for name, pred in conditions.items():
        out["conditions"][name] = class_metrics(g, [pred[i] for i in ids])
    by_id = {it.notice_id: it for it in items}
    auto = [by_id[i] for i in ids if by_id[i].route == "auto"]
    queue = [by_id[i] for i in ids if by_id[i].route == "queue"]
    wrong_auto = [it for it in auto if final_label(it) != gold[it.notice_id]]
    missed = [i for i in ids if gold[i] == POSITIVE and by_id[i].route == "auto" and final_label(by_id[i]) != POSITIVE]
    out["human_burden"] = (len(queue), len(ids))
    out["auto_wrong"] = (len(wrong_auto), len(auto))
    out["missed_support"] = (len(missed), sum(x == POSITIVE for x in g))
    if "규칙+LLM" in conditions and "규칙만" in conditions:
        out["f1_diff_rules_llm_vs_rules"] = paired_bootstrap_f1_diff(g, [conditions["규칙+LLM"][i] for i in ids],
                                                                      [conditions["규칙만"][i] for i in ids], seed=seed)
    if "규칙+LLM" in conditions and "LLM만" in conditions:
        out["f1_diff_rules_llm_vs_llm"] = paired_bootstrap_f1_diff(g, [conditions["규칙+LLM"][i] for i in ids],
                                                                    [conditions["LLM만"][i] for i in ids], seed=seed)
    return out


def _ratio(kn: tuple[int, int]) -> str:
    k, n = kn
    ci = wilson(k, n)
    return f"{k}/{n}" + (f" [{ci[0]:.2f}~{ci[1]:.2f}]" if ci else " [구간 없음]")


def format_report(r: dict, title: str = "평가 결과") -> str:
    lines = [f"# {title}", "", f"- 표본 {r['n']}건, '지원 검토' 기저 비율(표본 기준, 모집단 비율 아님): {_ratio(r['base_rate'])}", "",
             "| 조건 | 정밀도 | 재현율 | F1 | 애매 비율 |", "|---|---|---|---|---|"]
    for name, m in r["conditions"].items():
        lines.append(f"| {name} | {_ratio(m['precision'])} | {_ratio(m['recall'])} | {m['f1']:.2f} | {_ratio(m['ambiguous'])} |")
    lines += ["", f"- 사람이 봐야 하는 건수(결재함): {_ratio(r['human_burden'])}",
              f"- 전결 처리된 공고 중 틀린 건수: {_ratio(r['auto_wrong'])}",
              f"- 놓친 '지원 검토'(정답 지원 검토인데 전결로 제외): {_ratio(r['missed_support'])}"]
    for key, other in (("f1_diff_rules_llm_vs_rules", "규칙만"), ("f1_diff_rules_llm_vs_llm", "LLM만")):
        if key in r:
            p, lo, hi = r[key]
            verdict = "구간이 0을 포함하므로 이 표본에서는 구별 불가" if lo <= 0 <= hi else "구간이 0을 포함하지 않음"
            lines.append(f"- F1 차이(규칙+LLM 빼기 {other}), 쌍체 부트스트랩 95%: {p:+.2f} [{lo:+.2f}, {hi:+.2f}] → {verdict}")
    lines += ["", "읽는 법: 정답이나 예측이 '애매'인 경우는 '지원 검토'가 아니므로 정밀도·재현율의 맞힌 수(TP)로 세지 않는다. "
              "'LLM만' 조건은 규칙 없이 LLM만 부른다. 금액·취소공고·참가지역은 규칙과 같은 정보와 기준을 프롬프트로 받고, 분류명(ICT 서비스) 조건은 규칙에만 있다. "
              "결재함 항목은 사람이 정하기 전까지 '애매'로 센다(사람의 결정은 '사람이 봐야 하는 건수'로 따로 보고)."]
    if r["llm_stats"]:
        lines += ["", "LLM 호출 기록: " + ", ".join(f"{k}={v}" for k, v in r["llm_stats"].items())]
    return "\n".join(lines) + "\n"


# ---------- 잠금 ----------
class LockError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("평가용 실행 잠금 위반:\n- " + "\n- ".join(problems))
        self.problems = problems


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")


def _committed_and_clean(repo: Path, rel: str) -> tuple[bool, str]:
    """파일이 HEAD에 커밋돼 있고 작업 트리 내용이 HEAD와 같은지. status가 아니라 내용 해시로 비교한다
    (assume-unchanged 같은 설정으로 변경을 숨기는 것을 막는다)."""
    if not (repo / rel).exists():
        return False, f"{rel}가 없음"
    head = _git(repo, "rev-parse", f"HEAD:{rel}")
    if head.returncode != 0:
        return False, f"{rel}가 커밋되지 않음"
    work = _git(repo, "hash-object", "--", rel).stdout.strip()
    if work != head.stdout.strip():
        return False, f"{rel}에 커밋되지 않은 변경이 있음"
    return True, ""


def _commit_time(repo: Path, rel: str) -> int:
    ts = _git(repo, "log", "-1", "--format=%ct", "--", rel).stdout.strip()
    return int(ts) if ts else 0


def sha256_file(path: Path) -> str:
    """줄바꿈(CRLF/LF) 차이로 환경마다 해시가 달라지지 않게 정규화해서 해시한다."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def frozen_files(repo: Path) -> list[str]:
    """동결 대상: 고정 목록 + config의 프롬프트·규칙·프로필 전부(없어진 파일은 건너뛴다)."""
    files = {f for f in STATIC_FROZEN if (repo / f).exists()}
    for pat in ("config/prompts/*.md", "config/*.yaml"):
        files |= {p.relative_to(repo).as_posix() for p in repo.glob(pat)}
    return sorted(files)


def eval_gold_hash(gold: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(sorted(gold.items()), ensure_ascii=False).encode("utf-8")).hexdigest()


def notices_hash(notices: list[Notice]) -> str:
    blob = "\n".join(n.model_dump_json() for n in sorted(notices, key=lambda n: n.notice_id))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_extra(gold: dict[str, str], notices: list[Notice]) -> dict:
    """동결할 때와 실행할 때 같은 방식으로 만든다: 평가용 정답 라벨과 평가용 공고 내용의 해시."""
    return {"eval_gold_sha256": eval_gold_hash(gold), "eval_notices_sha256": notices_hash(notices)}


def build_manifest(repo: Path, model: str, temperature: float, files: list[str] | None = None,
                   extra: dict | None = None) -> dict:
    files = frozen_files(repo) if files is None else files
    return {"files": {f: sha256_file(repo / f) for f in files}, "model": model, "temperature": temperature,
            "extra": extra or {}}  # extra: 평가용 정답 라벨 해시, 평가용 공고(스냅샷) 해시


def manifest_hash(manifest: dict) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _prior_runs(repo: Path, data_dir: Path) -> list[str]:
    found = []
    if (Path(data_dir) / RUNS_FILE).exists():
        found.append(f"{Path(data_dir) / RUNS_FILE}(실행 시작 또는 완료 기록)")
    found += [p.name for p in (repo / "docs/eval").glob(f"{RESULTS_PREFIX}*.md")]
    return found


def freeze(repo: Path, model: str, temperature: float, files: list[str] | None = None, extra: dict | None = None,
           data_dir: Path | None = None) -> str:
    """동결: 현재 파일 해시를 lock_manifest.json에 쓴다. 이미 평가용 실행이 있으면 재동결을 거부한다."""
    if data_dir is not None and (prior := _prior_runs(repo, data_dir)):
        raise LockError([f"이미 평가용 실행 기록이 있어 재동결할 수 없음: {', '.join(prior)}"])
    m = build_manifest(repo, model, temperature, files, extra)
    (repo / MANIFEST).parent.mkdir(parents=True, exist_ok=True)
    (repo / MANIFEST).write_text(json.dumps(m, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest_hash(m)


def check_lock(repo: Path, data_dir: Path, eval_ids: list[str], model: str, temperature: float,
               now: float | None = None, extra: dict | None = None) -> str:
    """평가용 실행 전 점검 4가지. 어기면 모든 문제를 모아 LockError. 통과하면 manifest 해시를 돌려준다."""
    now = time.time() if now is None else now
    problems: list[str] = []
    # 1. 성공 기준이 커밋돼 있고, 동결(manifest) 커밋과 이번 실행보다 앞선다
    ok, why = _committed_and_clean(repo, CRITERIA)
    if not ok:
        problems.append(f"(1) 성공 기준: {why}")
    else:
        ts = _commit_time(repo, CRITERIA)
        if not ts or ts >= now:
            problems.append("(1) 성공 기준 커밋 시각이 이번 실행보다 앞서지 않음")
        elif (repo / MANIFEST).exists() and ts > _commit_time(repo, MANIFEST):
            problems.append("(1) 성공 기준이 동결 커밋보다 늦게 커밋됨(기준은 동결 전에 정해야 함)")
    # 2. 동결 manifest: 커밋돼 있고, 필수 동결 대상을 모두 담고, 현재 파일·모델·온도·라벨·공고와 일치
    mh = ""
    ok, why = _committed_and_clean(repo, MANIFEST)
    if not ok:
        problems.append(f"(2) 동결 manifest: {why}")
    else:
        saved = json.loads((repo / MANIFEST).read_text(encoding="utf-8"))
        mh = manifest_hash(saved)
        missing = sorted(set(frozen_files(repo)) - set(saved.get("files", {})))
        if missing:
            problems.append("(2) manifest에 빠진 동결 대상: " + ", ".join(missing))
        current = build_manifest(repo, model, temperature, list(saved.get("files", {})), extra)
        if current != saved:
            diff = [f for f in saved.get("files", {}) if saved["files"][f] != current["files"].get(f)]
            if saved.get("model") != model or saved.get("temperature") != temperature:
                diff.append("model/temperature")
            if saved.get("extra") != current["extra"]:
                diff.append("정답 라벨 또는 평가용 공고(extra)")
            problems.append("(2) 동결 이후 바뀐 항목: " + ", ".join(diff))
    # 3. 평가용 ID 목록 해시
    ok, why = _committed_and_clean(repo, EVAL_IDS_FILE)
    if not ok:
        problems.append(f"(3) 평가용 ID 해시: {why}")
    elif (repo / EVAL_IDS_FILE).read_text(encoding="utf-8").strip() != eval_ids_hash(eval_ids):
        problems.append("(3) 라벨 CSV의 평가용 공고 ID가 커밋된 해시와 다름")
    # 4. 이전 평가용 실행 기록 없음(시작 표식 포함, 결과 문서는 해시와 무관하게 전부)
    if prior := _prior_runs(repo, data_dir):
        problems.append("(4) 이전 평가용 실행 기록이 있음: " + ", ".join(prior))
    if problems:
        raise LockError(problems)
    return mh


def check_dev_run(run_ids: list[str], eval_ids: list[str], repo: Path | None = None) -> None:
    """개발용 실행이 평가용 공고를 건드리면 거부한다. 평가용 ID 해시가 커밋돼 있으면 라벨 시트의 split을
    바꿔 평가용 공고를 개발용으로 위장한 경우도 거부한다."""
    problems = []
    hit = sorted(set(run_ids) & set(eval_ids))
    if hit:
        problems.append(f"개발용 실행에 평가용 공고 {len(hit)}건이 섞여 있음(예: {hit[0]})")
    if repo is not None and (repo / EVAL_IDS_FILE).exists():
        if (repo / EVAL_IDS_FILE).read_text(encoding="utf-8").strip() != eval_ids_hash(eval_ids):
            problems.append("라벨 시트의 평가용 공고 ID가 커밋된 해시와 다름(split을 바꿔 위장했는지 확인)")
    if problems:
        raise LockError(problems)


def mark_started(data_dir: Path, mh: str, at: datetime | None = None) -> None:
    """잠금 통과 직후, 첫 LLM 호출 전에 실행 시작을 기록한다. 도중에 죽어도 재실행이 막힌다."""
    runs = Path(data_dir) / RUNS_FILE
    runs.parent.mkdir(parents=True, exist_ok=True)
    runs.write_text(json.dumps({"manifest": mh, "status": "started", "at": (at or datetime.now()).isoformat()},
                               ensure_ascii=False), encoding="utf-8")


def record_run(repo: Path, data_dir: Path, mh: str, report_md: str, at: datetime | None = None) -> None:
    """결과 문서를 쓰고 실행 기록을 완료로 바꾼다."""
    (repo / f"docs/eval/{RESULTS_PREFIX}{mh[:12]}.md").write_text(report_md, encoding="utf-8")
    runs = Path(data_dir) / RUNS_FILE
    runs.parent.mkdir(parents=True, exist_ok=True)
    runs.write_text(json.dumps({"manifest": mh, "status": "done", "at": (at or datetime.now()).isoformat()},
                               ensure_ascii=False), encoding="utf-8")
