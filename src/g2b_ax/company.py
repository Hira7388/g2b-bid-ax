"""화면에서 적은 회사 소개를 저장하고, 하루 실행이 쓸 프로필과 규칙으로 바꾼다.

저장 위치는 `<G2B_DATA_DIR>/company.yaml`(저장소 밖). 파일이 없으면 `config/`의 P1 값을 그대로 쓴다.
평가(`run_eval.py`)는 이 파일을 읽지 않고 `config/`만 쓴다.
"""
import json
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

from .eligibility import REGIONS
from .models import Profile
from .rules import Rules, load_profile, load_rules

FILE = "company.yaml"
HISTORY = "company_history.jsonl"  # 판정 기준이 언제 누구 때문에 바뀌었는지. 추가만 한다
FIELD_NAMES = {"name": "회사 이름", "makes": "주로 만드는 것", "good_at": "잘하는 것", "not_doing": "하지 않는 일",
               "price_min": "최소 금액", "price_max": "최대 금액", "keywords": "관심 키워드", "region": "소재지"}
_saving = threading.Lock()  # 화면 접속은 한 프로세스의 스레드다: 비교와 저장 사이에 끼어들지 못하게
ANY: Any = object()  # seen을 주지 않음: 비교하지 않고 저장한다
MAKES = ["홈페이지·웹", "모바일 앱", "업무 시스템", "데이터", "AI", "유지보수"]


class CompanyError(Exception):
    """company.yaml을 읽을 수 없다. 기본값으로 대체하지 않고 알린다."""


class CompanyChanged(Exception):
    """화면을 연 뒤 다른 사람이 먼저 저장했다."""

    def __init__(self, user: str | None):
        super().__init__("회사 소개가 그 사이 바뀌었습니다")
        self.user = user


@dataclass
class Change:
    at: datetime
    user: str | None
    fields: list[str]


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


def changes(data_dir: Path) -> list[Change]:
    """회사 소개를 바꾼 기록을 오래된 순으로. 깨진 줄은 건너뛴다: 기록 때문에 화면이 멈추면 안 된다."""
    path = Path(data_dir) / HISTORY
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
            out.append(Change(datetime.fromisoformat(r["at"]), r["user"], r["fields"]))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def save_team(data_dir: Path, team: Team, user: str | None = None, seen: Team | None = ANY) -> None:
    """seen은 화면을 열 때의 값이다. 지금 저장된 값과 다르면 덮어쓰지 않고 CompanyChanged."""
    with _saving:
        _save(data_dir, team, user, seen)


def _save(data_dir: Path, team: Team, user: str | None, seen: Team | None) -> None:
    path = Path(data_dir) / FILE
    if seen is not ANY or path.exists():
        old = load_team(data_dir)
        if seen is not ANY and old != seen:
            past = changes(data_dir)
            raise CompanyChanged(past[-1].user if past else None)
    else:
        old = None
    fields = ["처음 저장"] if old is None else [n for k, n in FIELD_NAMES.items() if getattr(old, k) != getattr(team, k)]
    if not fields:
        return
    teams = yaml.safe_load(path.read_text(encoding="utf-8"))["teams"] if path.exists() else []
    teams[:1] = [team.model_dump()]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump({"teams": teams}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    # 기록을 먼저 남긴다: 기록에 실패하면 판정 기준도 바꾸지 않는다
    row = {"at": datetime.now().replace(microsecond=0).isoformat(), "user": user, "fields": fields, "team": team.model_dump()}
    with (path.parent / HISTORY).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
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
