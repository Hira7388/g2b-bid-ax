import pytest

from g2b_ax import company, eligibility
from g2b_ax.models import LlmJudgement, Notice
from g2b_ax.review_queue import process_notice
from g2b_ax.rules import load_profile, load_rules


def notice(**kw):
    base = dict(notice_id="R1-000", title="가상시 포털 구축", estimated_price=100_000_000, class_name="ICT 서비스")
    return Notice(**(base | kw))


class Support:
    calls = 0

    def judge(self, n, profile):
        Support.calls += 1
        return LlmJudgement(label="지원 검토", reasons=[{"field": "title", "quote": n.title}])


@pytest.mark.parametrize("allowed,status", [
    ([], "ok"), (["서울특별시"], "ok"), (["전국"], "ok"), (["부산광역시", "서울특별시"], "ok"),
    (["부산광역시"], "excluded"), (["경기도 수원시"], "excluded"),
    (["서울특별시 강남구"], "check"), (["부산광역시", "서울특별시 중구"], "check"),
    (["수도권"], "check"), (["서울특별시,경기도"], "check"),  # 모르는 표기는 빼지 않는다
])
def test_region_status_for_a_seoul_company(allowed, status):
    assert eligibility.region_status(notice(allowed_regions=allowed), ["서울특별시"]) == status


def test_district_company_matches_its_city_and_district():
    assert eligibility.region_status(notice(allowed_regions=["서울특별시"]), ["서울특별시 중구"]) == "ok"


def test_excluded_region_is_not_sent_to_the_llm_and_unclear_region_goes_to_a_person():
    Support.calls = 0
    out = process_notice(notice(allowed_regions=["부산광역시"]), load_profile(), load_rules(), Support())
    assert out.rule.decision == "exclude" and "region" in out.rule.reasons and Support.calls == 0
    for n in (notice(allowed_regions=["서울특별시 강남구"]), notice(region_unknown=True)):
        item = process_notice(n, load_profile(), load_rules(), Support())
        assert item.rule.decision == "pass" and "check:region" in item.rule.reasons and item.route == "queue"


def test_attach_matches_by_number_and_revision_and_flags_missing_rows():
    rows = [{"bidNtceNo": "R1", "bidNtceOrd": "000", "prtcptPsblRgnNm": "부산광역시"},
            {"bidNtceNo": "R1", "bidNtceOrd": "001", "prtcptPsblRgnNm": "서울특별시"}]
    lic = [{"bidNtceNo": "R1", "bidNtceOrd": "000", "lcnsLmtNm": "소프트웨어사업자(컴퓨터관련서비스사업)/1468"}] * 2
    a, b = eligibility.attach([notice(), notice(notice_id="R2-000", raw={"rgnLmtBidLocplcJdgmBssNm": "본사소재지"})], rows, lic)
    assert a.allowed_regions == ["부산광역시"] and a.license_names == ["소프트웨어사업자(컴퓨터관련서비스사업)/1468"]
    assert not a.region_unknown
    assert b.region_unknown  # 지역 기준이 적혔는데 지역 행이 없으면 통과시키지 않는다


def test_saved_company_region_is_used_by_the_rules(tmp_path):
    assert company.load_company(tmp_path)[1].regions == ["서울특별시"]
    company.save_team(tmp_path, company.Team(name="가상팀", good_at="웹", price_min=10_000, price_max=20_000,
                                             region="부산광역시"))
    profile, rules = company.load_company(tmp_path)
    assert profile.regions == rules.regions == ["부산광역시"]
    with pytest.raises(ValueError):
        company.Team(name="x", good_at="웹", price_min=0, price_max=10_000, region="서울")
