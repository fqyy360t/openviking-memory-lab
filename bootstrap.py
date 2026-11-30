"""首次启动自助脚本：建数据用户，把 user_key 写回 .env。

为什么要单独一步：OpenViking 的 root key 只能调管理接口，读写 viking:// 数据必须用
tenant 用户的 key。少了这一步，所有场景都会返回
PERMISSION_DENIED: ROOT API keys cannot access tenant-scoped data APIs。

重复执行安全：已有 OPENVIKING_API_KEY 就跳过；用户已存在则重置 key。
"""

from __future__ import annotations

import os
import re
import sys
import urllib.request
from pathlib import Path

from common import note, step
from openviking_sdk import SyncHTTPClient

ENV_PATH = Path(__file__).with_name(".env")
ACCOUNT = os.getenv("OPENVIKING_ACCOUNT", "default")
USER = os.getenv("OPENVIKING_USER", "lab-user")


def probe(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def write_env(key: str, value: str) -> None:
    if not ENV_PATH.exists():
        raise SystemExit("找不到 .env，先执行：cp .env.example .env")
    text = ENV_PATH.read_text(encoding="utf-8")
    line = f"{key}={value}"
    if re.search(rf"^{re.escape(key)}=.*$", text, flags=re.M):
        text = re.sub(rf"^{re.escape(key)}=.*$", line, text, count=1, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n" + line + "\n"
    ENV_PATH.write_text(text, encoding="utf-8")


def main() -> int:
    url = os.getenv("OPENVIKING_URL", "http://127.0.0.1:1933").rstrip("/")
    user_key = (os.getenv("OPENVIKING_API_KEY") or "").strip()
    root_key = (os.getenv("OPENVIKING_ROOT_API_KEY") or "").strip()

    step(f"检查服务端 {url}/health")
    if not probe(url):
        note("不通。先执行 docker compose up -d，等 20 秒左右再重试。")
        return 1
    note("服务端在跑")

    if user_key:
        note(f"OPENVIKING_API_KEY 已有值（{user_key[:12]}…），无需重建")
        return 0

    if not root_key:
        note("缺少 OPENVIKING_ROOT_API_KEY，无法创建用户。检查 .env。")
        return 2

    step(f"用 root key 注册 {ACCOUNT}/{USER}")
    client = SyncHTTPClient(url=url, api_key=root_key, timeout=60.0)
    client.initialize()
    key = None
    try:
        try:
            result = client.admin_register_user(ACCOUNT, USER)
            key = result.get("user_key") or result.get("api_key")
            note("新建用户成功")
        except Exception as exc:
            note(f"注册未成功（{str(exc)[:80]}），尝试重置已有用户的 key")
            result = client.admin_regenerate_key(ACCOUNT, USER)
            key = result.get("user_key") or result.get("api_key")
    finally:
        client.close()

    if not key:
        note("没拿到 user_key，检查 root key 是否与 ov.conf 里的 root_api_key 一致")
        return 3

    write_env("OPENVIKING_API_KEY", key)
    note(f"已写入 .env：OPENVIKING_API_KEY={key[:12]}…")
    print("\n就绪。下一步：python run_all.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
