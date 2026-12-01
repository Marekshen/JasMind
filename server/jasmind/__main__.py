import argparse
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

from . import config, db


def cmd_serve(args) -> None:
    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(), host=config.HOST, port=config.PORT, log_level="info")


def cmd_pair(args) -> None:
    import qrcode

    conn = db.connect()
    db.init(conn)
    user_id = db.get_or_create_user(conn, args.user)
    token = secrets.token_urlsafe(32)
    device_id = db.new_id()
    with conn:
        conn.execute(
            "INSERT INTO devices(id, user_id, name, token_hash, created_at) VALUES(?, ?, ?, ?, ?)",
            (device_id, user_id, args.device, db.sha256(token), db.now()),
        )
    cf = config.load_env_file(config.DATA_DIR / "cloudflare.env")
    payload = {
        "v": 1,
        "url": args.url or config.PUBLIC_URL,
        "cfId": cf.get("CF_ACCESS_CLIENT_ID", ""),
        "cfSecret": cf.get("CF_ACCESS_CLIENT_SECRET", ""),
        "token": token,
    }
    if not payload["cfId"]:
        print("注意：data/cloudflare.env 沒有 Service Token，手機會無法通過 Cloudflare Access。")
    img = qrcode.make(json.dumps(payload, separators=(",", ":")), box_size=10, border=4)
    fd, path = tempfile.mkstemp(prefix="jasmind-pair-", suffix=".png")
    os.close(fd)
    img.save(path)
    print(f"已建立裝置「{args.device}」給使用者「{args.user}」。")
    print("請用 JasMind App 的「設定 → 掃描配對」掃描開啟的 QR code。")
    try:
        os.startfile(path)
        input("掃描完成後按 Enter 刪除 QR code 圖檔...")
        time.sleep(0.5)
    finally:
        Path(path).unlink(missing_ok=True)


def cmd_users(args) -> None:
    conn = db.connect()
    db.init(conn)
    for u in conn.execute("SELECT * FROM users ORDER BY created_at"):
        notes = conn.execute("SELECT COUNT(*) FROM notes WHERE user_id = ? AND deleted_at IS NULL", (u["id"],)).fetchone()[0]
        print(f"{u['name']}：{notes} 則筆記")
        for d in conn.execute("SELECT * FROM devices WHERE user_id = ? ORDER BY created_at", (u["id"],)):
            state = "已撤銷" if d["revoked_at"] else "有效"
            seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(d["last_seen_at"])) if d["last_seen_at"] else "未連線"
            print(f"  {d['id'][:8]}  {d['name']}  {state}  最後連線 {seen}")


def cmd_revoke(args) -> None:
    conn = db.connect()
    with conn:
        cur = conn.execute(
            "UPDATE devices SET revoked_at = ? WHERE id LIKE ? AND revoked_at IS NULL", (db.now(), args.device_id + "%")
        )
    print(f"撤銷 {cur.rowcount} 台裝置")


def cmd_organize(args) -> None:
    from . import engines, pipeline

    conn = db.connect()
    db.init(conn)
    row = conn.execute("SELECT id FROM users WHERE name = ?", (args.user,)).fetchone()
    if not row:
        sys.exit(f"找不到使用者 {args.user}")
    settings = db.get_settings(conn)
    start = time.time()
    result = pipeline.run(conn, row["id"], engines.build(settings), settings)
    print("\n".join(result.lines))
    print(f"完成，用時 {time.time() - start:.0f} 秒")


def cmd_engine(args) -> None:
    conn = db.connect()
    db.init(conn)
    settings = db.get_settings(conn)
    if args.step:
        if args.step == "all":
            value = {"extract": args.engine, "theme": args.engine, "insight": args.engine, "ask": args.engine}
        else:
            value = {args.step: args.engine}
        db.set_setting(conn, "engines", {**settings["engines"], **value})
        settings = db.get_settings(conn)
    print(json.dumps(settings["engines"], ensure_ascii=False, indent=2))


def cmd_backup(args) -> None:
    from .worker import backup

    print(backup(config.db_path()))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="jasmind")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve").set_defaults(fn=cmd_serve)
    p = sub.add_parser("pair")
    p.add_argument("--user", required=True)
    p.add_argument("--device", required=True)
    p.add_argument("--url")
    p.set_defaults(fn=cmd_pair)
    sub.add_parser("users").set_defaults(fn=cmd_users)
    p = sub.add_parser("revoke")
    p.add_argument("device_id")
    p.set_defaults(fn=cmd_revoke)
    p = sub.add_parser("organize")
    p.add_argument("--user", required=True)
    p.set_defaults(fn=cmd_organize)
    p = sub.add_parser("engine")
    p.add_argument("step", nargs="?", choices=["extract", "theme", "insight", "ask", "all"])
    p.add_argument("engine", nargs="?", choices=["ollama", "claude"])
    p.set_defaults(fn=cmd_engine)
    sub.add_parser("backup").set_defaults(fn=cmd_backup)
    args = parser.parse_args()
    if getattr(args, "step", None) and not getattr(args, "engine", None):
        parser.error("需要指定 ollama 或 claude")
    args.fn(args)


if __name__ == "__main__":
    main()
