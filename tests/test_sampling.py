from collections import Counter

import pytest

from g2b_ax.models import Notice
from g2b_ax.rules import Rules
from g2b_ax.sampling import draw, eval_ids_hash, stratum_of

RULES = Rules(version="t", exclude_notice_kinds=["취소공고"], require_class_name="ICT 서비스",
              price_min=30_000_000, price_max=500_000_000)


def make(i, title, cls="ICT 서비스", price=100_000_000, kind="등록공고"):
    return Notice(notice_id=f"N{i:04d}-000", title=title, class_name=cls, estimated_price=price, notice_kind=kind)


def population():
    ns, i = [], 0
    for title, cls, price, kind in [
        ("업무시스템 개발 용역", "ICT 서비스", 100_000_000, "등록공고"),      # pass_sw
        ("교환기 정기 점검", "ICT 서비스", 100_000_000, "등록공고"),          # pass_other
        ("모바일 앱 개발 용역", "기술용역", 100_000_000, "등록공고"),         # excl_sw (분류)
        ("청사 청소 용역", "시설물관리 및 청소서비스", 100_000_000, "등록공고"),  # excl_other
        ("플랫폼 개발 용역", "ICT 서비스", 100_000_000, "취소공고"),           # 취소공고는 excl_other
    ]:
        for _ in range(40):
            i += 1
            ns.append(make(i, title, cls, price, kind))
    return ns


def test_strata_assignment():
    ns = population()
    got = [stratum_of(ns[k * 40], RULES) for k in range(5)]
    assert got == ["pass_sw", "pass_other", "excl_sw", "excl_other", "excl_other"]


def test_draw_sizes_split_and_no_overlap():
    picked = draw(population(), RULES, seed=1)
    assert len(picked) == 60
    assert Counter(p["split"] for p in picked) == {"dev": 20, "eval": 40}
    ids = [p["notice"].notice_id for p in picked]
    assert len(set(ids)) == 60
    assert Counter((p["stratum"], p["split"]) for p in picked)[("pass_sw", "eval")] == 16


def test_draw_is_deterministic_per_seed():
    a = [p["notice"].notice_id for p in draw(population(), RULES, seed=7)]
    assert a == [p["notice"].notice_id for p in draw(population(), RULES, seed=7)]
    assert a != [p["notice"].notice_id for p in draw(population(), RULES, seed=8)]


def test_shortage_is_an_error():
    with pytest.raises(ValueError, match="excl_other"):
        draw(population()[:100], RULES, seed=1)


def test_eval_hash_ignores_order():
    assert eval_ids_hash(["b", "a"]) == eval_ids_hash(["a", "b"])
    assert eval_ids_hash(["a"]) != eval_ids_hash(["a", "b"])
