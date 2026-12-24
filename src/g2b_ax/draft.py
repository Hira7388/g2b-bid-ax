"""제안서 골격: 정해진 틀에 공고 항목과 회사 소개만 채운다. LLM을 부르지 않는다.

입력에 없는 실적·수치·주장이 생기지 않게, 모르는 칸은 '작성 필요'로 남긴다. 첨부(과업지시서)는 읽지 않는다.
"""
import io
import re
from pathlib import Path

from .company import compose, load_company, load_team
from .eligibility import short_list
from .deliver import fmt_deadline, fmt_krw
from .models import Notice


TITLE = "제안서 골격 (자동 생성 초안. 그대로 제출하지 않습니다)"


def _one_line(text: str | None) -> str:
    """공고 글의 줄바꿈이 가짜 항목을 만들지 못하게 한 줄로. 제어 문자는 Word 파일을 깨뜨려 뺀다."""
    clean = "".join(c for c in (text or "") if c.isprintable() or c.isspace())
    return " ".join(clean.split()) or "미기재"


def _sections(n: Notice, strengths: str, company_name: str) -> list[tuple[str, list[tuple[str | None, str]]]]:
    """(항목 제목, [(이름 또는 None, 내용)]). 글 파일과 Word 파일이 같은 내용을 쓴다."""
    intro = _one_line(strengths) if strengths.strip() else "[작성 필요: 회사 소개]"
    deadline = fmt_deadline(n.deadline).removeprefix("마감 ")
    return [
        ("1. 사업 개요", [("공고명", _one_line(n.title)), ("공고번호", _one_line(n.notice_id)), ("기관", _one_line(n.agency)),
                       ("추정가격", fmt_krw(n.estimated_price)), ("마감", deadline),
                       ("계약방법", _one_line(n.contract_method)), ("낙찰방법", _one_line(n.award_method)),
                       ("지역제한", _one_line(n.region_limit))]),
        ("2. 우리 회사 강점 (회사 소개에 적은 그대로. 제출 전에 다듬으세요)",
         [*([("회사", _one_line(company_name))] if company_name else []), (None, intro)]),
        ("3. 수행 방안", [(None, "[작성 필요: 과업지시서를 확인한 뒤 과업 이해와 수행 방법]")]),
        ("4. 일정과 인력", [(None, "[작성 필요: 착수부터 완료까지의 일정, 투입 인력]")]),
        ("5. 제출 전에 확인할 것", [("원문", _one_line(n.detail_url)),
                              (None, "- 참가 자격과 과업 내용(첨부 파일은 이 도구가 읽지 않았습니다)"),
                              (None, "- 입찰 마감과 제출 방법"),
                              *([("참가 가능 지역", _one_line(short_list(n.allowed_regions)))] if n.allowed_regions else []),
                              *([("필요한 면허", _one_line(", ".join(n.license_names)))] if n.license_names else [])]),
    ]


def draft_proposal(n: Notice, strengths: str, company_name: str = "") -> str:
    lines = [TITLE]
    for title, rows in _sections(n, strengths, company_name):
        lines += ["", title] + [value if name is None else f"- {name}: {value}" for name, value in rows]
    return "\n".join(lines + [""])


def proposal_docx(n: Notice, strengths: str, company_name: str = "") -> bytes:
    """붙여 넣을 때 서식이 따라가도록 제목 스타일과 표를 쓴 Word 파일."""
    from docx import Document  # app 추가 설치에만 있다
    from docx.oxml.ns import qn

    doc = Document()
    for style in ("Normal", "Title", "Heading 1", "List Bullet"):
        font = doc.styles[style].font
        font.name = "맑은 고딕"
        fonts = doc.styles[style].element.get_or_add_rPr().get_or_add_rFonts()
        fonts.set(qn("w:eastAsia"), "맑은 고딕")
        for theme in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme"):  # 테마 글꼴이 지정보다 우선한다
            fonts.attrib.pop(qn(theme), None)
    doc.add_heading("제안서 골격", level=0)
    doc.add_paragraph("자동 생성 초안. 그대로 제출하지 않습니다")
    for i, (title, rows) in enumerate(_sections(n, strengths, company_name)):
        doc.add_heading(title, level=1)
        if i == 0:
            table = doc.add_table(rows=0, cols=2, style="Table Grid")
            for name, value in rows:
                cells = table.add_row().cells
                cells[0].text, cells[1].text = name, value
            continue
        for name, value in rows:
            if name is None and value.startswith("- "):
                doc.add_paragraph(value[2:], style="List Bullet")
            else:
                doc.add_paragraph(value if name is None else f"{name}: {value}")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _intro(data_dir: Path) -> tuple[str, str]:
    """지금 저장된 회사 소개 (강점, 회사 이름). '하지 않는 일'은 제안서에 넣지 않는다."""
    team = load_team(data_dir)
    if team is None:
        profile, _ = load_company(data_dir)
        # 기본(P1) 소개는 '하지 않는 일'이 문장으로 섞여 있다(config/는 동결 대상이라 여기서 뺀다)
        sentences = re.split(r"(?<=\.)\s+", profile.strengths)
        return " ".join(s for s in sentences if "하지 않" not in s), ""
    return compose(team.makes, team.good_at, ""), team.name


def draft_for(n: Notice, data_dir: Path) -> str:
    return draft_proposal(n, *_intro(data_dir))


def docx_for(n: Notice, data_dir: Path) -> bytes:
    return proposal_docx(n, *_intro(data_dir))
