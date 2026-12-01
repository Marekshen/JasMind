from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import config, db, engines, knowledge, sync
from .worker import Scheduler, Worker


class NoteIn(BaseModel):
    id: str = Field(min_length=36, max_length=36)
    text: str = Field(max_length=20000)
    createdAt: float
    updatedAt: float
    deletedAt: float | None = None
    source: str = Field(default="app", max_length=20)

    @field_validator("id")
    @classmethod
    def valid_uuid(cls, v: str) -> str:
        import uuid

        return str(uuid.UUID(v))


class SyncIn(BaseModel):
    since: int = Field(ge=0)
    changes: list[NoteIn] = Field(default_factory=list, max_length=1000)


class FeedbackIn(BaseModel):
    action: Literal["remove_note", "rename"]
    noteId: str | None = None
    title: str | None = Field(default=None, max_length=30)


class Device(BaseModel):
    device_id: str
    user_id: str
    user_name: str


def create_app(db_file: Path | None = None, engine_factory=engines.build, background: bool = True) -> FastAPI:
    db_file = Path(db_file or config.db_path())
    init_conn = db.connect(db_file)
    db.init(init_conn)
    init_conn.close()

    worker = Worker(db_file, engine_factory)
    app = FastAPI(title="JasMind", version=config.VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.worker = worker
    if background:
        worker.start()
        Scheduler(db_file, worker).start()

    def get_conn():
        conn = db.connect(db_file)
        try:
            yield conn
        finally:
            conn.close()

    def get_device(authorization: str | None = Header(default=None), conn=Depends(get_conn)) -> Device:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "missing token")
        token_hash = db.sha256(authorization[7:].strip())
        row = conn.execute(
            """SELECT d.id, d.user_id, d.last_seen_at, u.name FROM devices d JOIN users u ON u.id = d.user_id
               WHERE d.token_hash = ? AND d.revoked_at IS NULL""",
            (token_hash,),
        ).fetchone()
        if not row:
            raise HTTPException(401, "invalid token")
        now = db.now()
        if not row["last_seen_at"] or now - row["last_seen_at"] > 60:
            with conn:
                conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (now, row["id"]))
        return Device(device_id=row["id"], user_id=row["user_id"], user_name=row["name"])

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/v1/me")
    def me(device: Device = Depends(get_device), conn=Depends(get_conn)):
        settings = db.get_settings(conn)
        ollama_ok = engines.Ollama().available()
        return {
            "user": device.user_name,
            "serverVersion": config.VERSION,
            "engines": settings["engines"],
            "ollama": ollama_ok,
            "noteCount": conn.execute(
                "SELECT COUNT(*) FROM notes WHERE user_id = ? AND deleted_at IS NULL", (device.user_id,)
            ).fetchone()[0],
        }

    @app.post("/v1/sync")
    def do_sync(body: SyncIn, device: Device = Depends(get_device), conn=Depends(get_conn)):
        return sync.apply_sync(conn, device.user_id, body.since, [c.model_dump() for c in body.changes])

    def run_out(row) -> dict:
        return {
            "id": row["id"], "kind": row["kind"], "status": row["status"], "step": row["step"],
            "startedAt": row["started_at"], "finishedAt": row["finished_at"],
            "notesProcessed": row["notes_processed"], "themesChanged": row["themes_changed"],
            "error": (row["error"] or "").split("\n")[0] or None, "log": row["log"],
        }

    @app.post("/v1/organize")
    def organize(device: Device = Depends(get_device), conn=Depends(get_conn)):
        return run_out(worker.submit(conn, device.user_id))

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: str, device: Device = Depends(get_device), conn=Depends(get_conn)):
        row = conn.execute("SELECT * FROM runs WHERE id = ? AND user_id = ?", (run_id, device.user_id)).fetchone()
        if not row:
            raise HTTPException(404, "not found")
        return run_out(row)

    @app.get("/v1/knowledge")
    def get_knowledge(device: Device = Depends(get_device), conn=Depends(get_conn)):
        return knowledge.snapshot(conn, device.user_id)

    @app.post("/v1/themes/{theme_id}/feedback")
    def feedback(theme_id: str, body: FeedbackIn, device: Device = Depends(get_device), conn=Depends(get_conn)):
        if body.action == "remove_note" and body.noteId:
            ok = knowledge.remove_note(conn, device.user_id, theme_id, body.noteId.lower())
        elif body.action == "rename" and body.title and body.title.strip():
            ok = knowledge.rename(conn, device.user_id, theme_id, body.title.strip())
        else:
            raise HTTPException(422, "invalid feedback")
        if not ok:
            raise HTTPException(404, "not found")
        return {"ok": True}

    @app.post("/v1/insights/{insight_id}/dismiss")
    def dismiss(insight_id: str, device: Device = Depends(get_device), conn=Depends(get_conn)):
        if not knowledge.dismiss_insight(conn, device.user_id, insight_id):
            raise HTTPException(404, "not found")
        return {"ok": True}

    return app
