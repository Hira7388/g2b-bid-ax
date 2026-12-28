"""ops.db 백업. 사람의 결정(human_log)은 여기에만 있어 하루 실행 전에 복사해 둔다."""
import os
import sqlite3
from datetime import datetime
from pathlib import Path


def backup_db(db: Path, dest_dir: Path, now: datetime, *, keep: int = 14) -> Path | None:
    """SQLite backup API로 dest_dir/ops-YYYYMMDD-HHMMSS.db에 복사하고 최근 keep개만 남긴다. DB가 없으면 None.

    임시 파일에 다 쓴 뒤 바꿔치기한다: 실패해도 앞선 백업은 그대로다.
    """
    db, dest_dir = Path(db), Path(dest_dir)
    if not db.exists():
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"ops-{now:%Y%m%d-%H%M%S}.db"
    tmp = dest.with_suffix(".tmp")
    src = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        out = sqlite3.connect(tmp)
        try:
            src.backup(out)
        finally:
            out.close()
        os.replace(tmp, dest)
    finally:
        src.close()
        tmp.unlink(missing_ok=True)
    for old in sorted(dest_dir.glob("ops-????????-??????.db"))[:-keep]:
        old.unlink()
    return dest
