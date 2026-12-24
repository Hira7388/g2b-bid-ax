import sys
from datetime import datetime

import pytest

from g2b_ax import inbox
from g2b_ax.collector import CollectError
from g2b_ax.config import ROOT
from g2b_ax.models import LlmJudgement, Notice, ReviewItem, RuleResult
from g2b_ax.rules import load_rules
from g2b_ax.store import connect, save_review_items, upsert

sys.path.insert(0, str(ROOT / "scripts"))
from backfill_regions import backfill  # noqa: E402

NOW = datetime(2026, 12, 23, 18, 0)


def make(tmp_path):
    db = tmp_path / "ops.db"
    c = connect(db)
    upsert(c, [Notice(notice_id=f"R{i}-000", title=f"가상 {i}", published_at=datetime(2026, 12, 14 + i)) for i in (1, 2, 3)])
    llm = LlmJudgement(label="지원 검토", summary="요약")
    save_review_items(c, "20261222-000000-a", [
        ReviewItem(notice_id=f"R{i}-000", rule=RuleResult(decision="pass"), llm=llm, route="auto") for i in (1, 2, 3)])
    c.close()
    return db


def rows(*pairs):
    calls = []

    def limits(begin, end):
        calls.append((begin, end))
        return [{"bidNtceNo": n, "bidNtceOrd": "000", "prtcptPsblRgnNm": r} for n, r in pairs], []

    return limits, calls


def test_backfill_applies_region_limits_without_rejudging_and_is_repeatable(tmp_path):
    db = make(tmp_path)
    limits, calls = rows(("R1", "부산광역시"), ("R2", "서울특별시 중구"))
    assert backfill(db, load_rules(), limits, NOW) == {"checked": 3, "excluded": 1, "check": 1}
    e = {x.notice.notice_id: x for x in inbox.load_entries(db)}
    assert e["R1-000"].item.rule.decision == "exclude" and e["R1-000"].item.rule.reasons == ["region"]
    assert e["R2-000"].item.route == "queue" and e["R3-000"].item.route == "auto"
    assert e["R1-000"].notice.allowed_regions == ["부산광역시"] and e["R1-000"].item.llm.label == "지원 검토"
    assert all((end - begin).days < 7 for begin, end in calls) and calls[0][0] <= datetime(2026, 12, 15)
    assert backfill(db, load_rules(), limits, NOW) == {"checked": 3, "excluded": 0, "check": 0}


def test_backfill_changes_nothing_when_the_lookup_fails(tmp_path):
    db = make(tmp_path)

    def down(begin, end):
        raise CollectError("HTTP 500")

    with pytest.raises(CollectError):
        backfill(db, load_rules(), down, NOW)
    assert [e.item.route for e in inbox.load_entries(db)] == ["auto"] * 3


def add(db, run, **item):
    c = connect(db)
    save_review_items(c, run, [ReviewItem(**item)])
    c.close()


def test_backfill_leaves_failed_judgements_in_the_queue(tmp_path):
    db = make(tmp_path)
    add(db, "20261222-000001-b", notice_id="R1-000", rule=RuleResult(decision="pass", reasons=["error"]),
        llm=LlmJudgement(label="애매", ok=False), route="queue")
    assert backfill(db, load_rules(), rows()[0], NOW)["excluded"] == 0
    e = next(x for x in inbox.load_entries(db) if x.notice.notice_id == "R1-000")
    assert e.item.route == "queue" and e.item.rule.decision == "pass"


def test_backfill_keeps_known_limits_when_a_later_lookup_has_no_rows(tmp_path):
    db = make(tmp_path)
    backfill(db, load_rules(), rows(("R1", "부산광역시"))[0], NOW)
    backfill(db, load_rules(), rows()[0], NOW)
    e = next(x for x in inbox.load_entries(db) if x.notice.notice_id == "R1-000")
    assert e.notice.allowed_regions == ["부산광역시"] and e.item.rule.decision == "exclude"


def test_near_miss_comes_back_when_the_company_region_changes(tmp_path):
    db = make(tmp_path)
    c = connect(db)
    upsert(c, [Notice(notice_id="R1-000", title="가상 1", estimated_price=510_000_000, published_at=datetime(2026, 12, 20))])
    c.close()
    near = {"field": "estimated_price", "side": "above", "ratio": 0.02, "limit": 500_000_000}
    add(db, "20261222-000001-b", notice_id="R1-000", route="auto",
        rule=RuleResult(decision="exclude", reasons=["price_above_max"], near_miss=near))
    limits = rows(("R1", "부산광역시"))[0]
    backfill(db, load_rules(), limits, NOW)
    backfill(db, load_rules().model_copy(update={"regions": ["부산광역시"]}), limits, NOW)
    e = next(x for x in inbox.load_entries(db) if x.notice.notice_id == "R1-000")
    assert e.item.rule.reasons == ["price_above_max"] and e.item.rule.near_miss == near
