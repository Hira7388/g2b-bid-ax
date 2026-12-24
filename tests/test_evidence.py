import pytest

from g2b_ax.evidence import check_evidence, parse_krw
from g2b_ax.models import LlmJudgement, Notice, Reason

N = Notice(notice_id="N1-000", title="가상시 포털 시스템 구축  용역", agency="가상기관", class_name="ICT 서비스",
           estimated_price=100_000_000, award_method="협상에 의한 낙찰자 결정(SW사업)")


def j(*reasons, ok=True, label="지원 검토"):
    return LlmJudgement(label=label, reasons=[Reason(field=f, quote=q) for f, q in reasons], ok=ok)


def test_exact_quote_is_verified():
    assert check_evidence(N, j(("title", "포털 시스템 구축"))).status == "verified"


def test_whitespace_and_case_are_ignored():
    assert check_evidence(N, j(("title", "포털시스템 구축용역"))).status == "verified"


def test_paraphrase_is_unverified_and_marks_which_quote():
    c = check_evidence(N, j(("title", "포털 시스템 구축"), ("title", "웹 포털 신규 개발")))
    assert c.status == "unverified" and [d.found for d in c.details] == [True, False]


def test_wrong_field_is_not_found():
    assert check_evidence(N, j(("agency", "포털 시스템"))).status == "unverified"


def test_no_reasons_or_failed_call_is_missing():
    assert check_evidence(N, j()).status == "missing"
    assert check_evidence(N, j(("title", "x"), ok=False)).status == "missing"


def test_empty_quote_is_not_found():
    assert check_evidence(N, j(("title", "  "))).status == "unverified"


@pytest.mark.parametrize("quote", ["100,000,000원", "1억 원", "1억", "10,000만원", "1억원", "100000000"])
def test_price_formats_match_exactly(quote):
    assert check_evidence(N, j(("estimated_price", quote))).status == "verified"


@pytest.mark.parametrize("quote", ["약 1억 원", "9,999만원", "1억 1천만원", "금액 없음"])
def test_price_mismatch_is_unverified(quote):
    assert check_evidence(N, j(("estimated_price", quote))).status == "unverified"


def test_missing_notice_field_is_not_found():
    n = N.model_copy(update={"estimated_price": None, "region_limit": None})
    assert check_evidence(n, j(("estimated_price", "1억"))).status == "unverified"
    assert check_evidence(n, j(("region_limit", "서울"))).status == "unverified"


@pytest.mark.parametrize("text,value", [("1억 2천만원", 120_000_000), ("5천만 원", 50_000_000), ("3,000만원", 30_000_000),
                                         ("45,000,000원", 45_000_000), ("3천5백만원", 35_000_000), ("4천5백만 원", 45_000_000),
                                         ("1.5억", 150_000_000), ("천만원", 10_000_000), ("없음", None)])
def test_parse_krw(text, value):
    assert parse_krw(text) == value


def test_multiple_amounts_must_all_match():
    n = N.model_copy(update={"estimated_price": 45_000_000})
    assert check_evidence(n, j(("estimated_price", "45,000,000원"))).status == "verified"
    assert check_evidence(n, j(("estimated_price", "45,000,000원(부가세 포함 49,500,000원)"))).status == "unverified"


def test_word_containing_yak_is_not_approximate():
    n = N.model_copy(update={"estimated_price": 35_000_000})
    assert check_evidence(n, j(("estimated_price", "약정금액 35,000,000원"))).status == "verified"
    assert check_evidence(n, j(("estimated_price", "약 3천5백만원"))).status == "unverified"


def test_too_short_quote_is_rejected_unless_it_is_the_whole_field():
    n = N.model_copy(update={"title": "통합 시스템 구축", "agency": "서울"})
    assert check_evidence(n, j(("title", "스"))).status == "unverified"
    assert check_evidence(n, j(("title", "구축"))).status == "unverified"
    assert check_evidence(n, j(("agency", "서울"))).status == "verified"  # 필드 값 전체
