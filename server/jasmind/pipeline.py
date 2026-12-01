import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import numpy as np

from . import config, db
from .engines import EngineDeferred, EngineError

KINDS = ["idea", "mood", "todo", "question", "other"]
INSIGHT_KINDS = ["duplicate", "contradiction", "open_question", "extension", "merge_suggestion"]
PENDING_TITLE = "整理中"

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"},
                    "kind": {"type": "string", "enum": KINDS},
                    "gist": {"type": "string"},
                    "entities": {"type": "array", "items": {"type": "string"}},
                    "mood_label": {"type": "string"},
                    "valence": {"type": "integer", "minimum": -2, "maximum": 2},
                },
                "required": ["n", "kind", "gist", "entities", "mood_label", "valence"],
            },
        }
    },
    "required": ["items"],
}

THEME_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "key_notes": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["title", "summary", "key_notes"],
}

INSIGHT_SCHEMA = {
    "type": "object",
    "properties": {
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "from": {"type": "integer"},
                    "to": {"type": "integer"},
                    "relation": {"type": "string"},
                    "notes": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["from", "to", "relation", "notes"],
            },
        },
        "insights": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": INSIGHT_KINDS},
                    "theme": {"type": "integer"},
                    "text": {"type": "string"},
                    "notes": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["kind", "theme", "text", "notes"],
            },
        },
    },
    "required": ["links", "insights"],
}


def load_prompt(name: str, prompts_dir: Path = config.PROMPTS_DIR) -> tuple[str, str]:
    files = sorted(prompts_dir.glob(f"{name}_v*.md"), key=lambda p: int(p.stem.split("_v")[-1]))
    if not files:
        raise FileNotFoundError(name)
    return files[-1].stem, files[-1].read_text(encoding="utf-8")


