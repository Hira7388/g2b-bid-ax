"""사람이 근거를 대조할 CSV를 만든다(성공 기준 5: 지어낸 근거 0건).  python scripts/make_evidence_check.py --split dev|eval

평가 때 저장된 LLM 응답 캐시만 읽는다(새로 호출하지 않는다). eval은 평가를 실행한 뒤에만 만들 수 있다.
코드의 근거 검증 결과는 넣지 않는다(사람이 따라가지 않게).
"""
import argparse
import csv
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from g2b_ax.config import ROOT, Settings  # noqa: E402
from g2b_ax.evaluate import EVAL_VERSION, RESULTS_PREFIX  # noqa: E402
from g2b_ax.llm import Judge, LlmCache  # noqa: E402
from g2b_ax.models import LlmJudgement, Notice  # noqa: E402
from g2b_ax.rules import apply_rules, load_profile, load_rules  # noqa: E402

COLUMNS = ["번호", "notice_id", "조건", "LLM 판정", "근거 필드", "인용 문구", "공고의 그 필드 값", "지어낸 근거(예/아니오)", "AI 요약", "요약에 지어낸 내용(참고, 예/아니오)", "메모"]


def pick(notices: list[Notice], judgements: dict[str, LlmJudgement], passed: set[str], n: int = 20, seed: int = 0) -> list[dict]:
    """근거(인용) n개를 뽑는다. 실제 파이프라인에서 나온 것(규칙 통과)을 먼저 쓰고, 모자라면 'LLM만'의 것으로 채운다."""
    rng = random.Random(seed)
    first, rest = [], []
    for notice in notices:
        j = judgements[notice.notice_id]
        for r in j.reasons:
            value = getattr(notice, r.field)
            row = {"notice_id": notice.notice_id, "조건": "규칙+LLM" if notice.notice_id in passed else "LLM만",
                   "LLM 판정": j.label, "근거 필드": r.field, "인용 문구": r.quote,
                   "공고의 그 필드 값": "" if value is None else str(value), "지어낸 근거(예/아니오)": "",
                   "AI 요약": j.summary, "요약에 지어낸 내용(참고, 예/아니오)": "", "메모": ""}
            (first if notice.notice_id in passed else rest).append(row)
    rng.shuffle(first)
    rng.shuffle(rest)
    return [{"번호": i} | row for i, row in enumerate((first + rest)[:n], 1)]


def _no_call(*_):
    return 400, ""  # 호출하지 않는다. 캐시에 없으면(평가 때 실패한 건) 근거 0개로 지나간다


def cached(judge: Judge, notices: list[Notice], profile) -> tuple[dict[str, LlmJudgement], int]:
    """저장된 응답만 모은다. 둘째 값은 저장된 응답이 없는 건수. 하나도 없으면 모델·프롬프트가 다른 것이므로 멈춘다."""
    judgements = {n.notice_id: judge.judge(n, profile) for n in notices}
    missing = sum(not j.ok for j in judgements.values())
    if missing == len(notices):
        raise SystemExit("저장된 LLM 응답이 하나도 없습니다. 평가 때와 모델·프롬프트·데이터 폴더가 같은지 확인하세요.")
    return judgements, missing


def safe(value):
    """엑셀이 수식으로 실행하지 않게 한다."""
    return "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--split", choices=["dev", "eval"], required=True)
    a = ap.parse_args()
    if a.split == "eval" and not list((ROOT / "docs" / "eval").glob(f"{RESULTS_PREFIX}*.md")):
        print("평가용 결과가 아직 없습니다. 동결과 평가를 먼저 하세요.", file=sys.stderr)
        return 2
    from run_eval import load_split

    s = Settings.load()
    out = s.data_dir / "exports" / f"evidence_check_{a.split}_{EVAL_VERSION}.csv"
    cache = s.data_dir / f"llm_cache_{a.split}.db"
    if out.exists():
        print(f"이미 있습니다(덮어쓰지 않음): {out}", file=sys.stderr)
        return 2
    if not cache.exists():
        print(f"저장된 LLM 응답이 없습니다: {cache}", file=sys.stderr)
        return 2
    _, _, notices = load_split(s, a.split)
    profile, rules = load_profile(), load_rules()
    judge = Judge(s.gemini_model, s.temperature, _no_call, cache=LlmCache(cache))
    judgements, missing = cached(judge, notices, profile)
    rows = pick(notices, judgements, {n.notice_id for n in notices if apply_rules(n, rules).decision == "pass"})
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows({k: safe(v) for k, v in row.items()} for row in rows)
    counts = ", ".join(f"{k} {sum(r['조건'] == k for r in rows)}건" for k in ("규칙+LLM", "LLM만"))
    print(f"근거 {len(rows)}건({counts}), 저장된 응답이 없는 공고 {missing}건: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
