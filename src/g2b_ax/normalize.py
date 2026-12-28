"""원본 응답 dict -> Notice. 필드 대응은 docs/design/api-fields.md."""
from datetime import datetime

from .models import Notice


def _s(v) -> str | None:
    v = (v or "").strip() if isinstance(v, str) else v
    return v or None


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError, OverflowError):
        return None


def _dt(v) -> datetime | None:
    try:
        return datetime.strptime(v, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def normalize(raw: dict, source: str = "ops") -> Notice:
    urls = [raw.get(f"ntceSpecDocUrl{i}") for i in range(1, 11)] + [raw.get("stdNtceDocUrl")]
    return Notice(
        notice_id=f"{raw['bidNtceNo']}-{raw.get('bidNtceOrd') or '000'}",
        detail_url=_s(raw.get("bidNtceDtlUrl")),
        title=(raw.get("bidNtceNm") or "").strip(),
        agency=_s(raw.get("ntceInsttNm")),
        estimated_price=_int(raw.get("presmptPrce")),
        deadline=_dt(raw.get("bidClseDt")),
        published_at=_dt(raw.get("bidNtceDt")),
        region_limit=_s(raw.get("rgnLmtBidLocplcJdgmBssNm")),
        service_div=_s(raw.get("srvceDivNm")),
        notice_kind=_s(raw.get("ntceKindNm")),
        class_name=_s(raw.get("pubPrcrmntLrgClsfcNm")),
        contract_method=_s(raw.get("cntrctCnclsMthdNm")),
        award_method=_s(raw.get("sucsfbidMthdNm")),
        attachment_urls=[u for u in urls if isinstance(u, str) and u.startswith("http")],
        raw=raw,
        source=source,
    )
