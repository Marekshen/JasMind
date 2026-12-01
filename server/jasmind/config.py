import os
from pathlib import Path

VERSION = "0.2.0"

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("JASMIND_DATA", ROOT / "data"))
BACKUP_DIR = Path(os.environ.get("JASMIND_BACKUPS", ROOT / "backups"))
PROMPTS_DIR = ROOT / "prompts"

HOST = "127.0.0.1"
PORT = int(os.environ.get("JASMIND_PORT", "8765"))
PUBLIC_URL = os.environ.get("JASMIND_URL", "https://jasmind.marekshen.net")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
CLAUDE_EXE = os.environ.get("JASMIND_CLAUDE", "claude")

DEFAULT_SETTINGS = {
    "engines": {"embed": "ollama", "extract": "ollama", "theme": "claude", "insight": "claude", "ask": "claude"},
    "models": {"embed": "bge-m3", "chat": "qwen3:30b-a3b", "claude": "sonnet"},
    "assign_threshold": 0.55,
    "min_cluster_size": 2,
    "nightly_organize": "02:00",
    "nightly_backup": "03:00",
    "backup_keep": 30,
}


def db_path() -> Path:
    return DATA_DIR / "jasmind.db"


def load_env_file(path: Path) -> dict:
    values = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values
