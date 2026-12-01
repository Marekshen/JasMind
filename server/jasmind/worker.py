import queue
import sqlite3
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import config, db, engines, pipeline


class Worker:
    def __init__(self, db_file: Path, engine_factory=engines.build):
        self.db_file = db_file
        self.engine_factory = engine_factory
        self.queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        conn = db.connect(self.db_file)
        with conn:
            conn.execute(
                "UPDATE runs SET status = 'failed', error = '伺服器重新啟動', finished_at = ? WHERE status IN ('queued', 'running')",
                (db.now(),),
            )
        conn.close()
        self.thread = threading.Thread(target=self.loop, name="jasmind-worker", daemon=True)
        self.thread.start()

    def submit(self, conn: sqlite3.Connection, user_id: str, kind: str = "manual") -> dict:
        with self.lock:
            row = conn.execute(
                "SELECT * FROM runs WHERE user_id = ? AND status IN ('queued', 'running') ORDER BY started_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row:
                return dict(row)
            run_id = db.new_id()
            with conn:
                conn.execute(
                    "INSERT INTO runs(id, user_id, kind, status, started_at) VALUES(?, ?, ?, 'queued', ?)",
                    (run_id, user_id, kind, db.now()),
                )
            self.queue.put((run_id, user_id))
            return dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())

    def loop(self) -> None:
        while True:
            run_id, user_id = self.queue.get()
            self.process(run_id, user_id)

    def process(self, run_id: str, user_id: str) -> None:
        conn = db.connect(self.db_file)
        try:
            with conn:
                conn.execute("UPDATE runs SET status = 'running', started_at = ? WHERE id = ?", (db.now(), run_id))
            settings = db.get_settings(conn)
            result = pipeline.run(conn, user_id, self.engine_factory(settings), settings, run_id)
            status = "deferred" if result.deferred else "done"
            with conn:
                conn.execute(
                    "UPDATE runs SET status = ?, step = NULL, finished_at = ?, notes_processed = ?, themes_changed = ? WHERE id = ?",
                    (status, db.now(), result.notes_processed, result.themes_changed, run_id),
                )
        except Exception as e:
            with conn:
                conn.execute(
                    "UPDATE runs SET status = 'failed', finished_at = ?, error = ? WHERE id = ?",
                    (db.now(), f"{e}\n{traceback.format_exc()[-1500:]}", run_id),
                )
        finally:
            conn.close()


def backup(db_file: Path, backup_dir: Path = config.BACKUP_DIR, keep: int = 30) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"jasmind-{datetime.now():%Y%m%d-%H%M%S}.db"
    src = db.connect(db_file)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    old = sorted(backup_dir.glob("jasmind-*.db"))
    for path in old[:-keep]:
        path.unlink(missing_ok=True)
    return target


class Scheduler:
    def __init__(self, db_file: Path, worker: Worker):
        self.db_file = db_file
        self.worker = worker
        self.done: dict[str, str] = {}

    def start(self) -> None:
        threading.Thread(target=self.loop, name="jasmind-scheduler", daemon=True).start()

    def loop(self) -> None:
        while True:
            try:
                self.tick(datetime.now())
            except Exception:
                traceback.print_exc()
            time.sleep(30)

    def tick(self, now: datetime) -> None:
        conn = db.connect(self.db_file)
        try:
            settings = db.get_settings(conn)
            today = now.strftime("%Y-%m-%d")
            hhmm = now.strftime("%H:%M")
            if hhmm >= settings["nightly_organize"] and self.done.get("organize") != today:
                self.done["organize"] = today
                if hhmm < "06:00":
                    for row in conn.execute("SELECT id FROM users").fetchall():
                        self.worker.submit(conn, row["id"], "nightly")
            if hhmm >= settings["nightly_backup"] and self.done.get("backup") != today:
                self.done["backup"] = today
                if hhmm < "06:00":
                    backup(self.db_file, keep=int(settings["backup_keep"]))
        finally:
            conn.close()
