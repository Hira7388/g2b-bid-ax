"""운영 로그: <데이터>/logs/g2b_ax.log(1MB씩 5개 보관). 키·웹훅 같은 비밀은 파일에 쓰기 전에 ***로 가린다."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import quote, quote_plus, unquote

NAME = "g2b_ax"


class _Redact(logging.Formatter):
    def __init__(self, secrets: list[str]):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        forms = {f(x) for x in secrets if x for f in (str, unquote, quote_plus, lambda v: quote(v, safe=""))}
        self.secrets = sorted(forms, key=len, reverse=True)  # URL에 실린 인코딩 형태까지 가린다

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)  # 예외 메시지와 traceback까지 포함한 전체를 가린다
        for x in self.secrets:
            text = text.replace(x, "***")
        return text


def setup(data_dir: Path, secrets: list[str]) -> logging.Logger:
    """로거를 data_dir에 연결한다. 여러 번 불러도 파일 핸들러는 하나다."""
    log = logging.getLogger(NAME)
    path = Path(data_dir) / "logs" / "g2b_ax.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    for h in list(log.handlers):
        if Path(h.baseFilename) == path.resolve():  # 실행 중인 스레드가 쓰는 핸들러는 닫지 않는다
            h.setFormatter(_Redact(secrets))
            return log
        log.removeHandler(h)
        h.close()
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(_Redact(secrets))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return log
