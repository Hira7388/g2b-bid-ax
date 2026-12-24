import json
from pathlib import Path

import pytest

from g2b_ax.models import Notice
from g2b_ax.rules import apply_rules, load_profile, load_rules

CASES = json.loads((Path(__file__).parent / "fixtures" / "notices.json").read_text(encoding="utf-8"))
RULES = load_rules()


def test_fixtures_are_twenty_virtual_notices():
    assert len(CASES) == 20 and len({c["notice"]["notice_id"] for c in CASES}) == 20
    assert all(c["notice"]["agency"] == "가상기관" for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["notice"]["notice_id"] for c in CASES])
def test_rule_cases(case):
    got = apply_rules(Notice(**case["notice"]), RULES)
    exp = case["expect_rule"]
    assert got.decision == exp["decision"]
    assert got.reasons == exp["reasons"]
    if exp["near_miss_ratio"] is None:
        assert got.near_miss is None
    else:
        assert got.near_miss["ratio"] == pytest.approx(exp["near_miss_ratio"], abs=0.001)


def test_boundaries_are_inclusive():
    n = Notice(notice_id="a", title="t", class_name="ICT 서비스", notice_kind="등록공고")
    assert apply_rules(n.model_copy(update={"estimated_price": RULES.price_min}), RULES).decision == "pass"
    assert apply_rules(n.model_copy(update={"estimated_price": RULES.price_max}), RULES).decision == "pass"
    assert apply_rules(n.model_copy(update={"estimated_price": RULES.price_max + 1}), RULES).decision == "exclude"


def test_rules_and_profile_price_ranges_agree():
    p = load_profile()
    assert (p.price_min, p.price_max) == (RULES.price_min, RULES.price_max)


def test_class_override_keeps_software_titles_only():
    from g2b_ax.models import Notice
    from g2b_ax.rules import Rules, apply_rules
    rules = Rules(version="t", require_class_name="ICT 서비스", class_override_pattern="(개발|플랫폼)")
    base = dict(notice_id="X-000", source="snapshot", class_name="연구조사서비스")
    assert apply_rules(Notice(title="가상 AI 모델 개발 용역", **base), rules).decision == "pass"
    assert apply_rules(Notice(title="가상 청소 용역", **base), rules).decision == "exclude"
