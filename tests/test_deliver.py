import csv
import urllib.error
from datetime import datetime

import pytest

from g2b_ax.deliver import (MAX_CHARS, SlackError, build_digest, export_csv, fmt_deadline, fmt_krw, post_slack)
from g2b_ax.models import (EvidenceCheck, HumanDecision, LlmJudgement, Notice, QuoteCheck, Reason, ReviewItem, RuleResult)

NOW = datetime(2026, 12, 23, 8, 30)


def notice(i, title="가상시 포털 시스템 구축 용역", price=120_000_000, deadline=datetime(2026, 12, 29, 10, 0)):
    return Notice(notice_id=f"N{i}-000", title=title, agency="가상기관", estimated_price=price, deadline=deadline,
                  detail_url=f"https://example.test/{i}")


def auto_support(i):
    return ReviewItem(notice_id=f"N{i}-000", rule=RuleResult(decision="pass"),
                      llm=LlmJudgement(label="지원 검토", reasons=[Reason(field="title", quote="포털 시스템")]),
                      evidence=EvidenceCheck(status="verified", details=[QuoteCheck(field="title", quote="포털 시스템", found=True)]), route="auto")


def queue_item(i, label="제외", status="verified", ok=True):
    llm = LlmJudgement(label=label, reasons=[Reason(field="title", quote="무인민원발급기")] if ok else [], ok=ok, error=None if ok else "HTTP 503")
    return ReviewItem(notice_id=f"N{i}-000", rule=RuleResult(decision="pass"), llm=llm, evidence=EvidenceCheck(status=status), route="queue")


def excluded(i):
    return ReviewItem(notice_id=f"N{i}-000", rule=RuleResult(decision="exclude", reasons=["price_above_max"]), route="auto")


def digest(items, errors=None, stale_from=None):
    return build_digest("r1", NOW, 30, items, {i.notice_id: notice(i.notice_id[1:].split("-")[0]) for i in items}, errors, stale_from)


def test_summary_counts_and_sections():
    d = digest([auto_support(1), queue_item(2), excluded(3), excluded(4)])
    t = d.slack_text
    assert "수집 30건 · 규칙 제외 2 · 자동 지원 검토 1 · 결재함 1" in t
    assert "*자동 지원 검토 1건*" in t and "*결재함 (사람 확인 필요) 1건*" in t
    assert "규칙 통과 / LLM 제외 / 근거 확인됨" in t and "1억 2,000만원" in t and "<https://example.test/1|원문>" in t
    assert d.auto_count == 1 and len(d.queue_items) == 1


def test_unverified_evidence_and_llm_failure_are_visible():
    t = digest([queue_item(1, "지원 검토", status="unverified"), queue_item(2, ok=False)]).slack_text
    assert "근거 확인 불가" in t and "LLM 호출 실패(HTTP 503)" in t


def test_zero_notices_message():
    t = digest([]).slack_text
    assert "수집 30건" in t and "새로 처리할 공고가 없습니다" in t


def test_errors_and_stale_notice():
    t = digest([queue_item(1)], errors=["수집 실패: HTTP 503"], stale_from=datetime(2026, 12, 22, 8, 30)).slack_text
    assert ":warning: 수집 실패: HTTP 503" in t and "실시간 아님" in t and "12/22 08:30" in t


def test_long_lists_are_capped_with_remainder_note():
    items = [queue_item(i) for i in range(40)]
    t = digest(items).slack_text
    assert "…외 " in t and "건" in t and "CSV" not in t and len(t) <= MAX_CHARS + 60  # Slack만 보는 사람은 CSV를 열 수 없다


def test_text_length_limit_and_markup_escaping():
    items = [queue_item(i) for i in range(15)]
    notices = {i.notice_id: notice(i.notice_id[1:].split("-")[0], title="A&B <공고> " + "가" * 300) for i in items}
    t = build_digest("r", NOW, 15, items, notices).slack_text
    assert len(t) <= MAX_CHARS + 60 and "A&amp;B &lt;공고&gt;" in t and "…외 " in t  # 예산을 넘는 항목은 "외 N건"으로 안내


@pytest.mark.parametrize("n,expected", [(None, "금액 미기재"), (45_000_000, "4,500만원"), (100_000_000, "1억원"),
                                         (120_000_000, "1억 2,000만원"), (9_500, "9,500원")])
def test_fmt_krw(n, expected):
    assert fmt_krw(n) == expected


def test_fmt_deadline():
    assert fmt_deadline(datetime(2026, 12, 29, 10, 0)) == "마감 12/29 10:00" and fmt_deadline(None) == "마감 미기재"


