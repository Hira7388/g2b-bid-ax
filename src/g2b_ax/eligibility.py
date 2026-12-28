"""참가 제한: 참가가능지역과 면허(업종) 제한을 별도 조회로 받아 공고에 붙인다.

지역은 참가 자격이라 판정에 쓰고(rules), 면허는 보여 주기만 한다(묶음 조건이 복잡해 잘못 뺄 수 있다).
"""
from collections.abc import Callable
from datetime import datetime, timedelta

from .models import Notice

REGION_OP = "getBidPblancListInfoPrtcptPsblRgn02"
LICENSE_OP = "getBidPblancListInfoLicenseLimit02"
# 회사 소재지로 고를 수 있는 값. 참가가능지역 응답에 실제로 나온 이름이다(2026-12 확인)
REGIONS = ["서울특별시", "부산광역시", "대구광역시", "인천광역시", "대전광역시", "울산광역시", "세종특별자치시",
           "경기도", "강원특별자치도", "충청북도", "충청남도", "전북특별자치도", "전남광주통합특별시",
           "경상북도", "경상남도", "제주특별자치도"]

Limits = Callable[[datetime, datetime], tuple[list[dict], list[dict]]]  # (시작, 끝) -> (지역 행, 면허 행)


def _notice_id(row: dict) -> str:
    return f"{row.get('bidNtceNo')}-{row.get('bidNtceOrd') or '000'}"


def _grouped(rows: list[dict], field: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for r in rows:
        value = (r.get(field) or "").strip()
        values = out.setdefault(_notice_id(r), [])
        if value and value not in values:
            values.append(value)
    return out


def attach(notices: list[Notice], regions: list[dict], licenses: list[dict]) -> list[Notice]:
    """공고에 지역·면허를 붙인 새 목록. 지역 기준이 적혔는데 지역 행이 없으면 '확인 필요'로 둔다."""
    by_region, by_license = _grouped(regions, "prtcptPsblRgnNm"), _grouped(licenses, "lcnsLmtNm")
    return [n.model_copy(update={
        "allowed_regions": by_region.get(n.notice_id, []),
        "license_names": by_license.get(n.notice_id, []),
        "region_unknown": bool(n.raw.get("rgnLmtBidLocplcJdgmBssNm")) and not by_region.get(n.notice_id),
    }) for n in notices]


def fetch_window(begin: datetime, end: datetime, max_range: timedelta) -> tuple[datetime, datetime]:
    """제한 행의 등록 시각이 공고보다 조금 어긋나도 잡히게 앞을 넓힌다(조회 범위 상한 안에서)."""
    return max(begin - timedelta(hours=1), end - max_range), end


def short_list(values: list[str], limit: int = 3) -> str:
    """지역이 시·군·구마다 수십 줄로 오기도 한다."""
    return ", ".join(values[:limit]) + (f" 외 {len(values) - limit}곳" if len(values) > limit else "")


def region_status(notice: Notice, company_regions: list[str]) -> str:
    """"ok"(참가 가능) / "excluded"(불가) / "check"(사람이 확인). 구 단위 제한인데 회사는 시·도만 적었으면 check."""
    if not company_regions:
        return "ok"
    if notice.region_unknown:
        return "check"
    allowed = notice.allowed_regions
    if not allowed:
        return "ok"
    if any(a == "전국" or c == a or c.startswith(a + " ") for a in allowed for c in company_regions):
        return "ok"
    if any(a.startswith(c + " ") for a in allowed for c in company_regions):
        return "check"
    if any(not any(a == r or a.startswith(r + " ") for r in REGIONS) for a in allowed):
        return "check"  # 처음 보는 지역 표기: 잘못 빼지 않고 사람에게 넘긴다
    return "excluded"
