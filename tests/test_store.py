import pytest

from g2b_ax.normalize import normalize
from g2b_ax.store import build_snapshot, connect, count, load_all, upsert

RAW = {"bidNtceNo": "R1", "bidNtceOrd": "000", "bidNtceNm": " 시스템 유지관리 ", "ntceInsttNm": "기관",
       "presmptPrce": "99998645", "bidClseDt": "2026-12-29 10:00:00", "bidNtceDt": "2026-12-16 00:01:07",
       "ntceKindNm": "등록공고", "pubPrcrmntLrgClsfcNm": "ICT 서비스", "ntceSpecDocUrl1": "https://x/a",
       "ntceSpecDocUrl2": "", "bidNtceDtlUrl": "https://x/d"}


def test_normalize_maps_and_cleans():
    n = normalize(RAW)
    assert (n.notice_id, n.title, n.estimated_price) == ("R1-000", "시스템 유지관리", 99998645)
    assert n.deadline.year == 2026 and n.attachment_urls == ["https://x/a"] and n.class_name == "ICT 서비스"


def test_normalize_missing_values_become_none():
    n = normalize({"bidNtceNo": "R2", "bidNtceNm": "t", "presmptPrce": "", "bidClseDt": ""})
    assert n.notice_id == "R2-000" and n.estimated_price is None and n.deadline is None


def test_upsert_roundtrip(tmp_path):
    c = connect(tmp_path / "ops.db")
    upsert(c, [normalize(RAW)]); upsert(c, [normalize(RAW)])
    assert count(c) == 1 and load_all(c)[0].title == "시스템 유지관리"


def test_snapshot_is_frozen(tmp_path):
    raw = tmp_path / "r.jsonl"
    import json
    raw.write_text(json.dumps(RAW, ensure_ascii=False) + "\n", encoding="utf-8")
    assert build_snapshot(raw, tmp_path / "snap.db") == 1
    with pytest.raises(FileExistsError):
        build_snapshot(raw, tmp_path / "snap.db")
    ro = connect(tmp_path / "snap.db", read_only=True)
    with pytest.raises(Exception):
        ro.execute("DELETE FROM notices")
