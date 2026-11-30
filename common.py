"""六个场景共用的薄封装层。

这里刻意只做三件事：
1. 建 OpenViking HTTP client（所有场景都走同一个服务端，端口 1933）；
2. 建 LangChain 的 ChatModel（OpenAI 兼容端点，换模型只改 .env）；
3. 几个打印/等待/读写文件的小工具，避免每个脚本重复样板代码。

注意：Embedding 和摘要模型（vlm）都配在 OpenViking 服务端的 ov.conf 里，
不在这一层。应用侧只负责「说人话」，索引和向量化是服务端的事。
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

from dotenv import load_dotenv
from openviking_sdk import SyncHTTPClient

# 中文 Windows 上 stdout 被重定向到文件时会用 GBK 编码，遇到非 GBK 字符直接崩。
# 这里统一改成 UTF-8，控制台和重定向都安全。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

load_dotenv()

OV_URL = os.getenv("OPENVIKING_URL", "http://127.0.0.1:1933")
OV_KEY = os.getenv("OPENVIKING_API_KEY", "dev-root-key")

LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_BASE_URL = os.getenv("LLM_BASE_URL") or None
LLM_API_KEY = os.getenv("LLM_API_KEY") or "sk-placeholder"

# OpenViking 的 Home 别名：服务端按当前 API Key 认证出的 user 展开成
# viking://user/<uid>/... 。所以同一个模板串，对不同用户天然隔离。
HOME = "viking://~"
MEMORIES = f"{HOME}/memories"


# --------------------------------------------------------------------------- #
# 连接
# --------------------------------------------------------------------------- #
def ov() -> SyncHTTPClient:
    """返回一个已 initialize 的同步 client。用完记得 close()。"""
    client = SyncHTTPClient(url=OV_URL, api_key=OV_KEY, timeout=120.0)
    client.initialize()
    return client


def llm(temperature: float = 0.2, **kwargs: Any):
    """OpenAI 兼容的 ChatModel。指向 Ark / DeepSeek / vLLM 都只要改 .env。"""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=LLM_MODEL,
        temperature=temperature,
        api_key=LLM_API_KEY,
        base_url=LLM_BASE_URL,
        **kwargs,
    )


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def hr(title: str = "", char: str = "=", width: int = 74) -> None:
    if title:
        pad = max(width - len(title) - 2, 0)
        print(f"\n{char * (pad // 2)} {title} {char * (pad - pad // 2)}")
    else:
        print(char * width)


def step(msg: str) -> None:
    print(f"  -> {msg}")


def note(msg: str) -> None:
    print(f"     {msg}")


def jdump(obj: Any, limit: int = 1200) -> str:
    text = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    return text if len(text) <= limit else text[:limit] + " …(截断)"


def wait_task(client: SyncHTTPClient, task_id: str | None, timeout: float = 300.0) -> dict | None:
    """轮询后台任务。

    session.commit() 是「同步归档 + 异步摘要/记忆提取」两段式：
    返回时归档已经落盘，但摘要和长期记忆还在后台跑。想立刻检索到新记忆，
    必须等这个任务完成。
    """
    if not task_id:
        return None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = client.get_task(task_id)
        if task is None:
            raise RuntimeError(f"任务 {task_id} 不存在")
        status = task.get("status")
        if status == "completed":
            return task
        if status in {"failed", "cancelled"}:
            raise RuntimeError(f"任务失败: {jdump(task)}")
        time.sleep(1.0)
    raise TimeoutError(f"任务 {task_id} 在 {timeout}s 内没有完成")


def upsert(client: SyncHTTPClient, uri: str, content: str) -> str:
    """写文件：不存在就 create，存在就 replace。

    服务端 write(mode="create") 遇到已存在会返回 409，所以要先判断。
    """
    exists = _file_exists(client, uri)
    mode = "replace" if exists else "create"
    client.write(uri, content, mode=mode, wait=True, timeout=120.0)
    return mode


def _file_exists(client: SyncHTTPClient, uri: str) -> bool:
    try:
        info = client.stat(uri)
        return not info.get("isDir", False)
    except Exception:
        return False


def read_or(client: SyncHTTPClient, uri: str, default: str = "") -> str:
    try:
        return client.read(uri)
    except Exception:
        return default


def try_read(client: SyncHTTPClient, *uris: str) -> str:
    """按顺序尝试多个 URI，返回第一个能读到的内容。"""
    for uri in uris:
        content = read_or(client, uri, "")
        if content.strip():
            return content
    return ""


def ls_names(client: SyncHTTPClient, uri: str) -> list[str]:
    try:
        entries = client.ls(uri)
    except Exception:
        return []
    return [e.get("name", "?") for e in entries if e.get("name") not in {".abstract.md", ".overview.md"}]


def flatten_text(obj: Any, _depth: int = 0) -> str:
    """把任意嵌套的返回结构里所有字符串抽出来。

    get_session_context / find 的返回结构会随服务端版本变，硬编码字段名容易崩；
    演示脚本只关心「一共塞了多少字给模型」，所以暴力拍平最稳。
    """
    if _depth > 8:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return "\n".join(flatten_text(v, _depth + 1) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return "\n".join(flatten_text(v, _depth + 1) for v in obj)
    return ""


def rough_tokens(text: str) -> int:
    """粗估 token 数：中文约 1.6 字/token，英文约 4 字符/token。

    仅用于对比「压缩前 vs 压缩后」的量级，不追求精确。
    """
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return int(cjk / 1.6 + other / 4)


def ensure_session(client: SyncHTTPClient, session_id: str, options: dict | None = None) -> None:
    """创建会话；已存在就复用。

    options 里可以塞 memory_policy —— 见 s1/s2，用来关掉某些会话的长期记忆抽取。
    """
    try:
        client.create_session(session_id=session_id, options=options)
    except Exception as exc:  # 已存在时不同版本抛的异常不一样，统一忽略
        if "exist" not in str(exc).lower():
            raise
