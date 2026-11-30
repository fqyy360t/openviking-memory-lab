"""场景 5｜自动从对话里提炼 + 去重合并

痛点：用户是会说错话、会改主意的。如果每句话都直接追加成一条记忆，
三轮之后你的偏好库里就有三条互相矛盾的事实，模型只能靠运气挑一条。

OpenViking 的做法：commit 之后跑 ExtractLoop —— 先抽取「候选更新操作」，
再由 MemoryUpdater 校验并**合并到已有记忆**上 ，产出的是
add / update / delete 三种操作，而不是无条件 append。
变更审计写在归档目录的 memory_diff.json 里。

本脚本让用户连续改口三次，看最终记忆是「一条最新的」还是「三条打架的」。

运行：python s5_extract_merge.py
"""

from __future__ import annotations

from common import (
    MEMORIES,
    ensure_session,
    hr,
    jdump,
    ls_names,
    note,
    ov,
    step,
    try_read,
    wait_task,
)

ROUNDS = [
    (
        "s5-round-1",
        "我平时主要用 PyCharm 写 Java，习惯了。",
        "好的，Java 开发用 PyCharm，记下了。",
    ),
    (
        "s5-round-2",
        "更正一下：Java 我主力已经换成 IntelliJ IDEA 了，PyCharm 现在只用来写 Python。",
        "明白了，改成 Java 用 IntelliJ IDEA，PyCharm 只负责 Python。",
    ),
    (
        "s5-round-3",
        "再确认一遍，别再搞错：Java 用 IntelliJ IDEA，Python 用 PyCharm，两个都在用，不要只记一个。",
        "确认：Java → IntelliJ IDEA，Python → PyCharm，两者并存。",
    ),
]


def show_diff(client, session_id: str, commit: dict) -> None:
    """把这次 commit 产生的记忆变更打出来。"""
    archive = (commit.get("archive_uri") or "").rstrip("/")
    if archive:
        body = try_read(client, f"{archive}/memory_diff.json")
        if body.strip():
            note(f"memory_diff.json:\n{body[:900]}")
            return
        archive_id = archive.rsplit("/", 1)[-1]
        try:
            detail = client.get_session_archive(session_id, archive_id)
            note(f"归档详情（含变更记录）:\n{jdump(detail, 900)}")
            return
        except Exception:
            pass
    note("本版服务端没有暴露 memory_diff，跳过审计日志（不影响合并行为）")


def dump_preferences(client) -> dict[str, str]:
    """把 preferences 下所有偏好文件读出来。

    实际目录是两层的：memories/preferences/user/<主题>.md
    （preferences 是记忆类型，user 是作用域）。只扫一层会什么都读不到。
    """
    base = f"{MEMORIES}/preferences"
    out: dict[str, str] = {}

    for top in ls_names(client, base):
        if top.startswith("."):
            continue
        uri = f"{base}/{top}"
        # 先当文件读；读不了说明是目录，再往里走一层
        body = try_read(client, uri, f"{uri}.md")
        if body.strip():
            out[top] = body
            continue
        for name in ls_names(client, uri):
            if name.startswith("."):
                continue
            sub = f"{uri}/{name}"
            out[f"{top}/{name}"] = try_read(client, sub, f"{sub}.md")

    return out


def main() -> None:
    client = ov()
    try:
        hr("场景 5｜自动提炼 + 去重合并")

        for idx, (sid, user_msg, ai_msg) in enumerate(ROUNDS, start=1):
            step(f"第 {idx} 次会话（{sid}）：用户「更正」了上一轮的说法")
            ensure_session(client, sid)
            sess = client.session(sid)
            sess.add_message(role="user", content=user_msg)
            sess.add_message(role="assistant", content=ai_msg)

            commit = sess.commit()
            wait_task(client, commit.get("task_id"))

            print(f"\n用户: {user_msg}")
            show_diff(client, sid, commit)

            prefs = dump_preferences(client)
            note(f"此刻 preferences/ 下共 {len(prefs)} 个文件: {list(prefs)}")
            for name, body in prefs.items():
                first_line = " / ".join(
                    line.strip() for line in body.splitlines() if line.strip()
                )[:220]
                note(f"  · {name}: {first_line}")

        hr("最终状态：检查有没有留下互相矛盾的重复条目")
        prefs = dump_preferences(client)
        blob = "\n".join(prefs.values())
        note(f"偏好文件数: {len(prefs)}")
        note(f"提到 PyCharm 的次数: {blob.count('PyCharm')}")
        note(f"提到 IntelliJ 的次数: {blob.count('IntelliJ')}")
        note("期望：IntelliJ 与 PyCharm 各归其位，而不是三条互相打架的记录")

        print("\n--- 最终偏好全文 ---")
        for name, body in prefs.items():
            print(f"\n### {name}\n{body.strip()[:800]}")

        hr("为什么这件事值得交给数据库而不是自己写代码")
        note("1. 抽取要判断「这句是偏好还是临时状态」，这是语义判断，规则写不完。")
        note("2. 合并要判断「新事实是否覆盖旧事实」，还要处理部分覆盖（Java 变了、Python 没变）。")
        note("3. 每次合并要留 diff，出问题能回溯是谁在哪一轮改的。")
        note("自己实现这三件事，等于重写一个带 LLM 的 CRUD merge 引擎。")
    finally:
        client.close()


if __name__ == "__main__":
    main()
