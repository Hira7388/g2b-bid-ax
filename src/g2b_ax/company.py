"""화면에서 적은 회사 소개를 저장하고, 하루 실행이 쓸 프로필과 규칙으로 바꾼다.

저장 위치는 `<G2B_DATA_DIR>/company.yaml`(저장소 밖). 파일이 없으면 `config/`의 P1 값을 그대로 쓴다.
평가(`run_eval.py`)는 이 파일을 읽지 않고 `config/`만 쓴다.
"""
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from .eligibility import REGIONS
from .models import Profile
from .rules import Rules, load_profile, load_rules

FILE = "company.yaml"
MAKES = ["홈페이지·웹", "모바일 앱", "업무 시스템", "데이터", "AI", "유지보수"]


class CompanyError(Exception):
    """company.yaml을 읽을 수 없다. 기본값으로 대체하지 않고 알린다."""


class Team(BaseModel):
    name: str = Field(min_length=1)
    makes: list[str] = Field(default_factory=list)
    good_at: str = ""
    not_doing: str = ""
    price_min: int = Field(ge=0, le=10**13)
    price_max: int = Field(ge=10_000, le=10**13)  # 화면은 만 원 단위라 1만 원 이상
    keywords: list[str] = Field(default_factory=list)
    region: str = "서울특별시"

    @model_validator(mode="after")
    def check(self):
        if unknown := [m for m in self.makes if m not in MAKES]:
            raise ValueError(f"고를 수 없는 항목입니다: {', '.join(unknown)}")
        if self.region not in REGIONS:
            raise ValueError(f"고를 수 없는 소재지입니다: {self.region}")
        if self.price_min > self.price_max:
            raise ValueError("최소 금액이 최대 금액보다 큽니다")
        if not self.makes and not self.good_at.strip():
            raise ValueError("'주로 만드는 것'이나 '잘하는 것' 중 하나는 적어야 합니다")
        return self


def compose(makes: list[str], good_at: str, not_doing: str) -> str:
    """판정에 넘길 소개 문단. 담당자가 적은 내용만 이어 붙인다."""
    parts = [("주로 만드는 것", ", ".join(makes)), ("잘하는 것", good_at), ("하지 않는 일", not_doing)]
    return " / ".join(f"{k}: {' '.join(v.split())}" for k, v in parts if v.strip())


def load_team(data_dir: Path) -> Team | None:
    """지금은 첫 팀만 쓴다."""
    path = Path(data_dir) / FILE
    if not path.exists():
        return None
    try:
        return Team.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))["teams"][0])
    except (OSError, ValueError, yaml.YAMLError, KeyError, IndexError, TypeError) as e:
        raise CompanyError(f"회사 소개 파일을 읽을 수 없습니다: {path} ({type(e).__name__})") from e


def save_team(data_dir: Path, team: Team) -> None:
    path = Path(data_dir) / FILE
    teams = yaml.safe_load(path.read_text(encoding="utf-8"))["teams"] if path.exists() else []
    teams[:1] = [team.model_dump()]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump({"teams": teams}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tmp.replace(path)


def load_company(data_dir: Path) -> tuple[Profile, Rules]:
    profile, rules = load_profile(), load_rules()
    team = load_team(data_dir)
    if team is None:
        return profile, rules
    price = {"price_min": team.price_min, "price_max": team.price_max}  # 규칙 필터에도 같은 금액을 써야 반영된다
    update = {"name": team.name, "strengths": compose(team.makes, team.good_at, team.not_doing), **price}
    update["regions"] = [team.region]
    if team.keywords:
        update["keywords_include"] = team.keywords
    return profile.model_copy(update=update), rules.model_copy(update={**price, "regions": [team.region]})
