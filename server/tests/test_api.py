import uuid

from conftest import make_device


def note(text, t=1000.0, **kw):
    return {"id": kw.get("id", str(uuid.uuid4()).upper()), "text": text, "createdAt": t, "updatedAt": kw.get("updated", t),
            "deletedAt": kw.get("deleted"), "source": "app"}


def test_requires_token(client):
    assert client.post("/v1/sync", json={"since": 0, "changes": []}).status_code == 401
    assert client.get("/v1/me", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_sync_roundtrip_and_cursor(client, conn):
    _, h = make_device(conn, "爸爸")
    a = note("第一則")
    r = client.post("/v1/sync", headers=h, json={"since": 0, "changes": [a]}).json()
    assert r["accepted"] == [a["id"].lower()]
    assert r["changes"] == []
    cursor = r["cursor"]
    assert cursor > 0

    r2 = client.post("/v1/sync", headers=h, json={"since": cursor, "changes": []}).json()
    assert r2["changes"] == [] and r2["cursor"] == cursor

    restore = client.post("/v1/sync", headers=h, json={"since": 0, "changes": []}).json()
    assert [n["text"] for n in restore["changes"]] == ["第一則"]


def test_second_device_receives_changes(client, conn):
    _, h1 = make_device(conn, "爸爸", "手機")
    make_device(conn, "爸爸", "iPad")
    _, h2 = make_device(conn, "爸爸", "第二支")
    client.post("/v1/sync", headers=h1, json={"since": 0, "changes": [note("A")]})
    r = client.post("/v1/sync", headers=h2, json={"since": 0, "changes": []}).json()
    assert [n["text"] for n in r["changes"]] == ["A"]


def test_users_are_isolated(client, conn):
    _, dad = make_device(conn, "爸爸")
    _, kid = make_device(conn, "女兒")
    secret = note("爸爸的秘密")
    client.post("/v1/sync", headers=dad, json={"since": 0, "changes": [secret]})
    r = client.post("/v1/sync", headers=kid, json={"since": 0, "changes": []}).json()
    assert r["changes"] == []
    hijack = dict(secret, text="被改了", updatedAt=9999)
    r = client.post("/v1/sync", headers=kid, json={"since": 0, "changes": [hijack]}).json()
    assert r["accepted"] == []
    assert conn.execute("SELECT text FROM notes").fetchone()[0] == "爸爸的秘密"


def test_last_write_wins(client, conn):
    _, h = make_device(conn, "爸爸")
    n = note("v1", t=100)
    client.post("/v1/sync", headers=h, json={"since": 0, "changes": [n]})
    client.post("/v1/sync", headers=h, json={"since": 0, "changes": [dict(n, text="v3", updatedAt=300)]})
    stale = client.post("/v1/sync", headers=h, json={"since": 999999, "changes": [dict(n, text="v2", updatedAt=200)]}).json()
    assert stale["accepted"] == [n["id"].lower()]
    assert [c["text"] for c in stale["changes"]] == ["v3"]
    assert conn.execute("SELECT text FROM notes").fetchone()[0] == "v3"


def test_soft_delete_propagates(client, conn):
    _, h = make_device(conn, "爸爸")
    n = note("刪我", t=100)
    client.post("/v1/sync", headers=h, json={"since": 0, "changes": [n]})
    client.post("/v1/sync", headers=h, json={"since": 0, "changes": [dict(n, updatedAt=200, deletedAt=200)]})
    r = client.post("/v1/sync", headers=h, json={"since": 0, "changes": []}).json()
    assert r["changes"][0]["deletedAt"] == 200


def test_revoked_device(client, conn):
    _, h = make_device(conn, "爸爸")
    with conn:
        conn.execute("UPDATE devices SET revoked_at = 1")
    assert client.get("/v1/me", headers=h).status_code == 401


def test_me(client, conn):
    _, h = make_device(conn, "女兒")
    body = client.get("/v1/me", headers=h).json()
    assert body["user"] == "女兒"
    assert body["engines"]["theme"] == "claude"
