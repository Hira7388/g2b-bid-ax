"""결재함 화면.  streamlit run app/streamlit_app.py

Slack은 알림만 하고 동의/수정은 여기서 한다. 데이터는 운영 DB(G2B_DATA_DIR/ops.db)를 읽고, 결정은 human_log에 추가만 한다.
"""
import sys
import tempfile
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import streamlit as st
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from g2b_ax import company, inbox  # noqa: E402
from g2b_ax.config import Settings  # noqa: E402
from g2b_ax.deliver import export_csv, fmt_deadline, fmt_krw  # noqa: E402
from g2b_ax.draft import docx_for  # noqa: E402
from g2b_ax.eligibility import REGIONS, short_list  # noqa: E402
from g2b_ax.llm import FIELD_LABELS  # noqa: E402
from g2b_ax.review_queue import suggested_label  # noqa: E402
from g2b_ax.rules import load_profile, load_rules  # noqa: E402

EVIDENCE = {"verified": "인용이 공고와 일치", "unverified": "인용을 공고에서 그대로 찾지 못함", "missing": "인용 없음"}
CHOICES = {"지원 검토": "지원 검토", "제외": "제외", "애매": "보류"}  # 저장하는 라벨 -> 버튼에 쓰는 말
URGENT_DAYS = 3
# 위쪽 여백·제목·요약 숫자를 줄여 첫 화면에 결정 버튼이 보이게 한다
STYLE = """<style>
.block-container {padding-top: 3.5rem; padding-bottom: 2rem}
h1 {font-size: 1.5rem !important; padding: 0 !important}
h4 {padding-top: 0 !important}
[data-testid="stMetric"] > div {display: flex; flex-direction: row; align-items: baseline; gap: 0.5rem}
[data-testid="stMetricLabel"] {width: auto}
hr {margin: 0.25rem 0 !important}
[data-testid="stMetricValue"] {font-size: 1.25rem; font-weight: 600}
</style>"""


def md(text: str | None) -> str:
    """공고 문구가 마크다운·링크로 해석되지 않게 한다. 줄바꿈은 없앤다(인용·기본 정보 칸이 갈라진다)."""
    return "".join("\\" + c if c in "\\`*_{}[]()<>#+!|~$" else c for c in " ".join((text or "").split()))


def cancel_link(e: inbox.Entry) -> str:
    url = e.notice.detail_url or ""
    return f" ([취소공고 원문]({quote(url, safe=':/?&=%#')}))" if url.startswith(("http://", "https://")) else ""


def dday(e: inbox.Entry) -> str:
    if e.notice.deadline is None:
        return "마감 미기재"
    if e.expired:
        return "마감 지남"
    days = (e.notice.deadline.date() - datetime.now().date()).days
    return f"마감 D-{days}" if days else "마감 오늘"


def urgent(e: inbox.Entry) -> bool:
    d = e.notice.deadline
    return d is not None and not e.expired and (d.date() - datetime.now().date()).days <= URGENT_DAYS


def head(e: inbox.Entry) -> str:
    n = e.notice
    return f"{dday(e)} · {n.title} · {fmt_krw(n.estimated_price)} · {fmt_deadline(n.deadline)}"


def why_excluded(item) -> str:
    miss = item.rule.near_miss
    if "region" in item.rule.reasons:
        return ", ".join("참가 가능 지역이 아님" if r == "region" else r for r in item.rule.reasons)
    if not miss:
        return ", ".join(item.rule.reasons)
    name, direction = ("상한", "높음") if miss["side"] == "above" else ("하한", "낮음")
    return f"금액이 {name} {fmt_krw(miss['limit'])}보다 {miss['ratio'] * 100:.1f}% {direction}"


