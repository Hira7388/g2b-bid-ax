import csv
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
COLS = ["번호", "notice_id", "split", "제목", "기관", "추정가격(원)", "분류", "계약방법", "낙찰방법",
        "공고종류", "입찰마감", "원문 링크", "라벨(지원 검토/제외/애매)", "메모", "걸린 시간(초, 개발용만)"]


def test_label_screen_saves_and_hides_link(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    sheet = tmp_path / "labels" / "label_sheet.csv"
    sheet.parent.mkdir()
    with sheet.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for n, split in (("1", "eval"), ("2", "dev")):
            w.writerow(dict.fromkeys(COLS, "") | {"번호": n, "split": split, "제목": f"가상 공고 {n}",
                       "추정가격(원)": "120000000", "원문 링크": "https://example.invalid/x", "입찰마감": "2026-12-30"})
    monkeypatch.setenv("G2B_DATA_DIR", str(tmp_path))

    at = AppTest.from_file(str(ROOT / "app" / "label_app.py"), default_timeout=30).run()
    assert at.subheader[0].value == "가상 공고 2"  # 개발용 먼저
    assert "example.invalid" not in str([t.value for t in at.text])
    at.button(key="제외-2").click().run()

    with sheet.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[1]["라벨(지원 검토/제외/애매)"] == "제외" and rows[1]["걸린 시간(초, 개발용만)"].isdigit()
    assert rows[0]["라벨(지원 검토/제외/애매)"] == "" and rows[1]["원문 링크"] == "https://example.invalid/x"
    assert at.subheader[0].value == "가상 공고 1"

    at.toggle(key="review").set_value(True).run()
    assert at.subheader[0].value == "가상 공고 2"
    at.button(key="지원 검토-2").click().run()
    assert at.subheader[0].value == "가상 공고 1"
    with sheet.open(encoding="utf-8-sig", newline="") as f:
        changed = list(csv.DictReader(f))[1]
    assert changed["라벨(지원 검토/제외/애매)"] == "지원 검토" and "(처음: 제외)" in changed["메모"]

    # 다시 확인에서 같은 행을 또 저장해도 처음 값이 남는다
    for label in ("지원 검토", "애매"):
        next(b for b in at.button if b.label == "이전").click().run()
        at.button(key=f"{label}-2").click().run()
        with sheet.open(encoding="utf-8-sig", newline="") as f:
            memo = list(csv.DictReader(f))[1]["메모"]
        assert memo == "(처음: 제외)"

