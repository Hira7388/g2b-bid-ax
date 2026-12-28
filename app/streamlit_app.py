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
import streamlit.components.v1 as components
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "app"))

import brand  # noqa: E402
from g2b_ax import attachments, auth, company, inbox  # noqa: E402
from g2b_ax.config import Settings  # noqa: E402
from g2b_ax.deliver import export_csv, fmt_deadline, fmt_krw  # noqa: E402
from g2b_ax.draft import docx_for  # noqa: E402
from g2b_ax.eligibility import REGIONS, short_list  # noqa: E402
from g2b_ax.llm import FIELD_LABELS  # noqa: E402
from g2b_ax.review_queue import suggested_label  # noqa: E402
from g2b_ax.rules import load_profile, load_rules  # noqa: E402

EVIDENCE = {"verified": "공고와 일치", "unverified": "공고에서 그대로 찾지 못함", "missing": "인용 없음"}
CHOICES = {"지원 검토": "지원 검토", "제외": "제외", "애매": "보류"}  # 저장하는 라벨 -> 버튼에 쓰는 말
EVIDENCE_SHORT = {"verified": "공고와 일치", "unverified": "인용 확인 필요", "missing": "인용 없음"}
AI_COLORS = {"지원 검토": "background-color: #C6DFF5; color: #0B4A8C", "보류": "background-color: #FCE9C2; color: #6E4300",
             "제외": "background-color: #E4E9ED; color: #455A6B"}
URGENT_DAYS = 3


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


