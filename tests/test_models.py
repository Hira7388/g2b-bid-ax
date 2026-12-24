from g2b_ax import models


def test_all_contracts_import_and_build():
    n = models.Notice(notice_id="R1-000", title="t")
    assert n.category == "용역" and n.attachment_urls == []
    j = models.LlmJudgement(label="애매", ok=False, error="timeout")
    rule = models.RuleResult(decision="exclude", reasons=["price_over"])
    item = models.ReviewItem(notice_id=n.notice_id, rule=rule, llm=None, route="auto")
    assert item.llm is None and j.label == "애매"
