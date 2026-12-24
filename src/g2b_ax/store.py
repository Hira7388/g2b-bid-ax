"""SQLite 저장. 평가용 스냅샷(snapshot.db, 고정·읽기 전용)과 운영용(ops.db)은 파일이 다르다."""
import json
import sqlite3
from pathlib import Path

from .models import Notice

SCHEMA = """
CREATE TABLE IF NOT EXISTS notices (
  notice_id TEXT PRIMARY KEY, title TEXT, agency TEXT, estimated_price INTEGER,
  deadline TEXT, published_at TEXT, notice_kind TEXT, class_name TEXT,
  json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_items (
  run_id TEXT, notice_id TEXT, route TEXT, json TEXT NOT NULL, PRIMARY KEY (run_id, notice_id)
);
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, ran_at TEXT, range_begin TEXT, range_end TEXT, fetched INTEGER, new_count INTEGER, errors TEXT
);
CREATE TABLE IF NOT EXISTS human_log (  -- 동의/수정 기록. 추가만 한다(수정 내역을 남긴다)
  id INTEGER PRIMARY KEY AUTOINCREMENT, notice_id TEXT, action TEXT, label TEXT, previous_label TEXT, at TEXT
);
"""


def connect(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    if read_only:
        conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.executescript(SCHEMA)
    return conn


def upsert(conn: sqlite3.Connection, notices: list[Notice]) -> int:
    rows = [(n.notice_id, n.title, n.agency, n.estimated_price,
             n.deadline.isoformat() if n.deadline else None,
             n.published_at.isoformat() if n.published_at else None,
             n.notice_kind, n.class_name, n.model_dump_json()) for n in notices]
    conn.executemany("INSERT OR REPLACE INTO notices VALUES (?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    return len(rows)


def load_all(conn: sqlite3.Connection) -> list[Notice]:
    return [Notice.model_validate_json(r[0]) for r in conn.execute("SELECT json FROM notices ORDER BY notice_id")]


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM notices").fetchone()[0]


def build_snapshot(raw_jsonl: Path, snapshot_db: Path) -> int:
    """원본 JSON Lines로 스냅샷 DB를 만든다. 이미 있으면 거부한다(고정 후 덮어쓰기 금지)."""
    from .normalize import normalize
    if Path(snapshot_db).exists():
        raise FileExistsError(f"스냅샷이 이미 있습니다(고정됨): {snapshot_db}")
    notices = [normalize(json.loads(l), "snapshot") for l in Path(raw_jsonl).read_text(encoding="utf-8").splitlines() if l.strip()]
    conn = connect(snapshot_db)
    try:
        return upsert(conn, notices)
    finally:
        conn.close()


def save_review_items(conn: sqlite3.Connection, run_id: str, items: list) -> int:
    conn.executemany("INSERT OR REPLACE INTO review_items VALUES (?,?,?,?)",
                     [(run_id, i.notice_id, i.route, i.model_dump_json()) for i in items])
    conn.commit()
    return len(items)


def log_human_decision(conn: sqlite3.Connection, notice_id: str, action: str, label: str,
                       previous_label: str | None, at: str) -> None:
    conn.execute("INSERT INTO human_log (notice_id, action, label, previous_label, at) VALUES (?,?,?,?,?)",
                 (notice_id, action, label, previous_label, at))
    conn.commit()


def existing_ids(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT notice_id FROM notices")}


def last_run(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute("SELECT run_id, ran_at, range_end FROM runs ORDER BY ran_at DESC LIMIT 1").fetchone()
    return dict(zip(("run_id", "ran_at", "range_end"), row)) if row else None


def save_run(conn: sqlite3.Connection, run_id: str, ran_at: str, begin: str, end: str, fetched: int, new_count: int,
             errors: list[str]) -> None:
    conn.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?)",
                 (run_id, ran_at, begin, end, fetched, new_count, json.dumps(errors, ensure_ascii=False)))
    conn.commit()


def load_review_items(conn: sqlite3.Connection, run_id: str) -> list:
    from .models import ReviewItem
    return [ReviewItem.model_validate_json(r[0]) for r in
            conn.execute("SELECT json FROM review_items WHERE run_id=? ORDER BY notice_id", (run_id,))]


def get_notices(conn: sqlite3.Connection, ids: list[str]) -> dict[str, Notice]:
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT json FROM notices WHERE notice_id IN ({q})", chunk):
            n = Notice.model_validate_json(r[0])
            out[n.notice_id] = n
    return out
