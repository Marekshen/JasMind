import json
import sqlite3

from . import db
from .pipeline import load_prompt


def snapshot(conn: sqlite3.Connection, user_id: str) -> dict:
    themes = []
    for t in conn.execute(
        """SELECT id, title, summary, model, updated_at, title_locked FROM themes
           WHERE user_id = ? AND status = 'active' AND written_hash != '' ORDER BY updated_at DESC""",
        (user_id,),
    ):
        note_ids = [
            r["note_id"] for r in conn.execute(
                """SELECT m.note_id FROM theme_members m JOIN notes n ON n.id = m.note_id
                   WHERE m.theme_id = ? AND m.assigned_by IN ('ai', 'user') AND n.deleted_at IS NULL
                   ORDER BY n.created_at DESC""",
                (t["id"],),
            )
        ]
        themes.append({
            "id": t["id"], "title": t["title"], "summary": t["summary"], "model": t["model"] or "",
            "updatedAt": t["updated_at"], "titleLocked": bool(t["title_locked"]), "noteIds": note_ids,
        })
    theme_ids = {t["id"] for t in themes}

    links = [
        {"from": r["from_theme"], "to": r["to_theme"], "relation": r["relation"], "noteIds": json.loads(r["note_ids"])}
        for r in conn.execute("SELECT * FROM theme_links WHERE user_id = ?", (user_id,))
        if r["from_theme"] in theme_ids and r["to_theme"] in theme_ids
    ]
    insights = [
        {"id": r["id"], "themeId": r["theme_id"] if r["theme_id"] in theme_ids else None, "kind": r["kind"],
         "text": r["text"], "noteIds": json.loads(r["note_ids"]), "model": r["model"], "createdAt": r["created_at"]}
        for r in conn.execute(
            "SELECT * FROM insights WHERE user_id = ? AND dismissed_at IS NULL ORDER BY created_at DESC", (user_id,)
        )
    ]
    version, _ = load_prompt("extract")
    analyses = []
    for r in conn.execute(
        """SELECT a.note_id, a.kind, a.gist, a.mood, a.model FROM note_analysis a JOIN notes n ON n.id = a.note_id
           WHERE n.user_id = ? AND n.deleted_at IS NULL AND a.prompt_version = ? AND a.content_hash = n.content_hash""",
        (user_id, version),
    ):
        analyses.append({
            "noteId": r["note_id"], "kind": r["kind"], "gist": r["gist"],
            "mood": json.loads(r["mood"]) if r["mood"] else None, "model": r["model"],
        })
    related: dict[str, list[str]] = {}
    for r in conn.execute(
        """SELECT nr.note_id, nr.related_id FROM note_related nr JOIN notes n ON n.id = nr.note_id
           JOIN notes m ON m.id = nr.related_id
           WHERE n.user_id = ? AND n.deleted_at IS NULL AND m.deleted_at IS NULL ORDER BY nr.score DESC""",
        (user_id,),
    ):
        related.setdefault(r["note_id"], []).append(r["related_id"])
    last = conn.execute(
        "SELECT id, status, finished_at FROM runs WHERE user_id = ? ORDER BY started_at DESC LIMIT 1", (user_id,)
    ).fetchone()
    return {
        "generatedAt": db.now(),
        "themes": themes,
        "links": links,
        "insights": insights,
        "analyses": analyses,
        "related": [{"noteId": k, "relatedIds": v} for k, v in related.items()],
        "lastRun": {"id": last["id"], "status": last["status"], "finishedAt": last["finished_at"]} if last else None,
    }


def remove_note(conn: sqlite3.Connection, user_id: str, theme_id: str, note_id: str) -> bool:
    if not owns_theme(conn, user_id, theme_id):
        return False
    with conn:
        conn.execute(
            """INSERT INTO theme_members(theme_id, note_id, score, assigned_by) VALUES(?, ?, 0, 'removed')
               ON CONFLICT(theme_id, note_id) DO UPDATE SET assigned_by = 'removed', score = 0""",
            (theme_id, note_id),
        )
    return True


def rename(conn: sqlite3.Connection, user_id: str, theme_id: str, title: str) -> bool:
    if not owns_theme(conn, user_id, theme_id):
        return False
    with conn:
        conn.execute(
            "UPDATE themes SET title = ?, title_locked = 1, updated_at = ? WHERE id = ?", (title, db.now(), theme_id)
        )
    return True


def dismiss_insight(conn: sqlite3.Connection, user_id: str, insight_id: str) -> bool:
    with conn:
        cur = conn.execute(
            "UPDATE insights SET dismissed_at = ? WHERE id = ? AND user_id = ?", (db.now(), insight_id, user_id)
        )
    return cur.rowcount > 0


def owns_theme(conn: sqlite3.Connection, user_id: str, theme_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM themes WHERE id = ? AND user_id = ?", (theme_id, user_id)
    ).fetchone() is not None
