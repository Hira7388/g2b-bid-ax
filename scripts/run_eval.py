"""세 조건(규칙만 / LLM만 / 규칙+LLM)을 라벨 CSV와 비교해 지표를 낸다.

  python scripts/run_eval.py --split dev    # 개발용 20건: 프롬프트·규칙을 고치는 데 쓴다. 잠금 없음, 결과는 data 폴더에만 저장
  python scripts/run_eval.py --split eval   # 평가용 100건: 잠금 4가지를 통과해야 하고 한 번만 실행된다(도중에 죽어도 재실행 불가)

라벨 시트는 저장소 밖(`G2B_DATA_DIR/labels/label_sheet.csv`). 비어 있는 라벨이 있으면 실행하지 않는다.
참가가능지역은 고정 스냅샷과 따로 `G2B_DATA_DIR/regions_snapshot.json`에서 읽어 붙인다(scripts/collect_regions.py).
라벨은 업무 내용만 판단한다. 참가 불가 지역이거나 금액 범위 밖인 공고는 라벨 시트를 고치지 않고 정답을 "제외"로 계산한다.
"""
import argparse
import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from g2b_ax import eligibility  # noqa: E402
from g2b_ax.config import ROOT, Settings  # noqa: E402
from g2b_ax.evaluate import (LABELS, LockError, build_extra, check_dev_run, check_lock, evaluate,  # noqa: E402
                             format_report, mark_started, record_run, rules_only_labels)
from g2b_ax.llm import Judge, LlmCache, gemini_transport  # noqa: E402
from g2b_ax.review_queue import final_label, process_all, suggested_label  # noqa: E402
from g2b_ax.rules import load_profile, load_rules  # noqa: E402
from g2b_ax.store import connect, load_all  # noqa: E402

LABEL_COL = "라벨(지원 검토/제외/애매)"
REGIONS_FILE = "regions_snapshot.json"


def read_labels(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_snapshot(data_dir: Path) -> list:
    """고정 스냅샷 공고에 참가가능지역을 붙인다. 지역 파일이 없으면 멈춘다(지역 없이 조용히 평가하지 않게)."""
    path = data_dir / REGIONS_FILE
    if not path.exists():
        raise SystemExit(f"지역 파일이 없습니다: {path} (python scripts/collect_regions.py)")
    regions = json.loads(path.read_text(encoding="utf-8"))["regions"]
    return eligibility.attach(load_all(connect(data_dir / "snapshot.db", read_only=True)), regions, [])


def code_gold(labels: dict[str, str], notices: list, rules) -> dict[str, str]:
    """업무 내용 라벨에 코드로 정해지는 조건(참가 지역, 금액 범위)을 적용한 정답. 금액이 없으면 적용하지 않는다."""
    out = dict(labels)
    for n in notices:
        price = n.estimated_price
        out_of_price = price is not None and ((rules.price_min is not None and price < rules.price_min)
                                              or (rules.price_max is not None and price > rules.price_max))
        if out_of_price or eligibility.region_status(n, rules.regions) == "excluded":
            out[n.notice_id] = "제외"
    return out


def region_reference(gold: dict[str, str], notices: list, company_regions: list[str], conditions: dict, items: list) -> str:
    """참고 수치: 지역만으로 정답이 정해지는 참가 불가 공고를 뺀 표. 성공 기준 판정에는 쓰지 않는다."""
    out = {n.notice_id for n in notices if eligibility.region_status(n, company_regions) == "excluded"}
    rest = {nid: label for nid, label in gold.items() if nid not in out}
    if not out or not rest:
        return ""
    return "\n" + format_report(evaluate(rest, conditions, items), f"참고: 참가 불가 {len(out)}건 제외(성공 기준 판정에는 쓰지 않음)")


def load_split(s: Settings, split: str):
    rows = read_labels(s.data_dir / "labels" / "label_sheet.csv")
    eval_ids = [r["notice_id"] for r in rows if r["split"] == "eval"]
    mine = [r for r in rows if r["split"] == split]
    bad = [r["번호"] for r in mine if r[LABEL_COL].strip() not in LABELS]
    if bad:
        raise SystemExit(f"라벨이 비었거나 올바르지 않은 행(번호): {bad}")
    gold = {r["notice_id"]: r[LABEL_COL].strip() for r in mine}
    by_id = {n.notice_id: n for n in load_snapshot(s.data_dir)}
    notices = [by_id[i] for i in gold]
    return eval_ids, code_gold(gold, notices, load_rules()), notices


def judge_once(notices, profile, rules, judge):
    """공고마다 LLM을 한 번만 부르고 두 조건('LLM만', '규칙+LLM')이 같은 응답을 쓴다. 실패한 건도 다시 부르지 않는다(평가 정책)."""
    judged = {n.notice_id: judge.judge(n, profile) for n in notices}  # 규칙을 건너뛰고 전부 호출

    class Reuse:
        def judge(self, notice, _profile):
            return judged[notice.notice_id]

    return {nid: j.label for nid, j in judged.items()}, process_all(notices, profile, rules, Reuse())


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # 한글 콘솔(cp949)에서도 보고서가 깨지거나 죽지 않게
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--split", choices=["dev", "eval"], required=True)
    a = ap.parse_args()
    s = Settings.load()
    eval_ids, gold, notices = load_split(s, a.split)

    mh = None
    try:
        if a.split == "eval":
            mh = check_lock(ROOT, s.data_dir, eval_ids, s.gemini_model, s.temperature, extra=build_extra(gold, notices))
        else:
            check_dev_run(list(gold), eval_ids, repo=ROOT)
    except LockError as e:
        print(e, file=sys.stderr)
        return 2

    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        print("GEMINI_API_KEY 없음", file=sys.stderr)
        return 1
    if a.split == "eval":
        mark_started(s.data_dir, mh)  # 첫 호출 전에 표식을 남긴다: 도중에 죽어도 같은 상태로 다시 돌릴 수 없다

    rules, profile = load_rules(), load_profile()
    judge = Judge(s.gemini_model, s.temperature, gemini_transport(key), cache=LlmCache(s.data_dir / f"llm_cache_{a.split}.db"))
    llm_only, items = judge_once(notices, profile, rules, judge)
    conditions = {
        "규칙만": rules_only_labels(notices, rules),
        "LLM만": llm_only,
        "규칙+LLM": {it.notice_id: final_label(it) for it in items},
        "규칙+LLM(결재함은 제안 라벨 수용, 보조)": {it.notice_id: (suggested_label(it) if it.route == "queue" else final_label(it)) for it in items},
    }
    stats = dict(vars(judge.stats))
    stats["규칙 통과로 LLM이 필요한 건수"] = sum(1 for it in items if it.llm is not None)
    report = format_report(evaluate(gold, conditions, items, llm_stats=stats), f"평가 결과({a.split}, 모델 {s.gemini_model})")
    report += region_reference(gold, notices, rules.regions, conditions, items)
    if a.split == "eval":
        record_run(ROOT, s.data_dir, mh, report)  # 출력하기 전에 먼저 파일과 완료 기록을 남긴다
    else:
        (s.data_dir / "dev_report.md").write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
