import uuid

from conftest import make_device

from jasmind import db, pipeline


def add(client, h, texts, t0=1000.0):
    notes = [{"id": str(uuid.uuid4()), "text": t, "createdAt": t0 + i, "updatedAt": t0 + i, "deletedAt": None, "source": "app"}
             for i, t in enumerate(texts)]
    client.post("/v1/sync", headers=h, json={"since": 0, "changes": notes})
    return notes


def organize(conn, user_id, engine):
    settings = db.get_settings(conn)
    return pipeline.run(conn, user_id, {k: engine for k in ("embed", "extract", "theme", "insight")}, settings)


COFFEE = ["咖啡要買新的豆子", "早上的咖啡很香", "想學手沖咖啡", "咖啡店的點子"]
RUN = ["跑步十公里好累", "明天早上去跑步", "跑步鞋該換了"]


def test_organize_creates_themes(client, conn, engine):
    uid, h = make_device(conn, "爸爸")
    add(client, h, COFFEE + RUN + ["今天心情很好"])
    r = organize(conn, uid, engine)
    assert not r.deferred, r.lines
    snap = client.get("/v1/knowledge", headers=h).json()
    titles = sorted(t["title"] for t in snap["themes"])
    assert titles == ["咖啡主題", "跑步主題"]
    by_title = {t["title"]: t for t in snap["themes"]}
    assert len(by_title["咖啡主題"]["noteIds"]) == 4
    mood = [a for a in snap["analyses"] if a["kind"] == "mood"]
    assert len(mood) == 1 and mood[0]["mood"]["label"] == "開心"
    assert all(m not in sum((t["noteIds"] for t in snap["themes"]), []) for m in [mood[0]["noteId"]])
    assert snap["insights"] and snap["links"]


def test_incremental_only_processes_new(client, conn, engine):
    uid, h = make_device(conn, "爸爸")
    add(client, h, COFFEE + RUN)
    organize(conn, uid, engine)
    before = dict(engine.calls)
    add(client, h, ["咖啡豆的產地"], t0=5000)
    organize(conn, uid, engine)
    assert engine.calls["embed"] - before["embed"] == 1
    assert engine.calls["extract"] - before["extract"] == 1
    assert engine.calls["theme"] - before["theme"] == 1
    snap = client.get("/v1/knowledge", headers=h).json()
    coffee = next(t for t in snap["themes"] if t["title"] == "咖啡主題")
    assert len(coffee["noteIds"]) == 5

    before = dict(engine.calls)
    organize(conn, uid, engine)
    assert engine.calls == before


def test_user_removal_sticks(client, conn, engine):
    uid, h = make_device(conn, "爸爸")
    add(client, h, COFFEE)
    organize(conn, uid, engine)
    theme = client.get("/v1/knowledge", headers=h).json()["themes"][0]
    victim = theme["noteIds"][0]
    assert client.post(f"/v1/themes/{theme['id']}/feedback", headers=h, json={"action": "remove_note", "noteId": victim}).status_code == 200
    with conn:
        conn.execute("UPDATE note_vectors SET content_hash = 'x' WHERE note_id = ?", (victim,))
    organize(conn, uid, engine)
    theme = client.get("/v1/knowledge", headers=h).json()["themes"][0]
    assert victim not in theme["noteIds"]


def test_rename_locks_title(client, conn, engine):
    uid, h = make_device(conn, "爸爸")
    add(client, h, COFFEE)
    organize(conn, uid, engine)
    theme = client.get("/v1/knowledge", headers=h).json()["themes"][0]
    client.post(f"/v1/themes/{theme['id']}/feedback", headers=h, json={"action": "rename", "title": "我的咖啡"})
    add(client, h, ["咖啡磨豆機"], t0=9000)
    organize(conn, uid, engine)
    theme = client.get("/v1/knowledge", headers=h).json()["themes"][0]
    assert theme["title"] == "我的咖啡" and len(theme["noteIds"]) == 5


def test_deleted_note_leaves_theme(client, conn, engine):
    uid, h = make_device(conn, "爸爸")
    notes = add(client, h, COFFEE)
    organize(conn, uid, engine)
    gone = dict(notes[0], updatedAt=99999, deletedAt=99999)
    client.post("/v1/sync", headers=h, json={"since": 0, "changes": [gone]})
    theme = client.get("/v1/knowledge", headers=h).json()["themes"][0]
    assert notes[0]["id"] not in theme["noteIds"]


def test_knowledge_isolated(client, conn, engine):
    uid, dad = make_device(conn, "爸爸")
    _, kid = make_device(conn, "女兒")
    add(client, dad, COFFEE)
    organize(conn, uid, engine)
    snap = client.get("/v1/knowledge", headers=kid).json()
    assert snap["themes"] == [] and snap["analyses"] == []
    theme = client.get("/v1/knowledge", headers=dad).json()["themes"][0]
    assert client.post(f"/v1/themes/{theme['id']}/feedback", headers=kid, json={"action": "rename", "title": "x"}).status_code == 404


def test_organize_endpoint_runs_worker(client, conn, engine, app):
    uid, h = make_device(conn, "爸爸")
    add(client, h, COFFEE)
    run = client.post("/v1/organize", headers=h).json()
    assert run["status"] == "queued"
    again = client.post("/v1/organize", headers=h).json()
    assert again["id"] == run["id"]
    app.state.worker.process(run["id"], uid)
    done = client.get(f"/v1/runs/{run['id']}", headers=h).json()
    assert done["status"] == "done", done
    assert done["themesChanged"] >= 1