def facts(e: inbox.Entry) -> None:
    """정하기 전에 보는 기본 정보. 한 줄에 하나씩."""
    n, item = e.notice, e.item
    due = dday(e)
    if n.deadline:
        left = due.removeprefix("마감 ")
        due = f"{fmt_deadline(n.deadline).removeprefix('마감 ')} · " + (f":red[**{left}**]" if urgent(e) else left)
    rows = [("마감", due.removeprefix("마감 ")), ("금액", fmt_krw(n.estimated_price)),
            ("기관", md(n.agency) or "미기재"), ("계약방법", md(n.contract_method) or "미기재")]
    if n.allowed_regions:
        rows.append(("참가 가능 지역", md(short_list(n.allowed_regions))))
    if n.license_names:
        rows.append(("필요한 면허", f"{md(', '.join(n.license_names))} (보유 여부는 직접 확인)"))
    st.markdown("  \n".join(f":gray[{k}]  {v}" for k, v in rows))
    if "check:region" in item.rule.reasons:
        known = f"참가 가능 지역이 {md(short_list(n.allowed_regions))}입니다" if n.allowed_regions else "참가 가능 지역을 조회하지 못했습니다"
        st.warning(f"지역 확인 필요: {known}. 원문에서 참가할 수 있는지 확인하세요.")
    if item.rule.decision != "pass":
        st.markdown(f"**기본 조건(분류·금액·지역)에서 제외** {md(why_excluded(item))}")


def opinion(e: inbox.Entry) -> None:
    """AI 의견과 근거 인용."""
    item = e.item
    if item.llm is None:
        return
    st.divider()
    if not item.llm.ok:
        st.warning(f"AI 판정에 실패했습니다. 원문을 보고 정해 주세요. ({md(item.llm.error)})")
        return
    ev = EVIDENCE[item.evidence.status] if item.evidence else "인용 없음"
    st.markdown(f"**AI 의견: {CHOICES[item.llm.label]}**  ({ev})")
    st.markdown(md(item.llm.summary))
    for r in item.llm.reasons:
        st.markdown(f"> {md(r.quote)}  :gray[(공고 {FIELD_LABELS.get(r.field, r.field)}에서 인용)]")


def ai_tag(e: inbox.Entry) -> str:
    if e.item.llm is not None and not e.item.llm.ok:
        return "AI 실패"
    return CHOICES[suggested_label(e.item)]


def choose(db: Path, e: inbox.Entry) -> None:
    """한 번 눌러 정한다. AI 의견과 같으면 동의, 다르면 수정으로 남는다. 정하기 전에는 AI 의견을, 정한 뒤에는 내 결정을 강조한다."""
    llm = e.item.llm
    suggested = llm.label if llm is not None and llm.ok else None  # 판정에 실패했으면 동의할 의견이 없다
    current = e.item.human.label if e.item.human else suggested
    for col, (label, name) in zip(st.columns(3), CHOICES.items()):
        if col.button(name, key=f"pick-{label}-{e.notice.notice_id}", type="primary" if label == current else "secondary",
                      width="stretch"):
            if e.item.human is None or e.item.human.label != label:
                inbox.decide(db, e.notice.notice_id, "agree" if label == suggested else "edit", label)
            st.rerun()