def to_blob(vec) -> bytes:
    arr = np.asarray(vec, dtype=np.float32)
    norm = np.linalg.norm(arr)
    if norm > 0:
        arr = arr / norm
    return arr.tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def day(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


class Run:
    def __init__(self, conn: sqlite3.Connection, user_id: str, engines: dict, settings: dict, run_id: str | None = None):
        self.conn = conn
        self.user_id = user_id
        self.engines = engines
        self.settings = settings
        self.run_id = run_id
        self.lines: list[str] = []
        self.notes_processed = 0
        self.themes_changed = 0
        self.deferred = False

    def log(self, message: str) -> None:
        line = f"{datetime.now():%H:%M:%S} {message}"
        self.lines.append(line)
        if self.run_id:
            with self.conn:
                self.conn.execute(
                    "UPDATE runs SET log = ?, notes_processed = ?, themes_changed = ? WHERE id = ?",
                    ("\n".join(self.lines[-200:]), self.notes_processed, self.themes_changed, self.run_id),
                )

    def set_step(self, step: str) -> None:
        if self.run_id:
            with self.conn:
                self.conn.execute("UPDATE runs SET step = ? WHERE id = ?", (step, self.run_id))

    def execute(self) -> None:
        steps = [
            ("embed", self.step_embed),
            ("extract", self.step_extract),
            ("assign", self.step_assign),
            ("theme", self.step_theme),
            ("insight", self.step_insight),
        ]
        for name, fn in steps:
            self.set_step(name)
            try:
                fn()
            except EngineDeferred as e:
                self.deferred = True
                self.log(f"{name}：延後（{e}）")
            except Exception as e:
                self.log(f"{name}：失敗（{type(e).__name__}: {e}）")

    def call_json(self, engine, system: str, user: str, schema: dict) -> dict:
        try:
            return engine.chat_json(system, user, schema)
        except EngineDeferred:
            raise
        except (EngineError, ValueError, KeyError):
            return engine.chat_json(system, user, schema)

    def step_embed(self) -> None:
        engine = self.engines["embed"]
        model = engine.embed_model
        rows = self.conn.execute(
            """SELECT n.id, n.text, n.content_hash FROM notes n
               LEFT JOIN note_vectors v ON v.note_id = n.id
               WHERE n.user_id = ? AND n.deleted_at IS NULL
                 AND (v.note_id IS NULL OR v.content_hash != n.content_hash OR v.model != ?)""",
            (self.user_id, model),
        ).fetchall()
        if not rows:
            return
        self.log(f"向量化 {len(rows)} 則")
        for i in range(0, len(rows), 16):
            batch = rows[i : i + 16]
            vectors = engine.embed([r["text"][:4000] for r in batch])
            with self.conn:
                for r, vec in zip(batch, vectors):
                    self.conn.execute(
                        "INSERT OR REPLACE INTO note_vectors(note_id, content_hash, model, dim, embedding) VALUES(?, ?, ?, ?, ?)",
                        (r["id"], r["content_hash"], model, len(vec), to_blob(vec)),
                    )
                    self.conn.execute(
                        "DELETE FROM theme_members WHERE note_id = ? AND assigned_by = 'ai'", (r["id"],)
                    )
        self.notes_processed = max(self.notes_processed, len(rows))

    def step_extract(self) -> None:
        version, prompt = load_prompt("extract")
        engine = self.engines["extract"]
        rows = self.conn.execute(
            """SELECT n.id, n.text, n.content_hash FROM notes n
               LEFT JOIN note_analysis a ON a.note_id = n.id AND a.prompt_version = ?
               WHERE n.user_id = ? AND n.deleted_at IS NULL
                 AND (a.note_id IS NULL OR a.content_hash != n.content_hash)
               ORDER BY n.created_at""",
            (version, self.user_id),
        ).fetchall()
        if not rows:
            return
        self.log(f"萃取 {len(rows)} 則（{engine.name}）")
        size = 20 if engine.name == "claude" else 4
        done = 0
        for i in range(0, len(rows), size):
            batch = rows[i : i + size]
            payload = [{"n": j + 1, "text": r["text"][:2000]} for j, r in enumerate(batch)]
            try:
                result = self.call_json(engine, prompt, json.dumps({"notes": payload}, ensure_ascii=False), EXTRACT_SCHEMA)
            except EngineDeferred:
                raise
            except Exception as e:
                self.log(f"萃取跳過 {len(batch)} 則：{e}")
                continue
            by_n = {item.get("n"): item for item in result.get("items", []) if isinstance(item, dict)}
            with self.conn:
                for j, r in enumerate(batch):
                    item = by_n.get(j + 1)
                    if not item:
                        continue
                    kind = item.get("kind") if item.get("kind") in KINDS else "other"
                    gist = str(item.get("gist") or "").strip()[:80] or r["text"][:30]
                    entities = [str(e)[:40] for e in item.get("entities", []) if str(e).strip()][:6]
                    label = str(item.get("mood_label") or "").strip()[:12]
                    try:
                        valence = max(-2, min(2, int(item.get("valence", 0))))
                    except (TypeError, ValueError):
                        valence = 0
                    mood = json.dumps({"label": label, "valence": valence}, ensure_ascii=False) if label else None
                    self.conn.execute(
                        """INSERT OR REPLACE INTO note_analysis(note_id, content_hash, model, prompt_version, kind, gist, entities, mood, created_at)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (r["id"], r["content_hash"], engine.model, version, kind, gist,
                         json.dumps(entities, ensure_ascii=False), mood, db.now()),
                    )
                    done += 1
        self.notes_processed = max(self.notes_processed, done)
        self.log(f"萃取完成 {done} 則")

    def eligible_vectors(self) -> tuple[list[str], np.ndarray]:
        version, _ = load_prompt("extract")
        rows = self.conn.execute(
            """SELECT n.id, v.embedding FROM notes n
               JOIN note_vectors v ON v.note_id = n.id AND v.content_hash = n.content_hash
               LEFT JOIN note_analysis a ON a.note_id = n.id AND a.prompt_version = ?
               WHERE n.user_id = ? AND n.deleted_at IS NULL AND COALESCE(a.kind, '') != 'mood'
               ORDER BY n.created_at""",
            (version, self.user_id),
        ).fetchall()
        if not rows:
            return [], np.zeros((0, 0), dtype=np.float32)
        return [r["id"] for r in rows], np.stack([from_blob(r["embedding"]) for r in rows])

    def step_assign(self) -> None:
        conn = self.conn
        uid = self.user_id
        with conn:
            conn.execute(
                """DELETE FROM theme_members WHERE assigned_by != 'removed' AND note_id IN
                   (SELECT id FROM notes WHERE user_id = ? AND deleted_at IS NOT NULL)""",
                (uid,),
            )
        ids, matrix = self.eligible_vectors()
        index = {note_id: i for i, note_id in enumerate(ids)}
        eligible = set(ids)
        with conn:
            conn.execute(
                """DELETE FROM theme_members WHERE assigned_by = 'ai' AND theme_id IN
                   (SELECT id FROM themes WHERE user_id = ?) AND note_id NOT IN
                   (SELECT value FROM json_each(?))""",
                (uid, json.dumps(ids)),
            )

        themes = conn.execute("SELECT id FROM themes WHERE user_id = ? AND status = 'active'", (uid,)).fetchall()
        theme_ids = [t["id"] for t in themes]
        members: dict[str, list[str]] = {t: [] for t in theme_ids}
        removed: set[tuple[str, str]] = set()
        assigned: set[str] = set()
        for row in conn.execute(
            """SELECT m.theme_id, m.note_id, m.assigned_by FROM theme_members m
               JOIN themes t ON t.id = m.theme_id WHERE t.user_id = ? AND t.status = 'active'""",
            (uid,),
        ):
            if row["assigned_by"] == "removed":
                removed.add((row["theme_id"], row["note_id"]))
            elif row["note_id"] in index:
                members[row["theme_id"]].append(row["note_id"])
                assigned.add(row["note_id"])

        threshold = float(self.settings["assign_threshold"])
        unassigned = [n for n in ids if n not in assigned]
        live = [t for t in theme_ids if members[t]]
        added = 0
        if live and unassigned:
            centroids = np.stack([self.centroid(matrix, [index[n] for n in members[t]]) for t in live])
            sims = matrix[[index[n] for n in unassigned]] @ centroids.T
            with conn:
                for row_i, note_id in enumerate(unassigned):
                    order = np.argsort(-sims[row_i])
                    for col in order:
                        theme_id = live[col]
                        if sims[row_i, col] < threshold:
                            break
                        if (theme_id, note_id) in removed:
                            continue
                        conn.execute(
                            "INSERT OR REPLACE INTO theme_members(theme_id, note_id, score, assigned_by) VALUES(?, ?, ?, 'ai')",
                            (theme_id, note_id, float(sims[row_i, col])),
                        )
                        members[theme_id].append(note_id)
                        assigned.add(note_id)
                        added += 1
                        break

        leftovers = [n for n in ids if n not in assigned]
        created = self.cluster(leftovers, matrix, index)
        if added or created:
            self.log(f"歸入既有主題 {added} 則，新主題 {created} 個")

        now = db.now()
        with conn:
            for row in conn.execute(
                "SELECT id FROM themes WHERE user_id = ? AND status = 'active'", (uid,)
            ).fetchall():
                count = conn.execute(
                    "SELECT COUNT(*) FROM theme_members WHERE theme_id = ? AND assigned_by IN ('ai', 'user')",
                    (row["id"],),
                ).fetchone()[0]
                if count < 2:
                    conn.execute("UPDATE themes SET status = 'archived', updated_at = ? WHERE id = ?", (now, row["id"]))
                    self.themes_changed += 1
            for row in conn.execute(
                "SELECT id, member_hash FROM themes WHERE user_id = ? AND status = 'active'", (uid,)
            ).fetchall():
                member_hash = self.member_hash(row["id"])
                if member_hash != row["member_hash"]:
                    conn.execute("UPDATE themes SET member_hash = ? WHERE id = ?", (member_hash, row["id"]))
        self.update_related(ids, matrix)

    def centroid(self, matrix: np.ndarray, rows: list[int]) -> np.ndarray:
        c = matrix[rows].mean(axis=0)
        norm = np.linalg.norm(c)
        return c / norm if norm > 0 else c

    def cluster(self, leftovers: list[str], matrix: np.ndarray, index: dict) -> int:
        min_size = int(self.settings["min_cluster_size"])
        if len(leftovers) < max(min_size, 2):
            return 0
        from sklearn.cluster import AgglomerativeClustering

        sub = matrix[[index[n] for n in leftovers]].astype(np.float64)
        labels = AgglomerativeClustering(
            n_clusters=None, metric="cosine", linkage="average",
            distance_threshold=1 - float(self.settings["assign_threshold"]),
        ).fit_predict(sub)
        created = 0
        now = db.now()
        with self.conn:
            for label in sorted(set(labels)):
                rows = [i for i, l in enumerate(labels) if l == label]
                if len(rows) < min_size:
                    continue
                centroid = self.centroid(sub.astype(np.float32), rows)
                theme_id = db.new_id()
                self.conn.execute(
                    "INSERT INTO themes(id, user_id, title, status, created_at, updated_at) VALUES(?, ?, ?, 'active', ?, ?)",
                    (theme_id, self.user_id, PENDING_TITLE, now, now),
                )
                for i in rows:
                    self.conn.execute(
                        "INSERT INTO theme_members(theme_id, note_id, score, assigned_by) VALUES(?, ?, ?, 'ai')",
                        (theme_id, leftovers[i], float(sub[i].astype(np.float32) @ centroid)),
                    )
                created += 1
        self.themes_changed += created
        return created

    def member_hash(self, theme_id: str) -> str:
        rows = self.conn.execute(
            """SELECT n.id, n.content_hash FROM theme_members m JOIN notes n ON n.id = m.note_id
               WHERE m.theme_id = ? AND m.assigned_by IN ('ai', 'user') ORDER BY n.id""",
            (theme_id,),
        ).fetchall()
        return hashlib.sha256("|".join(f"{r['id']}:{r['content_hash']}" for r in rows).encode()).hexdigest()

    def update_related(self, ids: list[str], matrix: np.ndarray, k: int = 3, floor: float = 0.55) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM note_related WHERE note_id IN (SELECT id FROM notes WHERE user_id = ?)", (self.user_id,)
            )
            if len(ids) < 2:
                return
            for start in range(0, len(ids), 512):
                block = matrix[start : start + 512] @ matrix.T
                for r in range(block.shape[0]):
                    block[r, start + r] = -1
                top = np.argsort(-block, axis=1)[:, :k]
                for r in range(block.shape[0]):
                    for c in top[r]:
                        score = float(block[r, c])
                        if score >= floor:
                            self.conn.execute(
                                "INSERT INTO note_related(note_id, related_id, score) VALUES(?, ?, ?)",
                                (ids[start + r], ids[c], score),
                            )

    def theme_notes(self, theme_id: str, limit: int = 60) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT n.id, n.text, n.created_at FROM theme_members m JOIN notes n ON n.id = m.note_id
               WHERE m.theme_id = ? AND m.assigned_by IN ('ai', 'user') AND n.deleted_at IS NULL
               ORDER BY n.created_at DESC LIMIT ?""",
            (theme_id, limit),
        ).fetchall()[::-1]

    def step_theme(self) -> None:
        version, prompt = load_prompt("theme")
        engine = self.engines["theme"]
        themes = self.conn.execute(
            """SELECT id, title, title_locked FROM themes
               WHERE user_id = ? AND status = 'active' AND member_hash != written_hash""",
            (self.user_id,),
        ).fetchall()
        if not themes:
            return
        self.log(f"撰寫主題 {len(themes)} 個（{engine.name}）")
        for theme in themes:
            notes = self.theme_notes(theme["id"])
            payload = {
                "current_title": "" if theme["title"] == PENDING_TITLE else theme["title"],
                "notes": [
                    {"n": i + 1, "date": day(n["created_at"]), "text": n["text"][:600]} for i, n in enumerate(notes)
                ],
            }
            try:
                result = self.call_json(engine, prompt, json.dumps(payload, ensure_ascii=False), THEME_SCHEMA)
            except EngineDeferred:
                raise
            except Exception as e:
                self.log(f"主題撰寫跳過：{e}")
                continue
            title = str(result.get("title") or "").strip()[:30] or PENDING_TITLE
            summary = str(result.get("summary") or "").strip()[:1000]
            member_hash = self.member_hash(theme["id"])
            with self.conn:
                self.conn.execute(
                    """UPDATE themes SET title = CASE WHEN title_locked = 1 THEN title ELSE ? END,
                       summary = ?, model = ?, prompt_version = ?, member_hash = ?, written_hash = ?, updated_at = ?
                       WHERE id = ?""",
                    (title, summary, engine.model, version, member_hash, member_hash, db.now(), theme["id"]),
                )
            self.themes_changed += 1

    def step_insight(self) -> None:
        if self.themes_changed == 0:
            return
        version, prompt = load_prompt("insight")
        engine = self.engines["insight"]
        extract_version, _ = load_prompt("extract")
        themes = self.conn.execute(
            "SELECT id, title, summary FROM themes WHERE user_id = ? AND status = 'active' AND written_hash != '' ORDER BY created_at",
            (self.user_id,),
        ).fetchall()
        if len(themes) == 0:
            return
        note_map: dict[int, str] = {}
        theme_map: dict[int, str] = {}
        payload = []
        for ti, theme in enumerate(themes, start=1):
            theme_map[ti] = theme["id"]
            entries = []
            for n in self.theme_notes(theme["id"], limit=15):
                number = len(note_map) + 1
                note_map[number] = n["id"]
                gist = self.conn.execute(
                    "SELECT gist FROM note_analysis WHERE note_id = ? AND prompt_version = ?", (n["id"], extract_version)
                ).fetchone()
                entries.append({"n": number, "date": day(n["created_at"]), "gist": gist["gist"] if gist else n["text"][:120]})
            payload.append({"t": ti, "title": theme["title"], "summary": theme["summary"], "notes": entries})
        self.log(f"找關聯與洞察（{engine.name}）")
        result = self.call_json(engine, prompt, json.dumps({"themes": payload}, ensure_ascii=False), INSIGHT_SCHEMA)

        def notes_of(numbers) -> str:
            return json.dumps([note_map[n] for n in numbers if isinstance(n, int) and n in note_map])

        dismissed = {
            r["text"] for r in self.conn.execute(
                "SELECT text FROM insights WHERE user_id = ? AND dismissed_at IS NOT NULL", (self.user_id,)
            )
        }
        now = db.now()
        with self.conn:
            self.conn.execute("DELETE FROM theme_links WHERE user_id = ?", (self.user_id,))
            for link in result.get("links", [])[:8]:
                a, b = theme_map.get(link.get("from")), theme_map.get(link.get("to"))
                if not a or not b or a == b:
                    continue
                self.conn.execute(
                    "INSERT OR REPLACE INTO theme_links(user_id, from_theme, to_theme, relation, note_ids, model) VALUES(?, ?, ?, ?, ?, ?)",
                    (self.user_id, a, b, str(link.get("relation", ""))[:200], notes_of(link.get("notes", [])), engine.model),
                )
            self.conn.execute("DELETE FROM insights WHERE user_id = ? AND dismissed_at IS NULL", (self.user_id,))
            count = 0
            for item in result.get("insights", [])[:8]:
                text = str(item.get("text") or "").strip()[:400]
                kind = item.get("kind")
                if not text or kind not in INSIGHT_KINDS or text in dismissed:
                    continue
                self.conn.execute(
                    """INSERT INTO insights(id, user_id, theme_id, kind, text, note_ids, model, prompt_version, created_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (db.new_id(), self.user_id, theme_map.get(item.get("theme")), kind, text,
                     notes_of(item.get("notes", [])), engine.model, version, now),
                )
                count += 1
        self.log(f"關聯 {len(result.get('links', []))} 條，洞察 {count} 則")


def run(conn: sqlite3.Connection, user_id: str, engines: dict, settings: dict, run_id: str | None = None) -> Run:
    r = Run(conn, user_id, engines, settings, run_id)
    r.execute()
    return r
