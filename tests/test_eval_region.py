"""평가의 지역 반영: 참가 불가 공고는 정답이 제외가 되고, 지역 파일이 없으면 멈춘다."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from g2b_ax.evidence import check_evidence  # noqa: E402
from g2b_ax.llm import render_prompt  # noqa: E402
from g2b_ax.models import LlmJudgement, Notice, Profile, Reason  # noqa: E402
from g2b_ax.rules import Rules  # noqa: E402
from run_eval import load_snapshot, code_gold  # noqa: E402

RULES = Rules(version="t", regions=["서울특별시"], price_min=30_000_000, price_max=500_000_000)


def notice(nid, **kw):
    return Notice(notice_id=nid, title="가상 공고", source="snapshot", **kw)


def test_region_excluded_notice_becomes_exclude_and_others_keep_label():
    notices = [notice("A-000", allowed_regions=["부산광역시"]), notice("B-000", allowed_regions=["서울특별시"]),
               notice("C-000", region_unknown=True)]
    labels = {"A-000": "지원 검토", "B-000": "지원 검토", "C-000": "애매"}
    assert code_gold(labels, notices, RULES) == {"A-000": "제외", "B-000": "지원 검토", "C-000": "애매"}
    assert labels["A-000"] == "지원 검토"  # 원본 라벨은 그대로


def test_missing_region_file_stops(tmp_path):
    with pytest.raises(SystemExit):
        load_snapshot(tmp_path)


def test_llm_receives_regions_and_can_quote_them():
    profile = Profile(name="가상", regions=["서울특별시"])
    n = notice("A-000", allowed_regions=["부산광역시", "울산광역시"])
    prompt = render_prompt("{profile}\n{notice}", n, profile)
    assert "소재지: 서울특별시" in prompt and "부산광역시, 울산광역시" in prompt
    assert "(확인하지 못함)" in render_prompt("{notice}", notice("B-000", region_unknown=True), profile)
    quoted = LlmJudgement(label="제외", reasons=[Reason(field="allowed_regions", quote="부산광역시, 울산광역시")], ok=True)
    assert check_evidence(n, quoted).status == "verified"


def test_price_out_of_range_becomes_exclude_but_missing_price_keeps_label():
    notices = [notice("A-000", estimated_price=10_000_000), notice("B-000", estimated_price=900_000_000),
               notice("C-000", estimated_price=30_000_000), notice("D-000")]
    labels = {n.notice_id: "지원 검토" for n in notices}
    assert code_gold(labels, notices, RULES) == {"A-000": "제외", "B-000": "제외", "C-000": "지원 검토", "D-000": "지원 검토"}
