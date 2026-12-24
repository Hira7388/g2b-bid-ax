"""규칙 필터: 명백한 제외만 걸러낸다. 설정은 config/rules.v1.yaml.

필드가 비어 있으면 통과시키지 않고 이유(missing:<field>)를 남겨 LLM으로 넘긴다.
규칙이 exclude한 공고는 LLM을 호출하지 않는다(review_queue 라우팅).
"""
import re
from pathlib import Path

import yaml
from pydantic import BaseModel

from .config import ROOT
from .eligibility import region_status
from .models import Notice, Profile, RuleResult


class Rules(BaseModel):
    version: str
    exclude_notice_kinds: list[str] = []
    require_class_name: str | None = None
    class_override_pattern: str | None = None  # 분류가 달라도 제목이 이 정규식에 맞으면 LLM에 넘긴다
    price_min: int | None = None
    price_max: int | None = None
    regions: list[str] = []  # 회사 소재지. 비면 지역으로 거르지 않는다
    near_miss_ratio: float = 0.10


def load_rules(path: Path = ROOT / "config" / "rules.v1.yaml") -> Rules:
    return Rules.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def load_profile(path: Path = ROOT / "config" / "profile.p1.yaml") -> Profile:
    return Profile.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def apply_rules(notice: Notice, rules: Rules) -> RuleResult:
    exclude: list[str] = []
    missing: list[str] = []
    near_miss: dict | None = None

    if notice.notice_kind in rules.exclude_notice_kinds:
        exclude.append(f"notice_kind:{notice.notice_kind}")

    if rules.require_class_name:
        if notice.class_name is None:
            missing.append("missing:class_name")
        elif notice.class_name != rules.require_class_name and not (
                rules.class_override_pattern and re.search(rules.class_override_pattern, notice.title)):
            exclude.append(f"class_name:{notice.class_name}")

    price = notice.estimated_price
    if price is None:
        if rules.price_min is not None or rules.price_max is not None:
            missing.append("missing:estimated_price")
    else:
        if rules.price_min is not None and price < rules.price_min:
            exclude.append("price_below_min")
            near_miss = {"field": "estimated_price", "side": "below",
                         "ratio": round((rules.price_min - price) / rules.price_min, 4), "limit": rules.price_min}
        elif rules.price_max is not None and price > rules.price_max:
            exclude.append("price_above_max")
            near_miss = {"field": "estimated_price", "side": "above",
                         "ratio": round((price - rules.price_max) / rules.price_max, 4), "limit": rules.price_max}

    region = region_status(notice, rules.regions)
    if region == "excluded":
        exclude.append("region")
    elif region == "check":
        missing.append("check:region")

    # 간발 제외는 금액이 유일한 제외 사유이고 벗어난 폭이 near_miss_ratio 이내일 때만 표시한다
    if near_miss is not None and (len(exclude) != 1 or near_miss["ratio"] > rules.near_miss_ratio):
        near_miss = None

    if exclude:
        return RuleResult(decision="exclude", reasons=exclude + missing, near_miss=near_miss)
    return RuleResult(decision="pass", reasons=missing)
