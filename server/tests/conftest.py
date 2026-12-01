import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jasmind import db  # noqa: E402
from jasmind.app import create_app  # noqa: E402

TOPICS = ["咖啡", "跑步", "旅行"]


class FakeEngine:
    def __init__(self, name="ollama"):
        self.name = name
        self.model = f"fake-{name}"
        self.embed_model = "fake-embed"
        self.calls = {"embed": 0, "extract": 0, "theme": 0, "insight": 0}

    def embed(self, texts):
        self.calls["embed"] += len(texts)
        out = []
        for t in texts:
            seed = int(hashlib.md5(t.encode()).hexdigest()[:8], 16)
            rng = np.random.default_rng(seed)
            v = rng.normal(0, 0.08, 8)
            for i, topic in enumerate(TOPICS):
                if topic in t:
                    v[i] += 1
            out.append(v.tolist())
        return out

    def chat_json(self, system, user, schema):
        data = json.loads(user)
        props = schema["properties"]
        if "items" in props:
            self.calls["extract"] += len(data["notes"])
            return {"items": [
                {"n": n["n"], "kind": "mood" if "心情" in n["text"] else "idea", "gist": n["text"][:10],
                 "entities": [], "mood_label": "開心" if "心情" in n["text"] else "", "valence": 1}
                for n in data["notes"]
            ]}
        if "title" in props:
            self.calls["theme"] += 1
            text = " ".join(n["text"] for n in data["notes"])
            topic = next((t for t in TOPICS if t in text), "其他")
            return {"title": f"{topic}主題", "summary": f"你在想{topic}。", "key_notes": [1]}
        self.calls["insight"] += 1
        themes = data["themes"]
        links = [{"from": 1, "to": 2, "relation": "相關", "notes": [1]}] if len(themes) > 1 else []
        return {"links": links, "insights": [{"kind": "open_question", "theme": 1, "text": "你還沒決定。", "notes": [1]}]}


@pytest.fixture
def engine():
    return FakeEngine()


@pytest.fixture
def app(tmp_path, engine):
    return create_app(tmp_path / "test.db", engine_factory=lambda s: {k: engine for k in ("embed", "extract", "theme", "insight", "ask")}, background=False)


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def conn(app, tmp_path):
    c = db.connect(tmp_path / "test.db")
    yield c
    c.close()


def make_device(conn, user, device="iPhone"):
    import secrets

    user_id = db.get_or_create_user(conn, user)
    token = secrets.token_urlsafe(16)
    with conn:
        conn.execute(
            "INSERT INTO devices(id, user_id, name, token_hash, created_at) VALUES(?, ?, ?, ?, ?)",
            (db.new_id(), user_id, device, db.sha256(token), db.now()),
        )
    return user_id, {"Authorization": f"Bearer {token}"}
