"""라벨링 화면.  streamlit run app/label_app.py

`<G2B_DATA_DIR>/labels/label_sheet.csv`를 한 건씩 보여 주고 같은 파일에 저장한다.
라벨 기준(docs/eval/label_criteria.md)대로 원문 링크·마감일·AI 판정은 보여 주지 않는다.
"""
import csv
import sys
import time
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from g2b_ax.config import Settings  # noqa: E402
from g2b_ax.deliver import fmt_krw  # noqa: E402

LABEL_COL = "라벨(지원 검토/제외/애매)"
TIME_COL = "걸린 시간(초, 개발용만)"
LABELS = ["지원 검토", "제외", "애매"]
SHOWN = ["기관", "분류", "계약방법", "낙찰방법", "공고종류"]
GUIDE = """위에서부터 먼저 해당하는 것을 고릅니다.
1. 취소공고 → 제외
2. 금액과 지역은 보지 않고 업무 내용만 판단 (범위 밖은 코드가 "제외"로 계산)
3. 핵심 업무가 응용 SW 개발·고도화·유지보수(정보시스템 구축·운영 포함) → 지원 검토
4. SW가 아님이 분명(시설·청소·건설·행사·교육·장비 유지보수·무인기기 등) → 제외
5. 공고 정보만으로 판단 불가 → 애매 (메모에 이유)
v2 추가: 보안관제, 데이터 입력·전산화·검증 대행, 서비스 종료 조치 → 제외
v2 추가: PMO·감리, 장비·서버 임차가 섞인 사업 → 애매"""


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write(path: Path, rows: list[dict]) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def save(path: Path, number: str, label: str, memo: str, seconds: float) -> None:
    rows = read(path)  # 저장 직전에 다시 읽어 다른 행의 변경을 덮어쓰지 않는다
    row = next(r for r in rows if r["번호"] == number)
    old = row[LABEL_COL].strip()
    if old and old != label and "(처음:" not in memo:  # 기준 문서: 바꾸면 처음 값도 남긴다
        memo = f"{memo} (처음: {old})".strip()
    if not old and row["split"] == "dev" and not row[TIME_COL]:  # 처음 잰 시간은 덮지 않는다
        row[TIME_COL] = str(round(seconds))
    row[LABEL_COL], row["메모"] = label, memo
    write(path, rows)


def price(text: str) -> str:
    return fmt_krw(int(float(text))) if text.strip() else "금액 없음"


def main() -> None:
    st.set_page_config(page_title="라벨링", layout="centered")
    path = Settings.load().data_dir / "labels" / "label_sheet.csv"
    if not path.exists():
        st.error(f"라벨 시트가 없습니다: {path}")
        return
    rows = sorted(read(path), key=lambda r: r["split"] != "dev")  # 시간을 재는 개발용 먼저
    todo = [r for r in rows if not r[LABEL_COL].strip()]
    st.progress((len(rows) - len(todo)) / len(rows), text=f"{len(rows) - len(todo)} / {len(rows)}건 완료")
    with st.sidebar:
        st.text(GUIDE)
        by_number = {r["번호"]: r for r in rows}
        review = st.toggle("전체 다시 확인", key="review")
        back = st.selectbox("이미 붙인 라벨 고치기", [""] + [r["번호"] for r in rows if r[LABEL_COL].strip()],
                            format_func=lambda n: f"{n}. {by_number[n]['제목']}" if n else "선택 안 함")
    if review:
        pos = st.session_state.setdefault("pos", 0)
        if pos >= len(rows):
            st.success("다시 확인이 끝났습니다. 처음부터 보려면 아래를 누르세요.")
            st.button("처음부터", on_click=lambda: st.session_state.update(pos=0))
            return
        row = rows[pos]
        st.info(f"{pos + 1} / {len(rows)} · 지금 라벨: {row[LABEL_COL]} (맞으면 같은 버튼)")
        st.button("이전", disabled=pos == 0, on_click=lambda: st.session_state.update(pos=pos - 1))
    elif back:
        row = by_number[back]
        st.info(f"지금 라벨: {row[LABEL_COL]}")
    elif todo:
        row = todo[0]
    else:
        st.success("모두 끝났습니다.")
        return

    number = row["번호"]
    if st.session_state.get("number") != number:  # 새 공고가 보일 때부터 시간을 잰다
        st.session_state.number, st.session_state.start = number, time.time()

    st.subheader(row["제목"].replace("[", "\\[").replace("~", "\\~"))
    st.metric("추정가격", price(row["추정가격(원)"]))
    st.text("\n".join(f"{k}: {row[k] or '미기재'}" for k in SHOWN))
    memo = st.text_input("메모 (애매면 이유)", value=row["메모"], key=f"memo-{number}-{row[LABEL_COL]}-{row['메모']}")  # 저장 뒤에는 새 값으로 다시 그린다
    for col, label in zip(st.columns(3), LABELS):
        if col.button(label, key=f"{label}-{number}", use_container_width=True):
            try:
                save(path, number, label, memo, time.time() - st.session_state.start)
            except PermissionError:
                st.error("저장하지 못했습니다. 엑셀에서 label_sheet.csv를 닫고 다시 누르세요.")
                return
            if review:
                st.session_state.pos += 1
            st.rerun()


main()