def select(tab: str, entries: list[inbox.Entry], column: str, value) -> inbox.Entry:
    """표의 아무 칸이나 누르면 그 줄의 공고를 고른다. 처음에는 첫 줄, 정해서 목록에서 빠지면 그 자리의 다음 공고."""
    ids = [e.notice.notice_id for e in entries]
    key = f"tbl-{tab}-{zlib.crc32(' '.join(ids).encode())}"  # 목록이 바뀌면 새 표: 옛 선택 위치가 다른 공고를 가리키지 않게
    cells = st.session_state[key]["selection"]["cells"] if key in st.session_state else []
    prev = st.session_state.get(f"sel-{tab}")
    if cells and cells[0][0] < len(ids):
        i = cells[0][0]
    else:
        i = ids.index(prev) if prev in ids else min(st.session_state.get(f"pos-{tab}", 0), len(ids) - 1)
    st.session_state[f"sel-{tab}"], st.session_state[f"pos-{tab}"] = ids[i], i
    def paint(row):
        styles = ["background-color: rgba(255, 75, 75, 0.18)" if row.name == i else ""] * len(row)
        if urgent(entries[row.name]):
            styles[0] += "; color: #c92a2a; font-weight: 600"  # 첫 열(마감)
        return styles

    table = pd.DataFrame([{"마감": dday(e).removeprefix("마감 "),
                           "제목": ("[지역 확인] " if "check:region" in e.item.rule.reasons else "") + e.notice.title,
                           "금액": fmt_krw(e.notice.estimated_price), column: value(e)} for e in entries])
    st.dataframe(
        table.style.apply(paint, axis=1),
        key=key, hide_index=True, on_select="rerun", selection_mode="single-cell",
        # 폭의 합을 1280px 화면의 왼쪽 칸에 맞춘다. 넓은 화면에서는 늘어난다
        column_config={name: st.column_config.TextColumn(width=w)
                       for name, w in (("마감", 65), ("제목", 340), ("금액", 115), (column, 110))},
        height=min(35 * (len(entries) + 1) + 3, 700))
    return entries[i]


def board(db: Path, tab: str, entries: list[inbox.Entry], column: str, value) -> None:
    """왼쪽 표에서 훑고 오른쪽에서 읽고 정한다. 목록은 움직이지 않는다."""
    left, right = st.columns([3, 2], gap="medium")
    with left:
        e = select(tab, entries, column, value)
    with right.container(border=True):
        title, link = st.columns([7, 3])
        title.markdown(f"#### {md(e.notice.title)}")
        if e.notice.detail_url and e.notice.detail_url.startswith("https://"):
            link.link_button("원문 열기", e.notice.detail_url, width="stretch")
        facts(e)
        choose(db, e)
        label = e.item.human.label if e.item.human else suggested_label(e.item)
        if label == "지원 검토":
            proposal_button(db.parent, e)
        opinion(e)


def proposal_button(data_dir: Path, e: inbox.Entry) -> None:
    try:
        data = docx_for(e.notice, data_dir)
    except company.CompanyError as err:
        st.error(str(err))
        return
    except ImportError:
        st.error('Word 파일을 만들 라이브러리가 없습니다. `pip install -e ".[dev,app]"`를 실행하세요.')
        return
    st.download_button("제안서 골격 내려받기", data, f"proposal_{e.notice.notice_id}.docx",
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                       key=f"draft-{e.notice.notice_id}", on_click="ignore")


