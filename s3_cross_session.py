"""场景 3｜跨会话记住用户偏好 / 事实

痛点：会话是有边界的。今天的会话里说「以后金额一律用万元」，明天的会话
（新 session_id、新进程、甚至换台机器）默认什么都不记得。

OpenViking 的做法：commit 之后由服务端做**记忆抽取**，把会话里稳定的事实
和偏好提炼成结构化记忆文件，写进用户空间：

  viking://~/memories/profile.md          用户基本信息
  viking://~/memories/preferences/*.md    按主题组织的偏好
  viking://~/memories/entities/*.md       人物/项目/组织
  viking://~/memories/events/*.md         决策、里程碑

新会话只要先 find(viking://~/memories) 召回一次，就能带上这些偏好。

本脚本做对照实验：同一个问题，不带记忆问一次、带记忆问一次。

运行：python s3_cross_session.py
"""

from __future__ import annotations

from common import (
    MEMORIES,
    ensure_session,
    flatten_text,
    hr,
    jdump,
    llm,
    ls_names,
    note,
    ov,
    read_or,
    step,
    try_read,
    wait_task,
)

SESSION_A = "s3-session-a"
SESSION_B = "s3-session-b"  # 和 A 毫无关系的另一个会话

PREFERENCE_UTTERANCE = (
    "以后你帮我处理成本数据时，按这个来："
    "第一，金额统一用万元、保留两位小数；"
    "第二，不要用表格，用短句分点；"
    "第三，结论必须放在第一句。"
    "这条是长期要求，不是这一次。"
)

QUESTION = (
    "帮我汇总这批零件成本："
    "A 件 1,234,567 元，B 件 890,123 元，C 件 456,789 元。"
)


def recall(client, query: str) -> str:
    """从记忆空间召回相关片段，拼成一段可注入的文本。"""
    result = client.find(query=query, target_uri=MEMORIES, limit=5)
    blocks: list[str] = []
    for group in ("memories", "resources", "skills"):
        for item in result.get(group, []) or []:
            text = flatten_text(item).strip()
            if text:
                blocks.append(text)
    if not blocks:  # 结构变化时的兜底
        blocks.append(flatten_text(result))
    return "\n\n".join(b for b in blocks if b).strip()


def ask(question: str, memory_text: str = "") -> str:
    system = "你是研发成本中心的助手。"
    if memory_text:
        system += (
            "\n\n以下是关于这位用户的长期记忆，回答时必须遵守，"
            "不要复述这些记忆本身：\n" + memory_text
        )
    return llm().invoke([("system", system), ("human", question)]).content


def main() -> None:
    client = ov()
    try:
        hr("场景 3｜跨会话记住用户偏好 / 事实")

        # ---------------- 会话 A：把偏好说出来 ----------------
        step(f"会话 A（{SESSION_A}）：用户交代一条长期偏好")
        ensure_session(client, SESSION_A)
        sess_a = client.session(SESSION_A)
        sess_a.add_message(role="user", content=PREFERENCE_UTTERANCE)
        sess_a.add_message(
            role="assistant",
            content="记下了：万元两位小数、短句分点、结论先行。",
        )

        step("commit() 触发异步记忆抽取")
        commit = sess_a.commit()
        note(f"commit 返回: {jdump(commit, 600)}")
        task = wait_task(client, commit.get("task_id"))
        if task:
            note("抽取任务完成")

        # ---------------- 看看服务端写了什么 ----------------
        hr("用户记忆空间里多出来的东西")
        note(f"memories/ 顶层: {ls_names(client, MEMORIES)}")
        prefs = ls_names(client, f"{MEMORIES}/preferences")
        note(f"memories/preferences/: {prefs}")

        profile = read_or(client, f"{MEMORIES}/profile.md", "")
        if profile.strip():
            note(f"profile.md（前 300 字）:\n{profile[:300]}")

        for name in prefs[:3]:
            body = try_read(
                client,
                f"{MEMORIES}/preferences/{name}",
                f"{MEMORIES}/preferences/{name}.md",
            )
            if body.strip():
                note(f"--- {name} ---\n{body[:400]}")

        # ---------------- 会话 B：换一个会话，看能不能用上 ----------------
        hr("会话 B：一个全新的会话")
        ensure_session(client, SESSION_B)
        note("这个会话里没有任何关于格式要求的历史消息")

        step("对照组：不带记忆直接问")
        baseline = ask(QUESTION)
        print(f"\n【无记忆】\n{baseline}")

        step("实验组：先 find(viking://~/memories) 召回，再问")
        memory_text = recall(client, "用户对成本数据/金额呈现格式的偏好")
        note(f"召回文本长度: {len(memory_text)} 字符")
        if memory_text:
            note(f"召回内容（前 400 字）:\n{memory_text[:400]}")
        with_memory = ask(QUESTION, memory_text)
        print(f"\n【有记忆】\n{with_memory}")

        hr("怎么判断成功")
        note("有记忆那一版应该：金额出现在「万元」量级、两位小数、第一句给结论。")
        note("无记忆那一版通常直接报原始元数，或者自动列表格。")
        note("注意：偏好是服务端 LLM 提炼的，措辞会和你原话不同 —— 这是正常的抽象。")
    finally:
        client.close()


if __name__ == "__main__":
    main()
