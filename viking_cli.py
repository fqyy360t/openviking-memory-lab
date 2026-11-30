"""viking_cli —— 一个能直接「看见」OpenViking 里有什么的命令行工具。

studio 是连接向导（选服务 → 填地址 → 连），不是一个现成的数据浏览器；
日常看数据用这个更直接。

用法：
    python viking_cli.py tree                  # 整棵文件树
    python viking_cli.py tree viking://~/memories
    python viking_cli.py ls viking://~/sessions
    python viking_cli.py cat viking://~/memories/soul.md
    python viking_cli.py find "汇报格式"        # 语义检索
    python viking_cli.py sessions              # 会话列表（含消息数）
    python viking_cli.py stats                 # 概览：有多少记忆/会话

所有 URI 都用 viking:// 开头。`viking://~` 会自动展开成你的用户空间。
"""

from __future__ import annotations

import sys

from common import MEMORIES, ov

SKIP = {".abstract.md", ".overview.md", ".done", ".failed.json"}


def _fmt_size(n: int | None) -> str:
    if not n:
        return ""
    if n < 1024:
        return f"{n}B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f}K"
    return f"{n / 1024 / 1024:.1f}M"


def cmd_tree(client, uri: str = "viking://", max_depth: int = 4) -> None:
    print(uri)

    def walk(u: str, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = client.ls(u)
        except Exception as exc:
            print("  " * depth + f"! {str(exc)[:80]}")
            return
        for e in entries:
            name = e.get("name") or "?"
            if name in SKIP:
                continue
            is_dir = e.get("isDir")
            suffix = "/" if is_dir else f"  {_fmt_size(e.get('size'))}"
            print("  " * depth + name + suffix)
            if is_dir:
                walk(e.get("uri") or f"{u.rstrip('/')}/{name}", depth + 1)

    walk(uri, 1)


def cmd_ls(client, uri: str) -> None:
    entries = client.ls(uri)
    if not entries:
        print("（空）")
        return
    for e in entries:
        kind = "DIR " if e.get("isDir") else "FILE"
        print(f"{kind}  {_fmt_size(e.get('size')):>6}  {e.get('name')}")


def cmd_cat(client, uri: str) -> None:
    print(client.read(uri))


def cmd_find(client, query: str, target: str = MEMORIES) -> None:
    hits = client.find(query, target_uri=target, limit=8)
    items = hits.get("memories") or hits.get("resources") or []
    if not items:
        print("（没命中）")
        return
    for i, h in enumerate(items, 1):
        print(f"\n[{i}] score={h.get('score')}  {h.get('uri')}")
        abstract = (h.get("abstract") or "").strip()
        if abstract:
            for line in abstract.splitlines()[:4]:
                print(f"    {line}")


def cmd_sessions(client) -> None:
    names = [e.get("name") for e in client.ls("viking://~/sessions") if e.get("name") not in SKIP]
    if not names:
        print("（还没有会话）")
        return
    for name in names:
        try:
            info = client.get_session(name)
            print(
                f"{name:<24} 消息 {info.get('message_count', 0):>3} 条  "
                f"commit {info.get('commit_count', 0)} 次"
            )
        except Exception as exc:
            print(f"{name:<24} ! {str(exc)[:60]}")


def cmd_stats(client) -> None:
    def count(u: str) -> int:
        try:
            return len([e for e in client.ls(u) if e.get("name") not in SKIP])
        except Exception:
            return 0

    print("用户空间: viking://~")
    print(f"  memories/   {count(MEMORIES)} 项")
    for sub in ("preferences", "entities", "events"):
        print(f"    {sub:<12} 目录内 {count(f'{MEMORIES}/{sub}')} 项")
    try:
        client.stat(f"{MEMORIES}/profile.md")
        print("    profile.md   已生成")
    except Exception:
        print("    profile.md   未生成")
    print(f"  sessions/   {count('viking://~/sessions')} 个会话")
    print(f"  resources/  {count('viking://~/resources')} 项")
    print(f"  skills/     {count('viking://~/skills')} 项")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 0

    client = ov()
    try:
        cmd = argv[0]
        if cmd == "tree":
            cmd_tree(client, argv[1] if len(argv) > 1 else "viking://")
        elif cmd == "ls":
            cmd_ls(client, argv[1] if len(argv) > 1 else "viking://~")
        elif cmd == "cat":
            if len(argv) < 2:
                print("用法: python viking_cli.py cat <uri>")
                return 2
            cmd_cat(client, argv[1])
        elif cmd == "find":
            if len(argv) < 2:
                print("用法: python viking_cli.py find <查询词> [target_uri]")
                return 2
            cmd_find(client, argv[1], argv[2] if len(argv) > 2 else MEMORIES)
        elif cmd == "sessions":
            cmd_sessions(client)
        elif cmd == "stats":
            cmd_stats(client)
        else:
            print(f"未知命令: {cmd}")
            print(__doc__)
            return 2
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