def registration_deadline(n) -> datetime | None:
    try:
        return datetime.strptime(str(n.raw.get("bidQlfctRgstDt") or "")[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def more_facts(e: inbox.Entry) -> None:
    """정할 때 참고하는 나머지 공고 항목. 결정 버튼과 첨부 버튼을 밀어내지 않게 맨 아래에 둔다. 없는 값은 쓰지 않는다."""
    raw = e.notice.raw
    rows = [("세부 분류", raw.get("pubPrcrmntClsfcNm")), ("공동수급", raw.get("cmmnSpldmdMethdNm")),
            ("낙찰방법", e.notice.award_method),
            ("업종 제한", "있음 (첨부의 참가 자격에서 확인)" if raw.get("indstrytyLmtYn") == "Y" else None)]
    text = "  \n".join(f":gray[{k}]  {md(str(v))}" for k, v in rows if v)
    if text:
        st.divider()
        st.markdown(text)


def needs_check(e: inbox.Entry) -> bool:
    """AI가 댄 인용을 공고에서 확인하지 못했다. 사람이 원문을 봐야 한다."""
    return e.item.llm is not None and e.item.llm.ok and (e.item.evidence is None or e.item.evidence.status != "verified")


def summary(e: inbox.Entry) -> None:
    """정할 때 보는 것을 버튼 바로 위에 모은다: 네 칸, 놓치면 안 되는 경고, AI 의견 요약."""
    n, item = e.notice, e.item
    due = dday(e).removeprefix("마감 ")
    rows = [("마감", due, fmt_deadline(n.deadline).removeprefix("마감 ") if n.deadline else "", "urgent" if urgent(e) else ""),
            ("금액", fmt_krw(n.estimated_price).removeprefix("금액 "), "", "")]
    if item.llm is None:  # 규칙에서 빠져 AI에게 묻지 않은 공고
        rows += [("기관", n.agency or "미기재", "", ""), ("계약방법", n.contract_method or "미기재", "", "")]
    elif not item.llm.ok:
        rows += [("AI 의견", "판정 실패", "", "check"), ("근거", "원문 확인 필요", "", "check")]
    else:
        rows += [("AI 의견", CHOICES[item.llm.label], "", ""),
                 ("근거", EVIDENCE_SHORT[item.evidence.status if item.evidence else "missing"], "", "check" if needs_check(e) else "")]
    st.html(brand.facts(rows))
    if n.estimated_price is not None:
        r = load_rules()
        if r.price_min is not None or r.price_max is not None:
            st.html(brand.budget_bar(
                n.estimated_price, r.price_min, r.price_max,
                fmt_krw(n.estimated_price).removeprefix("금액 "),
                fmt_krw(r.price_min).removeprefix("금액 ") if r.price_min else "0원",
                fmt_krw(r.price_max).removeprefix("금액 ") if r.price_max else "상한 없음",
            ))
    registration = registration_deadline(n)
    if registration and not e.expired and registration - datetime.now() <= timedelta(days=1):
        # 등록 마감은 거의 모든 공고에서 입찰 마감 전날 저녁이다. 정말 급할 때만 여기서 알린다
        late = registration <= datetime.now()
        st.markdown(f"입찰자격 등록 {registration:%m/%d %H:%M}까지 · "
                    + (":red[**등록 마감 지남**] (등록돼 있지 않으면 참가할 수 없음)" if late else ":red[**하루 안에 마감**]"))
    if "check:region" in item.rule.reasons:
        known = f"참가 가능 지역이 {md(short_list(n.allowed_regions))}입니다" if n.allowed_regions else "참가 가능 지역을 조회하지 못했습니다"
        st.warning(f"지역 확인 필요: {known}. 원문에서 참가할 수 있는지 확인하세요.")
    if item.rule.decision != "pass":
        st.markdown(f"**기본 조건(분류·금액·지역)에서 제외** {md(why_excluded(item))}")
    if item.llm is not None and not item.llm.ok:
        st.warning(f"AI 판정에 실패했습니다. 원문을 보고 정해 주세요. ({md(item.llm.error)})")
    elif item.llm is not None:
        st.markdown(md(item.llm.summary))


def quotes(e: inbox.Entry) -> None:
    """AI 의견의 근거 인용."""
    item = e.item
    if item.llm is None or not item.llm.ok:
        return
    st.markdown(f"**AI가 인용한 문장**  ({EVIDENCE[item.evidence.status if item.evidence else 'missing']})")
    for r in item.llm.reasons:
        st.markdown(f"> {md(r.quote)}  :gray[(공고 {FIELD_LABELS.get(r.field, r.field)}에서 인용)]")


def facts(e: inbox.Entry) -> None:
    """네 칸에 없는 기본 정보. 한 줄에 하나씩."""
    n = e.notice
    rows = []
    registration = registration_deadline(n)
    if registration:
        rows.append(("입찰자격 등록", f"{registration:%m/%d %H:%M}까지"))
    if e.item.llm is not None:
        rows += [("기관", md(n.agency) or "미기재"), ("계약방법", md(n.contract_method) or "미기재")]
    if n.allowed_regions:
        rows.append(("참가 가능 지역", md(short_list(n.allowed_regions))))
    if n.license_names:
        rows.append(("필요한 면허", f"{md(', '.join(n.license_names))} (보유 여부는 직접 확인)"))
    if rows:
        st.divider()
        st.markdown("  \n".join(f":gray[{k}]  {v}" for k, v in rows))


def ai_tag(e: inbox.Entry) -> str:
    if e.item.llm is not None and not e.item.llm.ok:
        return "AI 실패"
    return CHOICES[suggested_label(e.item)]


def save_decision(db: Path, e: inbox.Entry, label: str, note: str = "") -> None:
    """저장하고, 다시 그린 화면에 보여 줄 공고(또는 저장하지 못한 이유)를 남긴다. 그 사이 다른 사람이 정했으면 덮어쓰지 않는다."""
    llm = e.item.llm
    agreed = llm is not None and llm.ok and llm.label == label  # 판정에 실패했으면 동의할 의견이 없다
    try:
        inbox.decide(db, e.notice.notice_id, "agree" if agreed else "edit", label, user=st.session_state.get("email"),
                     note=note, seen_id=e.decision_id)
    except inbox.AlreadyDecided as err:
        st.session_state["message"] = (f"{md(err.user) or '다른 사람'}이(가) 먼저 '{CHOICES[err.label]}'(으)로 정해 "
                                       f"저장하지 않았습니다: {md(e.notice.title)}")
        return
    except (ValueError, KeyError) as err:  # 화면을 본 뒤 공고가 취소되었거나 판정이 바뀌었다
        reason = err.args[0] if isinstance(err, ValueError) else "공고를 찾을 수 없습니다"
        st.session_state["message"] = f"저장하지 않았습니다. {md(str(reason))}: {md(e.notice.title)}"
        return
    st.session_state["last"] = e.notice.notice_id


def last_decision(db: Path, entries: list[inbox.Entry]) -> None:
    """방금 이 화면에서 정한 공고를 다음 결정까지 띄워 둔다. 잘못 눌렀으면 여기서 바로 바꾼다."""
    e = next((e for e in entries if e.notice.notice_id == st.session_state.get("last") and e.item.human and not e.cancelled_by), None)
    if e is None:
        return
    title = e.notice.title if len(e.notice.title) <= 30 else e.notice.title[:30] + "…"
    with st.container(key="last", horizontal=True, vertical_alignment="center"):
        st.markdown(f"{md(title)}: **{CHOICES[e.item.human.label]}**" + (" (결재 대기에 남김)" if e.held else ""), width="content")
        if st.button("결정 바꾸기", key="change-last"):
            open_change(db, e)


def open_change(db: Path, e: inbox.Entry) -> None:
    for key in ("new", "why"):  # 전에 열었을 때 고르거나 적은 값이 남지 않게
        st.session_state.pop(f"{key}-{e.notice.notice_id}", None)
    st.dialog("결정 바꾸기")(change_form)(db, e)


def choose(db: Path, e: inbox.Entry) -> None:
    """아직 정하지 않은 공고: 한 번 눌러 정한다. AI 의견을 강조한다. AI 의견과 같으면 동의, 다르면 수정으로 남는다."""
    llm = e.item.llm
    suggested = llm.label if llm is not None and llm.ok else None
    for col, (label, name) in zip(st.columns(3), CHOICES.items()):
        if col.button(name, key=f"pick-{label}-{e.notice.notice_id}", type="primary" if label == suggested else "secondary",
                      width="stretch"):
            if e.item.human is None or e.item.human.label != label:
                save_decision(db, e, label)
            st.rerun()
    if e.held:
        st.caption(f"보류 중 · {by_whom(e)}")


def by_whom(e: inbox.Entry) -> str:
    return " · ".join(x for x in (md(e.decided_by), f"{e.item.human.at:%m/%d %H:%M}") if x)


def decided(db: Path, e: inbox.Entry) -> None:
    """이미 정한 공고: 실수로 바뀌지 않게 결과만 보여 주고, '결정 바꾸기'를 눌러야 고칠 수 있다."""
    ai = "묻지 않음" if e.item.llm is None else CHOICES[e.item.llm.label] if e.item.llm.ok else "판정 실패"
    st.html(brand.record("통과" if e.item.rule.decision == "pass" else "제외", ai, CHOICES[e.item.human.label]))
    result, change = st.columns([7, 3], vertical_alignment="center")
    result.markdown(f"**결정: {CHOICES[e.item.human.label]}**  \n:gray[{by_whom(e)}]")
    if change.button("결정 바꾸기", key=f"change-{e.notice.notice_id}", width="stretch"):
        open_change(db, e)
    past = inbox.history(db, e.notice.notice_id)
    if len(past) > 1:
        st.markdown("**결정 이력**  \n" + "  \n".join(
            " · ".join(x for x in (f"{h.at:%m/%d %H:%M}", CHOICES[h.label], md(h.user), md(h.note)) if x) for h in past))


def change_form(db: Path, e: inbox.Entry) -> None:
    nid = e.notice.notice_id
    st.markdown(f"{md(e.notice.title)}  \n지금 결정: **{CHOICES[e.item.human.label]}**")
    st.radio("새 결정", [n for label, n in CHOICES.items() if label != e.item.human.label], key=f"new-{nid}", horizontal=True)
    st.text_input("바꾸는 이유 (선택)", key=f"why-{nid}", max_chars=200)

    def save() -> None:
        label = next(k for k, n in CHOICES.items() if n == st.session_state[f"new-{nid}"])
        save_decision(db, e, label, st.session_state[f"why-{nid}"])

    if st.button("저장", key=f"save-{nid}", type="primary", on_click=save):
        st.rerun()


def ordered(tab: str, entries: list[inbox.Entry]) -> list[inbox.Entry]:
    """표 위에서 고른 순서. 열 제목을 눌러 정렬한 것과 달리 공고를 정해도 유지되고, 다음 공고도 이 순서로 고른다."""
    first = "추천 순" if tab == "wait" else "마감 순"
    choices = [first, *(["마감 순"] if tab == "wait" else []), "금액 큰 순", "금액 작은 순"]
    choice = st.segmented_control("정렬", choices, default=first, key=f"order-{tab}", label_visibility="collapsed") or first
    if choice == "추천 순":  # 급한 것 먼저, 그다음은 받은 순서(AI 의견 순). 보류한 것은 각 묶음의 끝
        return sorted(entries, key=lambda e: (0, e.held, e.notice.deadline) if urgent(e) else (1, e.held, datetime.min))
    if choice == "마감 순":
        return sorted(entries, key=lambda e: (e.expired, e.notice.deadline is None, e.notice.deadline or datetime.max))
    sign = -1 if choice == "금액 큰 순" else 1
    return sorted(entries, key=lambda e: (e.notice.estimated_price is None, sign * (e.notice.estimated_price or 0)))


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
        styles = ["background-color: " + ("#D8E8F6" if row.name == i else "#FFFFFF")] * len(row)
        if urgent(entries[row.name]):
            styles[0] += "; color: #B42318; font-weight: 600"  # 첫 열(마감)
        if column == "AI 의견":
            styles[-1] = AI_COLORS.get(row.iloc[-1], styles[-1])
        return styles

    # 열 제목을 누르면 값으로 정렬된다. 마감은 날짜, 금액은 숫자로 두고(글자면 D-11이 D-4보다 앞선다) 보이는 글자만 바꾼다
    last = [value(e) for e in entries]
    table = pd.DataFrame({
        "마감": pd.to_datetime(pd.Series([e.notice.deadline for e in entries], dtype="datetime64[s]")),
        "제목": [("[보류 중] " if e.held else "") + ("[지역 확인] " if "check:region" in e.item.rule.reasons else "")
               + ("[인용 확인] " if tab == "wait" and needs_check(e) else "") + e.notice.title
               for e in entries],
        "금액": pd.Series([e.notice.estimated_price for e in entries], dtype="Int64"), column: last})
    dues = {pd.Timestamp(e.notice.deadline).floor("s"): dday(e).removeprefix("마감 ") for e in entries if e.notice.deadline}
    shown = {"마감": lambda v: "미기재" if pd.isna(v) else dues[v], "금액": lambda v: fmt_krw(None if pd.isna(v) else int(v))}
    config = {"마감": st.column_config.DatetimeColumn(width=60), "제목": st.column_config.TextColumn(width=300),
              "금액": st.column_config.NumberColumn(width=108)}
    if isinstance(last[0], float):
        shown[column], config[column] = "{:+.1%}".format, st.column_config.NumberColumn(width=110)
    else:
        config[column] = st.column_config.TextColumn(width=85 if column in ("AI 의견", "결정") else 110)
    st.dataframe(
        table.style.apply(paint, axis=1).format(shown),
        key=key, hide_index=True, on_select="rerun", selection_mode="single-cell",
        # 폭의 합을 1280px 화면의 왼쪽 칸에 맞춘다. 넓은 화면에서는 늘어난다
        column_config=config, placeholder="미기재",
        # 긴 목록은 오른쪽 상세 칸+결정 버튼과 아래 끝이 맞는 높이(1920x1080 창 기준)로 늘린다
        height=min(721, 35 * (len(entries) + 1) + 3))
    return entries[i]


def show_document(f: attachments.File, result: list[str] | str) -> None:
    st.markdown(f"**{md(f.name)}**")
    if isinstance(result, str):
        st.warning(f"{md(result)}. 원문에서 확인하세요.")
    else:
        sections = attachments.find_sections(result)
        missing = [name for name in (attachments.WORK, attachments.ELIGIBILITY) if name not in sections]
        st.caption("파일의 글자를 원문 순서대로 옮겼습니다. 그림과 표 모양은 빠집니다."
                   + (f" {', '.join(missing)} 제목은 찾지 못했습니다. 직접 찾아보세요." if missing else ""))
        components.html(brand.document(result, sections), height=560)
    st.link_button("원본 파일 내려받기", f.url)


def attachment_section(tab: str, e: inbox.Entry) -> None:
    """버튼을 누른 파일 1개만 받아 전체를 팝업으로 보여 준다. 과업 내용 위치에서 시작한다. 결과는 이 화면 세션에만 남는다."""
    files = attachments.files_of(e.notice)
    if not files:
        return
    st.divider()
    st.markdown("**첨부에서 과업 내용·참가 자격 확인**")
    st.caption("누르면 그 파일 1개를 나라장터에서 받아 읽고 저장하지 않습니다. 판정에는 반영하지 않습니다.")
    for i, f in enumerate(files):
        name = md(f"[{f.kind}] {f.label}" if f.kind else f.label)
        if not f.readable:
            st.link_button(f"{name} (직접 열기)", f.url)
            continue
        key = f"att-{tab}-{e.notice.notice_id}-{i}"
        if not st.button(f"{name} 읽기", key=key):
            continue
        url, result = st.session_state.get(f"{key}-result", (None, None))
        if url != f.url or not isinstance(result, list):  # 읽은 파일은 다시 받지 않고, 실패했던 것은 다시 시도한다
            try:
                st.session_state[f"{key}-result"] = (f.url, attachments.read_lines(f.url))
            except attachments.AttachmentError as err:
                st.session_state[f"{key}-result"] = (f.url, str(err))
        st.dialog("첨부 읽기", width="large")(show_document)(f, st.session_state[f"{key}-result"][1])


def board(db: Path, tab: str, entries: list[inbox.Entry], column: str, value) -> None:
    """왼쪽 표에서 훑고 오른쪽에서 읽고 정한다. 목록은 움직이지 않는다."""
    left, right = st.columns([11, 9], gap="medium")
    with left:
        e = select(tab, ordered(tab, entries), column, value)
    with right:
        with st.container(border=True, height=650, key=f"card-{tab}"):
            title, link = st.columns([7, 3])
            title.markdown(f"#### {md(e.notice.title)}")
            if e.notice.detail_url and e.notice.detail_url.startswith("https://"):
                link.link_button("원문 열기", e.notice.detail_url, width="stretch")
            summary(e)
            label = e.item.human.label if e.item.human else suggested_label(e.item)
            if label == "지원 검토":
                proposal_button(db.parent, e)
            quotes(e)
            facts(e)
            attachment_section(tab, e)
            more_facts(e)
        with st.container(key=f"act-{tab}"):
            (decided if tab == "done" else choose)(db, e)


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
    seen = st.session_state.setdefault("c-seen", saved)  # 이 화면을 열 때의 값. 그 뒤 남이 바꾼 것을 덮어쓰지 않게
    past = company.changes(data_dir)
    if past:
        st.caption("바꾼 기록  \n" + "  \n".join(
            " · ".join(x for x in (f"{c.at:%m/%d %H:%M}", md(c.user), ", ".join(c.fields)) if x) for c in past[:-6:-1]))
    if saved is None:
        st.info("저장하기 전에는 기본(P1) 소개로 판정합니다.")
    name = st.text_input("회사(팀) 이름", value=saved.name if saved else "", key="c-name", placeholder=p.name)
    makes = st.multiselect("주로 만드는 것", company.MAKES, default=saved.makes if saved else [], key="c-makes",
                           placeholder="해당하는 것을 모두 고르세요")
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
            team = company.Team(
                name=name.strip() or p.name, region=region, makes=makes, good_at=good_at, not_doing=not_doing,
                price_min=int(low) * 10_000, price_max=int(high) * 10_000,
                keywords=[w.strip() for w in words.split(",") if w.strip()])
            company.save_team(data_dir, team, user=st.session_state.get("email"), seen=seen)
        except company.CompanyChanged as e:
            st.error(f"{md(e.user) or '다른 사람'}이(가) 먼저 바꿔 저장하지 않았습니다. 브라우저를 새로고침해 바뀐 내용을 확인한 뒤 다시 적어 주세요.")
        except OSError as e:
            st.error(f"저장하지 못했습니다({type(e).__name__}). 데이터 폴더를 확인하세요.")
        except ValidationError as e:
            st.error(" / ".join(x["msg"].removeprefix("Value error, ") for x in e.errors()))
        else:
            st.session_state["c-seen"] = team
            st.success("저장했습니다.")


def require_login() -> None:
    """secrets 파일이 있으면 허용한 Google 계정만 들인다. 통과하지 못하면 여기서 화면 그리기를 멈춘다."""
    configured = auth.has_secrets_file()
    try:
        secrets = st.secrets.to_dict() if configured else {}
    except Exception:  # 파일이 깨졌으면 로컬 모드로 열지 않는다
        secrets = {}
    user = st.user.to_dict() if configured else {}
    g = auth.gate(configured, secrets, user, outside=auth.from_outside(st.context.headers))
    st.session_state["email"] = g.email if g.state == "ok" else None
    if g.state in ("ok", "local"):
        if g.state == "local":
            st.html(brand.bar("로그인 없는 로컬 모드"))
            return
        who, out = st.columns([8, 1], vertical_alignment="center")
        who.html(brand.bar(g.email))
        out.button("로그아웃", on_click=st.logout, width="stretch")
        return
    st.html(brand.INTRO)
    _, middle, _ = st.columns([1, 1, 1])
    with middle:
        if g.state == "broken":
            st.error("로그인 설정이 잘못됐습니다. `.streamlit/secrets.toml`의 `[auth]`와 `[team] emails`를 확인하세요.")
        elif g.state == "closed":
            st.error("로그인 설정이 없어 밖에서는 열 수 없습니다. 서버의 `.streamlit/secrets.toml`을 만든 뒤 화면을 다시 켜세요.")
        elif g.state == "denied":
            st.error(f"{md(g.email) or '이 계정'}은(는) 결재함을 볼 수 없습니다.")
            st.button("다른 계정으로 로그인", on_click=st.logout, width="stretch")
        else:
            st.button("Google 계정으로 로그인", type="primary", on_click=st.login, width="stretch")
    st.stop()


def main() -> None:
    st.set_page_config(page_title="입찰 전결", layout="wide")
    s = Settings.load()
    db = s.data_dir / "ops.db"
    st.html(brand.STYLE)
    require_login()
    if not db.exists():
        st.info("운영 데이터가 없습니다. 먼저 `python -m g2b_ax.run_daily`를 실행하세요.")
        company_tab(s.data_dir)
        return
    include_expired = st.checkbox("마감 지난 공고 보기", value=False, key="include-expired")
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
    done = [e for e in entries if e.item.human is not None and not e.held and not e.cancelled_by]  # 마감이 지나도 남긴다
    auto = [e for e in entries_shown if e.item.route == "auto" and e.item.rule.decision == "pass" and e.item.human is None]

    near = [e for e in entries_shown if e.item.rule.near_miss and e.item.human is None]

    # 지역 때문에만 빠진 공고(분류·금액은 맞는 것). 지사·공동수급이면 사람이 살릴 수 있다
    out_of_region = [e for e in entries_shown if e.item.human is None
                     and [r for r in e.item.rule.reasons if not r.startswith(("missing:", "check:"))] == ["region"]]

    warning = st.session_state.pop("message", None)
    if warning:
        st.warning(warning)

    if called_off:
        lines = [f"{md(head(e))}{cancel_link(e)}" for e in called_off]
        st.warning("**취소됨**: 지원 검토였던 공고입니다. 작업 중이면 원문을 확인하세요."  # 1건이면 한 줄에 쓴다
                   + (f"  {lines[0]}" if len(lines) == 1 else "\n\n" + "\n".join(f"- {x}" for x in lines)))

    undecided = [e for e in waiting if not e.held]  # 보류는 따로 센다
    counts = {"결재 대기": len(undecided), "자동 지원 검토": len(auto), "결정함": len(done), "금액 기준 근접": len(near), "참가 불가": len(out_of_region),
              "회사 소개": None, "평가 결과": None}
    labels = [name if n is None else f"{name} {n}" for name, n in counts.items()]
    # 결정하면 건수가 바뀌어 라벨이 달라진다: 보던 탭을 새 라벨로 옮겨 주지 않으면 첫 탭으로 돌아간다
    # 보던 탭의 라벨이 그대로여도 다른 탭의 건수가 바뀌면 탭 전체가 새로 그려지므로 매번 넣어 준다
    seen = st.session_state.get("tabs")
    if seen:
        st.session_state["tabs"] = next((l for l in labels if l.rstrip("0123456789 ") == seen.rstrip("0123456789 ")), labels[0])
    t_wait, t_auto, t_done, t_near, t_region, t_company, t_eval = st.tabs(labels, key="tabs", on_change="rerun")

    with t_near:
        st.caption(f"금액이 범위를 {load_rules().near_miss_ratio:.0%} 이내로 벗어나 AI에게 묻지 않고 뺀 공고입니다. "
                   "지원하고 싶으면 '지원 검토'를, 다시 볼 필요가 없으면 '제외'를 누르세요. 정한 공고는 결정함으로 갑니다.")
        if near:
            board(db, "near", near, "벗어난 폭",
                  lambda e: float(e.item.rule.near_miss["ratio"]) * (1 if e.item.rule.near_miss["side"] == "above" else -1))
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
            first = [e for e in undecided if suggested_label(e.item) != "제외"]
            soon = [e for e in waiting if urgent(e)]  # 보류한 것도 마감은 놓치면 안 된다
            for col, (name, n) in zip(st.columns([1, 1, 1, 1, 1]), [("먼저 볼 것", len(first)), (f"마감 {URGENT_DAYS}일 이내", len(soon)),
                                                                    ("AI가 제외로 본 것", len(undecided) - len(first)),
                                                                    ("보류 중", len(waiting) - len(undecided))]):
                col.metric(name, f"{n}건")
            st.caption("줄을 누르면 오른쪽에 내용이 나옵니다. 색이 찬 버튼이 AI 의견입니다. "
                       f"추천 순은 마감 {URGENT_DAYS}일 이내 먼저, 그다음 AI 의견 순이고 보류는 뒤로 갑니다.")
            board(db, "wait", waiting, "AI 의견", ai_tag)

    with t_auto:
        st.caption("기본 조건을 통과했고 AI가 지원 검토라고 했으며 인용이 공고와 일치한 공고입니다. "
                   "v2 평가에서 자동 지원 검토 23건 중 7건이 틀렸습니다. 첨부에서 과업 내용을 확인한 뒤 정하세요.")
        if auto:
            board(db, "auto", auto, "AI 의견", ai_tag)
        else:
            st.info("자동 지원 검토 공고가 없습니다.")

    with t_done:
        if not done:
            st.info("아직 정한 공고가 없습니다.")
        else:
            board(db, "done", done, "결정", lambda e: CHOICES[e.item.human.label])
        if done:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "support.csv"
                live = [e for e in entries if not e.cancelled_by]
                export_csv([e.item for e in live], {e.notice.notice_id: e.notice for e in live}, path)
                st.download_button("지원 검토 CSV 내려받기", path.read_bytes(), "support.csv", "text/csv")

    with t_eval:
        reports = sorted((ROOT / "docs" / "eval").glob("results-*.md"))
        dev = s.data_dir / "dev_report.md"
        summary_file = ROOT / "docs" / "eval" / "summary.md"
        if reports:
            st.markdown(summary_file.read_text(encoding="utf-8"))
            with st.expander("자세한 평가 결과 (개발자용)"):
                st.markdown(reports[-1].read_text(encoding="utf-8"))
        elif dev.exists():
            st.caption("개발용 20건 결과입니다(평가용 결과가 아닙니다).")
            st.markdown(dev.read_text(encoding="utf-8"))
        else:
            st.info("아직 평가를 실행하지 않았습니다.")

    if not (st.session_state.get("tabs") or "").startswith(("회사 소개", "평가 결과")):  # 입력란과 본문을 가리지 않게
        last_decision(db, entries)


main()
