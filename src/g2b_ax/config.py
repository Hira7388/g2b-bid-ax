"""설정: .env와 환경 변수. 모델 이름·온도는 여기 한 곳에서만 읽는다."""
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASE_URL = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"
SERVC_OPERATION = "getBidPblancListInfoServc02"


def load_env(path: Path = ROOT / ".env") -> None:
    """KEY=VALUE 줄을 환경 변수로 읽는다(이미 있는 값은 덮어쓰지 않는다)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    g2b_key: str
    base_url: str
    data_dir: Path
    gemini_model: str
    temperature: float
    slack_webhook: str  # 비밀: .env에만 둔다

    @classmethod
    def load(cls) -> "Settings":
        load_env()
        return cls(
            g2b_key=os.environ.get("G2B_SERVICE_KEY", "").strip(),
            base_url=os.environ.get("G2B_BASE_URL", DEFAULT_BASE_URL),
            data_dir=Path(os.environ.get("G2B_DATA_DIR", str(ROOT / "data"))),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            temperature=float(os.environ.get("LLM_TEMPERATURE", "0")),
            slack_webhook=os.environ.get("SLACK_WEBHOOK_URL", "").strip(),
        )
