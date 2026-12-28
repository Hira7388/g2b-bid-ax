"""운영 로그와 ops.db 백업."""
import sqlite3
from datetime import datetime, timedelta

from g2b_ax import ops_log
from g2b_ax.backup import backup_db

NOW = datetime(2026, 12, 25, 8, 30)


def make_db(path, value):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
    c.execute("DELETE FROM t")
    c.execute("INSERT INTO t VALUES (?)", (value,))
    c.commit()
    c.close()


def read(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT v FROM t").fetchone()[0]
    finally:
        c.close()


def test_second_run_of_a_day_keeps_the_first_copy(tmp_path):
    db = tmp_path / "ops.db"
    make_db(db, "a")
    first = backup_db(db, tmp_path / "backups", NOW)
    make_db(db, "b")
    second = backup_db(db, tmp_path / "backups", NOW + timedelta(hours=1))
    assert first == tmp_path / "backups" / "ops-20261225-083000.db"
    assert read(first) == "a" and read(second) == "b"


def test_backup_keeps_only_newest(tmp_path):
    db = tmp_path / "ops.db"
    make_db(db, "a")
    for d in range(5):
        backup_db(db, tmp_path / "backups", NOW + timedelta(days=d), keep=3)
    assert sorted(p.name for p in (tmp_path / "backups").iterdir()) == [
        "ops-20261227-083000.db", "ops-20261228-083000.db", "ops-20261229-083000.db"]


def test_backup_without_db_does_nothing(tmp_path):
    assert backup_db(tmp_path / "ops.db", tmp_path / "backups", NOW) is None
    assert not (tmp_path / "backups").exists()


def test_failed_backup_keeps_earlier_copy(tmp_path):
    db = tmp_path / "ops.db"
    make_db(db, "good")
    done = backup_db(db, tmp_path / "backups", NOW)
    db.write_bytes(b"not a database" * 100)
    try:
        backup_db(db, tmp_path / "backups", NOW)
    except sqlite3.DatabaseError:
        pass
    else:
        raise AssertionError("깨진 DB 백업은 실패해야 한다")
    assert read(done) == "good"
    assert [p.name for p in (tmp_path / "backups").iterdir()] == ["ops-20261225-083000.db"]


def test_log_writes_file_and_hides_secrets(tmp_path):
    log = ops_log.setup(tmp_path, secrets=["SECRETKEY", ""])
    ops_log.setup(tmp_path, secrets=["SECRETKEY"])  # 두 번 불러도 줄이 겹치지 않는다
    try:
        raise RuntimeError("url?serviceKey=SECRETKEY")
    except RuntimeError:
        log.exception("실패 SECRETKEY")
    text = (tmp_path / "logs" / "g2b_ax.log").read_text(encoding="utf-8")
    assert "SECRETKEY" not in text and "RuntimeError" in text
    assert text.count("실패 ***") == 1


def test_log_hides_short_and_url_encoded_secrets(tmp_path):
    log = ops_log.setup(tmp_path, secrets=["ab+c/d=", "q7z"])
    log.info("url?serviceKey=ab%2Bc%2Fd%3D token=q7z")
    text = (tmp_path / "logs" / "g2b_ax.log").read_text(encoding="utf-8")
    assert "ab%2B" not in text and "q7z" not in text