def test_csv_contains_only_support_review_with_bom_and_columns(tmp_path):
    items = [auto_support(1), queue_item(2, "지원 검토", status="unverified"), queue_item(3, "제외"), excluded(4)]
    items.append(queue_item(5, "제외").model_copy(update={"human": HumanDecision(action="edit", label="지원 검토", at=NOW)}))
    notices = {i.notice_id: notice(i.notice_id[1:].split("-")[0]) for i in items}
    p = tmp_path / "out" / "d.csv"
    assert export_csv(items, notices, p) == 3
    assert p.read_bytes().startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(p.open(encoding="utf-8-sig")))
    assert rows[0][:3] == ["공고번호", "제목", "기관"] and [r[0] for r in rows[1:]] == ["N1-000", "N2-000", "N5-000"]
    assert rows[3][-1] == "edit:지원 검토" and rows[1][5] == "자동" and rows[2][5] == "결재함"


class Resp:
    def __init__(self, status): self.status = status
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_post_slack_retries_transient_then_succeeds():
    seq = [urllib.error.HTTPError("u", 503, "x", {}, None), Resp(200)]
    def opener(req, t):
        r = seq.pop(0)
        if isinstance(r, Exception): raise r
        return r
    post_slack("https://hooks.test/SECRET", "hi", opener=opener, sleep=lambda s: None)


def test_post_slack_gives_up_without_leaking_webhook():
    def opener(req, t): raise urllib.error.HTTPError("https://hooks.test/SECRET", 500, "x", {}, None)
    with pytest.raises(SlackError) as e:
        post_slack("https://hooks.test/SECRET", "hi", opener=opener, sleep=lambda s: None, retries=1)
    assert "SECRET" not in str(e.value) and "500" in str(e.value)


def test_post_slack_does_not_retry_client_errors():
    calls = []
    def opener(req, t):
        calls.append(1); raise urllib.error.HTTPError("u", 404, "x", {}, None)
    with pytest.raises(SlackError):
        post_slack("https://hooks.test/x", "hi", opener=opener, sleep=lambda s: None)
    assert len(calls) == 1


def test_queue_is_ordered_by_what_a_human_should_see_first():
    items = [queue_item(1, "제외"), queue_item(2, ok=False), queue_item(3, "애매"), queue_item(4, "지원 검토", status="unverified")]
    d = digest(items)
    assert [i.notice_id for i in d.queue_items] == ["N4-000", "N3-000", "N2-000", "N1-000"]
    assert "무인민원발급기" not in digest([queue_item(1, "제외")]).slack_text  # LLM 제외 건은 설명 줄을 생략


def test_long_auto_list_cannot_push_the_queue_out():
    auto = [auto_support(i) for i in range(30)]
    q = [queue_item(100 + i) for i in range(5)]
    d = digest(auto + q)
    assert "*결재함 (사람 확인 필요) 5건*" in d.slack_text and len(d.slack_text) <= MAX_CHARS + 60
    assert d.slack_text.index("*자동 지원 검토") < d.slack_text.index("*결재함")


def test_single_huge_entry_is_hard_truncated_with_notice():
    n = {"N1-000": notice("1", title="가" * 6000)}
    t = build_digest("r", NOW, 1, [queue_item(1)], n).slack_text
    assert len(t) <= MAX_CHARS + 60 and "길이 제한" in t


def test_queue_csv_lists_all_queue_items_with_suggested_label(tmp_path):
    items = [auto_support(1), queue_item(2, "제외"), queue_item(3, "애매"), excluded(4)]
    notices = {i.notice_id: notice(i.notice_id[1:].split("-")[0]) for i in items}
    p = tmp_path / "q.csv"
    assert export_csv(items, notices, p, only="queue") == 2
    rows = list(csv.reader(p.open(encoding="utf-8-sig")))
    assert [r[0] for r in rows[1:]] == ["N2-000", "N3-000"] and [r[6] for r in rows[1:]] == ["제외", "애매"]


def test_remainder_note_is_a_plain_count():
    t = digest([queue_item(i) for i in range(40)]).slack_text
    import re
    assert re.search(r"…외 \d+건$", t, re.M) and "CSV" not in t

def test_queue_shows_llm_summary_instead_of_repeating_the_title_quote():
    it = queue_item(1, "애매")
    it = it.model_copy(update={"llm": it.llm.model_copy(update={"summary": "SW인지 장비 위주인지 제목만으로 알 수 없음"})})
    t = digest([it]).slack_text
    assert "SW인지 장비 위주인지 제목만으로 알 수 없음" in t and "“무인민원발급기”" not in t


def test_summary_falls_back_to_quote_and_is_truncated_and_escaped():
    it = queue_item(1, "애매")  # summary 비어 있음 -> 인용으로 대체
    assert "   무인민원발급기" in digest([it]).slack_text
    long = it.model_copy(update={"llm": it.llm.model_copy(update={"summary": "A&B " + "가" * 300})})
    t = digest([long]).slack_text
    assert "A&amp;B" in t and "…" in t and "가" * 200 not in t


def test_digest_links_to_the_screen_only_when_configured():
    items, notices = [queue_item(1)], {"N1-000": notice(1)}
    assert "결재함 열기" not in build_digest("r", NOW, 1, items, notices).slack_text
    t = build_digest("r", NOW, 1, items, notices, screen_url="https://bid.example.com").slack_text
    assert "<https://bid.example.com|결재함 열기>" in t.splitlines()[1]