def company_tab(data_dir: Path) -> None:
    st.caption("여기에 적은 내용으로 공고를 판정합니다. 다음 수집부터 적용되고, 이미 판정한 공고는 다시 판정하지 않습니다. "
               "지금은 SW(ICT 서비스) 용역만 판정합니다.")
    try:
        saved, p = company.load_team(data_dir), load_profile()
    except company.CompanyError as e:
        st.error(f"{e}. 파일을 고치거나 다른 곳으로 옮긴 뒤 새로고침하세요. 그때까지 아침 실행도 실패합니다.")
        return
    if saved is None:
        st.info("저장하기 전에는 기본(P1) 소개로 판정합니다.")
    name = st.text_input("회사(팀) 이름", value=saved.name if saved else "", key="c-name", placeholder=p.name)
    makes = st.multiselect("주로 만드는 것", company.MAKES, default=saved.makes if saved else [], key="c-makes")
    good_at = st.text_area("잘하는 것", value=saved.good_at if saved else "", key="c-good", placeholder="예: 지도를 쓰는 업무 화면")
    not_doing = st.text_area("하지 않는 일", value=saved.not_doing if saved else "", key="c-not", placeholder="예: 장비 납품, 시설 관리")
    left, right = st.columns(2)
    low = left.number_input("최소 금액(만 원)", min_value=0, step=500, key="c-min",
                            value=(saved.price_min if saved else p.price_min) // 10_000)
    high = right.number_input("최대 금액(만 원)", min_value=1, step=500, key="c-max",
                              value=(saved.price_max if saved else p.price_max) // 10_000)
    current = saved.region if saved else next((r for r in p.regions if r in REGIONS), REGIONS[0])
    region = st.selectbox("회사 소재지(본점)", REGIONS, index=REGIONS.index(current), key="c-region",
                          help="참가 가능 지역에 없는 공고는 '참가 불가'로 뺍니다.")
    words = st.text_input("관심 키워드(쉼표로 구분, 비우면 기본값)", value=", ".join(saved.keywords) if saved else "", key="c-words")
    st.markdown("**판정에 전달되는 소개**")
    st.text(company.compose(makes, good_at, not_doing) or "아직 적은 내용이 없습니다.")
    if st.button("저장", key="c-save", type="primary"):
        try:
            company.save_team(data_dir, company.Team(
                name=name.strip() or p.name, region=region, makes=makes, good_at=good_at, not_doing=not_doing,
                price_min=int(low) * 10_000, price_max=int(high) * 10_000,
                keywords=[w.strip() for w in words.split(",") if w.strip()]))
        except ValidationError as e:
            st.error(" / ".join(x["msg"].removeprefix("Value error, ") for x in e.errors()))
        else:
            st.success("저장했습니다.")


def main() -> None:
    st.set_page_config(page_title="입찰 전결", layout="wide")
    s = Settings.load()
    db = s.data_dir / "ops.db"
    st.html(STYLE)
    title, option = st.columns([4, 1], vertical_alignment="center")
    title.title("입찰 전결 · 결재함")
    if not db.exists():
        st.info("운영 데이터가 없습니다. 먼저 `python -m g2b_ax.run_daily`를 실행하세요.")
        company_tab(s.data_dir)
        return
    include_expired = option.checkbox("마감 지난 공고 보기", value=False)
    entries = inbox.load_entries(db)
    if not include_expired:
        entries_shown = [e for e in entries if not e.expired]
    else:
        entries_shown = entries
    waiting = inbox.pending(entries, include_expired=include_expired)
    recent = datetime.now() - timedelta(days=7)  # 마감이 막 지난 것도 알리고, 오래된 것은 쌓이지 않게 뺀다
    called_off = [e for e in inbox.cancelled(entries)
                  if include_expired or e.notice.deadline is None or e.notice.deadline >= recent]
    entries_shown = [e for e in entries_shown if not e.cancelled_by]
    done = [e for e in entries if e.item.human is not None and not e.cancelled_by]  # 마감이 지나도 남긴다
    auto = [e for e in entries_shown if e.item.route == "auto" and e.item.rule.decision == "pass" and e.item.human is None]

    near = [e for e in entries_shown if e.item.rule.near_miss and e.item.human is None]

    # 지역 때문에만 빠진 공고(분류·금액은 맞는 것). 지사·공동수급이면 사람이 살릴 수 있다
    out_of_region = [e for e in entries_shown if e.item.human is None
                     and [r for r in e.item.rule.reasons if not r.startswith(("missing:", "check:"))] == ["region"]]

    if called_off:
        lines = [f"{md(head(e))}{cancel_link(e)}" for e in called_off]
        st.warning("**취소됨**: 지원 검토였던 공고입니다. 작업 중이면 원문을 확인하세요."  # 1건이면 한 줄에 쓴다
                   + (f"  {lines[0]}" if len(lines) == 1 else "\n\n" + "\n".join(f"- {x}" for x in lines)))

    counts = {"결재 대기": len(waiting), "자동 지원 검토": len(auto), "결정함": len(done), "금액 기준 근접": len(near), "참가 불가": len(out_of_region),
              "회사 소개": None, "평가 결과": None}
    labels = [name if n is None else f"{name} {n}" for name, n in counts.items()]
    # 결정하면 건수가 바뀌어 라벨이 달라진다: 보던 탭을 새 라벨로 옮겨 주지 않으면 첫 탭으로 돌아간다
    seen = st.session_state.get("tabs")
    if seen and seen not in labels:
        st.session_state["tabs"] = next((l for l in labels if l.rstrip("0123456789 ") == seen.rstrip("0123456789 ")), labels[0])
    t_wait, t_auto, t_done, t_near, t_region, t_company, t_eval = st.tabs(labels, key="tabs", on_change="rerun")

    with t_near:
        st.caption(f"금액이 범위를 {load_rules().near_miss_ratio:.0%} 이내로 벗어나 AI에게 묻지 않고 뺀 공고입니다. "
                   "지원하고 싶으면 '지원 검토'를, 다시 볼 필요가 없으면 '제외'를 누르세요. 정한 공고는 결정함으로 갑니다.")
        if near:
            board(db, "near", near, "벗어난 폭",
                  lambda e: f"{'+' if e.item.rule.near_miss['side'] == 'above' else '-'}{e.item.rule.near_miss['ratio'] * 100:.1f}%")
        else:
            st.info("금액 기준에 근접해 제외한 공고가 없습니다.")

    with t_region:
        st.caption("분류와 금액은 맞지만 참가 가능 지역이 아니어서 뺀 공고입니다. 지사가 있는 등 참가할 수 있으면 '지원 검토'를 누르세요.")
        if out_of_region:
            board(db, "region", out_of_region, "참가 가능 지역", lambda e: short_list(e.notice.allowed_regions, 1))
        else:
            st.info("지역 때문에 뺀 공고가 없습니다.")

    with t_company:
        company_tab(s.data_dir)

    with t_wait:
        if not waiting:
            st.success("대기 중인 공고가 없습니다.")
        else:
            first = [e for e in waiting if suggested_label(e.item) != "제외"]
            soon = [e for e in waiting if urgent(e)]
            for col, (name, n) in zip(st.columns([1, 1, 1, 2]), [("먼저 볼 것", len(first)), (f"마감 {URGENT_DAYS}일 이내", len(soon)),
                                                                 ("AI가 제외로 본 것", len(waiting) - len(first))]):
                col.metric(name, f"{n}건")
            st.caption("왼쪽 표에서 줄을 누르면 오른쪽에 내용이 나옵니다. 강조된 버튼이 AI 의견입니다(AI 판정에 실패하면 강조가 없습니다).")
            board(db, "wait", waiting, "AI 의견", ai_tag)

    with t_auto:
        st.caption("기본 조건을 통과했고 AI가 지원 검토라고 했으며 인용이 공고와 일치한 공고입니다. 판정이 맞는지는 원문으로 확인하세요.")
        if auto:
            board(db, "auto", auto, "AI 의견", ai_tag)
        else:
            st.info("자동 지원 검토 공고가 없습니다.")

    with t_done:
        if not done:
            st.info("아직 정한 공고가 없습니다.")
        else:
            board(db, "done", done, "내 결정", lambda e: CHOICES[e.item.human.label])
        if done:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "support.csv"
                live = [e for e in entries if not e.cancelled_by]
                export_csv([e.item for e in live], {e.notice.notice_id: e.notice for e in live}, path)
                st.download_button("지원 검토 CSV 내려받기", path.read_bytes(), "support.csv", "text/csv")

    with t_eval:
        reports = sorted((ROOT / "docs" / "eval").glob("results-*.md"))
        dev = s.data_dir / "dev_report.md"
        if reports:
            st.markdown(reports[-1].read_text(encoding="utf-8"))
        elif dev.exists():
            st.caption("개발용 20건 결과입니다(평가용 결과가 아닙니다).")
            st.markdown(dev.read_text(encoding="utf-8"))
        else:
            st.info("아직 평가를 실행하지 않았습니다.")


main()
