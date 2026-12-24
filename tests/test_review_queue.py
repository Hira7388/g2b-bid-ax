import json
from pathlib import Path

import pytest

from g2b_ax.models import EvidenceCheck, LlmJudgement, Notice, Reason
from g2b_ax.review_queue import apply_human, final_label, process_all, process_notice, route, suggested_label
from g2b_ax.rules import apply_rules, load_profile, load_rules
from g2b_ax.store import connect, log_human_decision, save_review_items

RULES, PROFILE = load_rules(), load_profile()
CASES = json.loads((Path(__file__).parent / "fixtures" / "notices.json").read_text(encoding="utf-8"))
NOTICES = [Notice(**c["notice"]) for c in CASES]


class FakeJudge:
    def __init__(self, label="지원 검토", quote=None, ok=True):
        self.label, self.quote, self.ok, self.calls = label, quote, ok, []

    def judge(self, notice, profile):
        self.calls.append(notice.notice_id)
        reasons = [Reason(field="title", quote=self.quote or notice.title)] if self.ok else []
        return LlmJudgement(label=self.label, reasons=reasons, ok=self.ok, error=None if self.ok else "HTTP 503")


PASS = apply_rules(NOTICES[0], RULES)
EXCL = apply_rules(NOTICES[3], RULES)


def llm(label, ok=True):
    return LlmJudgement(label=label, ok=ok)


def ev(status):
    return EvidenceCheck(status=status)


@pytest.mark.parametrize("rule,l,e,expected", [
    (EXCL, None, None, "auto"),
    (PASS, llm("지원 검토"), ev("verified"), "auto"),
    (PASS, llm("지원 검토"), ev("unverified"), "queue"),
    (PASS, llm("지원 검토"), ev("missing"), "queue"),
    (PASS, llm("제외"), ev("verified"), "queue"),
    (PASS, llm("애매"), ev("verified"), "queue"),
    (PASS, llm("애매", ok=False), ev("missing"), "queue"),
])
def test_routing_table(rule, l, e, expected):
    assert route(rule, l, e) == expected


def test_rule_excluded_notices_never_call_llm():
    j = FakeJudge()
    items = process_all(NOTICES, PROFILE, RULES, j)
    excluded = {n.notice_id for n in NOTICES if apply_rules(n, RULES).decision == "exclude"}
    assert excluded and not excluded & set(j.calls)
    assert len(j.calls) == len(NOTICES) - len(excluded)
    assert all(i.route == "auto" and i.llm is None for i in items if i.notice_id in excluded)


def test_verified_support_review_goes_auto():
    item = process_notice(NOTICES[0], PROFILE, RULES, FakeJudge("지원 검토"))
    assert item.route == "auto" and final_label(item) == "지원 검토" and item.evidence.status == "verified"


def test_made_up_quote_goes_to_queue():
    item = process_notice(NOTICES[0], PROFILE, RULES, FakeJudge("지원 검토", quote="존재하지 않는 문구"))
    assert item.route == "queue" and item.evidence.status == "unverified" and final_label(item) == "애매"


def test_llm_failure_goes_to_queue_as_ambiguous():
    item = process_notice(NOTICES[0], PROFILE, RULES, FakeJudge("애매", ok=False))
    assert item.route == "queue" and item.llm.ok is False and final_label(item) == "애매"


def test_final_label_of_rule_exclusion_and_human_override():
    excl = process_notice(NOTICES[3], PROFILE, RULES, FakeJudge())
    assert final_label(excl) == "제외"
    q = process_notice(NOTICES[0], PROFILE, RULES, FakeJudge("제외"))
    assert q.route == "queue" and suggested_label(q) == "제외"
    done = apply_human(q, "edit", "지원 검토")
    assert final_label(done) == "지원 검토" and q.human is None  # 원본은 바뀌지 않는다


def test_decisions_are_persisted_append_only(tmp_path):
    c = connect(tmp_path / "ops.db")
    q = process_notice(NOTICES[0], PROFILE, RULES, FakeJudge("제외"))
    assert save_review_items(c, "run1", [q]) == 1
    log_human_decision(c, q.notice_id, "edit", "지원 검토", "제외", "2026-12-23T10:00:00")
    log_human_decision(c, q.notice_id, "edit", "제외", "지원 검토", "2026-12-23T10:05:00")
    assert c.execute("SELECT COUNT(*) FROM human_log").fetchone()[0] == 2
