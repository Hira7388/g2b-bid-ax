"""지역 제한을 받기 전에 저장한 공고를 보정한다(1회).  python scripts/backfill_regions.py

저장된 공고의 참가가능지역·면허를 조회해 지역 조건만 다시 적용한다. LLM은 부르지 않고 사람의 결정은 그대로 둔다.
운영 DB를 먼저 백업하며, 조회가 하나라도 실패하면 아무것도 바꾸지 않는다.
"""
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from g2b_ax import eligibility, inbox  # noqa: E402
from g2b_ax.collector import fetch_all  # noqa: E402
from g2b_ax.company import load_company  # noqa: E402
from g2b_ax.config import Settings  # noqa: E402
from g2b_ax.models import Notice, RuleResult  # noqa: E402
from g2b_ax.review_queue import route  # noqa: E402
from g2b_ax.rules import Rules, apply_rules  # noqa: E402
from g2b_ax.store import connect, save_review_items, upsert  # noqa: E402

CHUNK = timedelta(days=6)  # 나라장터 조회 범위는 7일 미만
REGION_REASONS = ("region", "check:region")


def fetch_range(limits: eligibility.Limits, begin: datetime, end: datetime) -> tuple[list[dict], list[dict]]:
    regions, licenses = [], []
    while begin < end:
        r, l = limits(begin, min(begin + CHUNK, end))
        regions += r
        licenses += l
        begin += CHUNK
    return regions, licenses


def with_region(rule: RuleResult, status: str, notice: Notice, rules: Rules) -> RuleResult:
    """금액·분류 결과는 그대로 두고 지역 조건만 다시 붙인다. 판정 오류("error") 같은 통과 사유는 건드리지 않는다."""
    reasons = [r for r in rule.reasons if r not in REGION_REASONS]
    other = rule.decision == "exclude" and any(not r.startswith(("missing:", "check:")) for r in reasons)
    near_miss = None
    if status == "excluded":
        reasons.append("region")
    else:
        if status == "check":
            reasons.append("check:region")
        if other and any(r.startswith("price_") for r in reasons):  # 지역 제외로 지워졌던 '근접' 표시를 되살린다
            near_miss = apply_rules(notice, rules).near_miss
    return RuleResult(decision="exclude" if other or status == "excluded" else "pass", reasons=reasons,
                      near_miss=near_miss)


def keep_known(new: Notice, old: Notice) -> Notice:
    """이번 조회에 행이 없다고 전에 확인한 제한을 지우지 않는다."""
    update = {}
    if not new.allowed_regions and old.allowed_regions:
        update |= {"allowed_regions": old.allowed_regions, "region_unknown": False}
    if not new.license_names and old.license_names:
        update["license_names"] = old.license_names
    return new.model_copy(update=update)


def backfill(db: Path, rules: Rules, limits: eligibility.Limits, now: datetime) -> dict:
    entries = [e for e in inbox.load_entries(db) if not e.cancelled_by]
    if not entries:
        return {"checked": 0, "excluded": 0, "check": 0}
    oldest = min((e.notice.published_at or now - CHUNK) for e in entries) - timedelta(days=1)
    notices = eligibility.attach([e.notice for e in entries], *fetch_range(limits, oldest, now))
    notices = [keep_known(n, e.notice) for n, e in zip(notices, entries)]
    changed, excluded, check = [], 0, 0
    for e, notice in zip(entries, notices):
        rule = with_region(e.item.rule, eligibility.region_status(notice, rules.regions), notice, rules)
        excluded += "region" in rule.reasons and "region" not in e.item.rule.reasons
        check += "check:region" in rule.reasons and "check:region" not in e.item.rule.reasons
        old = e.item.rule
        if (rule.decision, sorted(rule.reasons), rule.near_miss) != (old.decision, sorted(old.reasons), old.near_miss):
            changed.append(e.item.model_copy(update={"rule": rule, "route": route(rule, e.item.llm, e.item.evidence),
                                                     "human": None}))  # 사람 결정은 human_log에 따로 있다
    conn = connect(db)
    try:
        upsert(conn, notices)
        # run_id가 시각으로 시작해야 나중 실행의 판정이 이 보정을 다시 덮는다
        save_review_items(conn, now.strftime("%Y%m%d-%H%M%S-backfill"), changed)
    finally:
        conn.close()
    return {"checked": len(entries), "excluded": excluded, "check": check}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    s = Settings.load()
    db = s.data_dir / "ops.db"
    if not db.exists() or not s.g2b_key:
        print("ops.db 또는 G2B_SERVICE_KEY가 없습니다", file=sys.stderr)
        return 1
    now = datetime.now().replace(microsecond=0)
    backup = db.with_name(f"ops.db.bak-{now:%Y%m%d-%H%M%S}")
    shutil.copy(db, backup)
    print(f"백업: {backup}")

    def limits(b, e):
        return tuple(list(fetch_all(s.base_url, op, s.g2b_key, b, e, rows=999))
                     for op in (eligibility.REGION_OP, eligibility.LICENSE_OP))

    _, rules = load_company(s.data_dir)
    result = backfill(db, rules, limits, now)
    print(f"확인 {result['checked']}건: 참가 불가로 제외 {result['excluded']}, 지역 확인 필요 {result['check']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
