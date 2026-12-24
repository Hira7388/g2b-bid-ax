import io
import re
from datetime import datetime

import pytest

from g2b_ax import company
from g2b_ax.draft import docx_for, draft_for, draft_proposal
from g2b_ax.models import Notice
from g2b_ax.rules import load_profile

NOTICE = Notice(notice_id="R9-000", title="가상시 포털\n5. 가짜 항목", agency="가상시", estimated_price=123_450_000,
                deadline=datetime(2026, 12, 30, 10, 0), contract_method="제한경쟁", detail_url="https://example.test/9",
                raw={"secretField": "실적 99건"})


def numbers(text):
    return set(re.findall(r"\d+", text.replace(",", "")))


def test_draft_uses_only_notice_fields_and_strengths():
    text = draft_proposal(NOTICE, "홈페이지를 만듭니다.")
    for part in ["가상시 포털 5. 가짜 항목", "가상시", "1억 2,345만원", "12/30 10:00", "제한경쟁", "홈페이지를 만듭니다.",
                 "https://example.test/9", "[작성 필요", "첨부"]:
        assert part in text
    assert "실적 99건" not in text
    assert re.findall(r"^\d\. ", text, re.M) == ["1. ", "2. ", "3. ", "4. ", "5. "]  # 공고 글이 항목을 만들지 못한다
    allowed = numbers("R9-000 1 2 3 4 5 1억 2,345만원 12/30 10:00 2026 https://example.test/9 " + NOTICE.title)
    assert numbers(text) <= allowed


def test_missing_values_are_marked_not_invented():
    text = draft_proposal(Notice(notice_id="R1-000", title="제목"), "")
    assert "미기재" in text and "[작성 필요: 회사 소개]" in text


def test_saved_company_intro_is_used_without_the_not_doing_part(tmp_path):
    default = draft_for(NOTICE, tmp_path)
    assert load_profile().strengths.split(". ")[0] in default and "시설 관리 사업" not in default
    company.save_team(tmp_path, company.Team(name="가상팀", makes=[], good_at="지도 화면", not_doing="장비 납품",
                                             price_min=10_000, price_max=20_000))
    text = draft_for(NOTICE, tmp_path)
    assert "지도 화면" in text and "장비 납품" not in text and "가상팀" in text


def test_docx_has_the_same_content_with_headings_and_a_table(tmp_path):
    docx = pytest.importorskip("docx")
    odd = NOTICE.model_copy(update={"title": "가상시\x00 포털\x0b 구축", "notice_id": "R9\x01-000",
                                    "detail_url": "https://example.test/9\x02"})  # 제어 문자가 있어도 파일이 만들어진다
    doc = docx.Document(io.BytesIO(docx_for(odd, tmp_path)))
    cells = {r.cells[0].text: r.cells[1].text for r in doc.tables[0].rows}
    assert cells["공고명"] == "가상시 포털 구축" and cells["추정가격"] == "1억 2,345만원"
    assert [p.text[:2] for p in doc.paragraphs if p.style.name == "Heading 1"] == ["1.", "2.", "3.", "4.", "5."]
    body = "\n".join([p.text for p in doc.paragraphs] + list(cells) + list(cells.values()))
    for line in draft_for(odd, tmp_path).splitlines()[1:]:  # 첫 줄 제목은 Word에서 두 문단
        for part in line.removeprefix("- ").split(": ", 1):
            assert part.strip() in body


def test_draft_lists_license_and_region_limits():
    n = NOTICE.model_copy(update={"license_names": ["소프트웨어사업자/1468"], "allowed_regions": ["서울특별시"]})
    text = draft_proposal(n, "웹")
    assert "필요한 면허: 소프트웨어사업자/1468" in text and "참가 가능 지역: 서울특별시" in text
