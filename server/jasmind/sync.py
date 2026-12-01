import sqlite3

from . import db


def note_out(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "text": row["text"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "deletedAt": row["deleted_at"],
        "source": row["source"],
    }


def apply_sync(conn: sqlite3.Connection, user_id: str, since: int, changes: list[dict]) -> dict:
    accepted: list[str] = []
    echo: set[str] = set()
    written: set[str] = set()
    with conn:
        for change in changes:
            note_id = change["id"].lower()
            existing = conn.execute(
                "SELECT user_id, updated_at, text, deleted_at FROM notes WHERE id = ?", (note_id,)
            ).fetchone()
            if existing and existing["user_id"] != user_id:
                continue
            accepted.append(note_id)
            if existing and existing["updated_at"] > change["updatedAt"]:
                echo.add(note_id)
                continue
            if (
                existing
                and existing["updated_at"] == change["updatedAt"]
                and existing["text"] == change["text"]
                and existing["deleted_at"] == change["deletedAt"]
            ):
                continue
            seq = db.next_seq(conn)
            conn.execute(
                """INSERT INTO notes(id, user_id, text, created_at, updated_at, deleted_at, source, content_hash, server_seq)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at,
                     deleted_at = excluded.deleted_at, content_hash = excluded.content_hash,
                     server_seq = excluded.server_seq""",
                (
                    note_id, user_id, change["text"], change["createdAt"], change["updatedAt"],
                    change["deletedAt"], change["source"], db.sha256(change["text"]), seq,
                ),
            )
            written.add(note_id)
            if change["deletedAt"] is not None:
                conn.execute("DELETE FROM theme_members WHERE note_id = ? AND assigned_by != 'removed'", (note_id,))

    rows = conn.execute(
        "SELECT * FROM notes WHERE user_id = ? AND server_seq > ? ORDER BY server_seq", (user_id, since)
    ).fetchall()
    out = [note_out(r) for r in rows if r["id"] not in written]
    out_ids = {n["id"] for n in out}
    for note_id in echo - out_ids:
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        out.append(note_out(row))
    cursor = conn.execute(
        "SELECT COALESCE(MAX(server_seq), 0) FROM notes WHERE user_id = ?", (user_id,)
    ).fetchone()[0]
    return {"cursor": max(cursor, since), "accepted": accepted, "changes": out}
