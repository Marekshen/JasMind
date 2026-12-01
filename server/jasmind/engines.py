import json
import os
import re
import subprocess
import tempfile

import httpx

from . import config


class EngineError(Exception):
    pass


class EngineDeferred(EngineError):
    pass


def parse_json_text(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise EngineError("回應不是 JSON")
    return json.loads(text[start : end + 1])


class Ollama:
    name = "ollama"

    def __init__(self, url: str = config.OLLAMA_URL, embed_model: str = "bge-m3", chat_model: str = "qwen3:30b-a3b"):
        self.url = url.rstrip("/")
        self.embed_model = embed_model
        self.chat_model = chat_model

    @property
    def model(self) -> str:
        return self.chat_model

    def available(self) -> bool:
        try:
            httpx.get(f"{self.url}/api/tags", timeout=3).raise_for_status()
            return True
        except Exception:
            return False

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            r = httpx.post(
                f"{self.url}/api/embed",
                json={"model": self.embed_model, "input": texts, "truncate": True},
                timeout=600,
            )
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise EngineError(f"Ollama embed 失敗：{e}") from e
        return r.json()["embeddings"]

    def chat_json(self, system: str, user: str, schema: dict) -> dict:
        try:
            r = httpx.post(
                f"{self.url}/api/chat",
                json={
                    "model": self.chat_model,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "format": schema,
                    "stream": False,
                    "think": False,
                    "keep_alive": "10m",
                    "options": {"temperature": 0.2, "num_ctx": 8192},
                },
                timeout=1800,
            )
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise EngineError(f"Ollama chat 失敗：{e}") from e
        return parse_json_text(r.json()["message"]["content"])


QUOTA_PATTERN = re.compile(r"usage limit|rate limit|limit reached|quota|credit balance|overloaded|429", re.I)


class Claude:
    name = "claude"

    def __init__(self, exe: str = config.CLAUDE_EXE, model: str = "sonnet"):
        self.exe = exe
        self.model = model

    def chat_json(self, system: str, user: str, schema: dict) -> dict:
        args = [
            self.exe, "-p",
            "--output-format", "json",
            "--model", self.model,
            "--tools", "",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--system-prompt", system,
            "--json-schema", json.dumps(schema, ensure_ascii=False),
        ]
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        with tempfile.TemporaryDirectory(prefix="jasmind-claude-") as cwd:
            try:
                proc = subprocess.run(
                    args, input=user, capture_output=True, text=True, encoding="utf-8",
                    timeout=900, cwd=cwd, env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as e:
                raise EngineError("Claude 逾時") from e
            except FileNotFoundError as e:
                raise EngineError("找不到 claude 指令") from e
        out = proc.stdout.strip()
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            message = (proc.stderr or out)[-500:]
            if QUOTA_PATTERN.search(message):
                raise EngineDeferred(f"Claude 額度暫時用完：{message}")
            raise EngineError(f"Claude 輸出無法解析（exit {proc.returncode}）：{message}")
        if data.get("is_error") or proc.returncode != 0:
            message = str(data.get("result") or data.get("subtype") or proc.stderr)[-500:]
            if QUOTA_PATTERN.search(message):
                raise EngineDeferred(f"Claude 額度暫時用完：{message}")
            raise EngineError(f"Claude 失敗：{message}")
        structured = data.get("structured_output")
        if isinstance(structured, dict):
            return structured
        return parse_json_text(str(data.get("result", "")))


def build(settings: dict) -> dict:
    models = settings["models"]
    ollama = Ollama(embed_model=models["embed"], chat_model=models["chat"])
    claude = Claude(model=models["claude"])
    engines = {"embed": ollama}
    for step in ("extract", "theme", "insight", "ask"):
        engines[step] = claude if settings["engines"].get(step) == "claude" else ollama
    return engines
