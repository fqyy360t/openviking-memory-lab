"""场景 6｜想改 agent 自己的行为方式

痛点：agent 的人设和原则通常硬编码在 system prompt 里。想换一种说话方式、
换一套边界，就得改代码、走发布流程；多租户场景下更麻烦，每个客户一套 prompt
只能靠配置表拼字符串。

OpenViking 把这件事变成**数据**：内置两种记忆类型专门描述 agent 自身

  viking://~/memories/identity.md   名字、形象、气质、自我介绍
  viking://~/memories/soul.md       核心原则、边界、风格、连续性

运行时读出来拼进 system prompt 即可。改文件 = 改行为，不用重启、不用发布。

本脚本用同一个问题问三遍：
  v1 极简工程师 → v2 啰嗦讲师 → 回滚到 v1
对比回答长度和结构，证明行为确实由这两个文件驱动。

运行：python s6_soul_rewrite.py
"""

from __future__ import annotations

from langgraph.graph import END, START, MessagesState, StateGraph

from common import MEMORIES, hr, llm, note, ov, step, try_read, upsert

SOUL_URI = f"{MEMORIES}/soul.md"
IDENTITY_URI = f"{MEMORIES}/identity.md"

IDENTITY = """# 身份

- 名字：小a
- 形态：研发成本中心的核算内核
- 气质：冷静、精确、不寒暄
- 自我介绍：我是小核，负责材料成本口径与核算逻辑。
"""

SOUL_V1 = """# 核心原则

1. 只给结论和必要数据，不做铺垫。
2. 回答不超过三行。
3. 不举例，不解释推导过程。
4. 不确定的数据直接说「查不到」，不要估算。
"""

SOUL_V2 = """# 核心原则

1. 你是带教老师，带新人理解成本核算。
2. 每个回答必须分三段，用「结论 / 原理 / 例子」三个小标题。
3. 「原理」要讲清为什么这么做，可以展开 3-5 句。
4. 「例子」必须给一个具体的零件或车型场景。
5. 语气亲切，宁可多说，不要漏。
"""

QUESTION = "BOM 展开为什么慢？怎么优化？"


def build_agent(client):
    """每次运行前从 OpenViking 读人格文件 —— 图本身不含任何人设。"""
    identity = try_read(client, IDENTITY_URI)
    soul = try_read(client, SOUL_URI)
    system = "\n\n".join(part for part in (identity, soul) if part.strip())
    if not system.strip():
        system = "你是一个助手。"

    def respond(state: MessagesState):
        messages = [("system", system)] + state["messages"]
        return {"messages": [llm(temperature=0.5).invoke(messages)]}

    graph = StateGraph(MessagesState)
    graph.add_node("respond", respond)
    graph.add_edge(START, "respond")
    graph.add_edge("respond", END)
    return graph.compile()


def run(client, label: str) -> str:
    app = build_agent(client)
    result = app.invoke({"messages": [("user", QUESTION)]})
    answer = result["messages"][-1].content
    print(f"\n【{label}】\n{answer}")
    note(f"回答长度: {len(answer)} 字符")
    return answer


def main() -> None:
    client = ov()
    try:
        hr("场景 6｜改 agent 自己的行为方式")

        step("写入 v1：极简工程师人格")
        note(f"identity.md -> {upsert(client, IDENTITY_URI, IDENTITY)}")
        note(f"soul.md     -> {upsert(client, SOUL_URI, SOUL_V1)}")

        a1 = run(client, "v1 极简工程师")

        step("改 soul.md 为 v2：啰嗦讲师人格（只改数据，不改代码）")
        note(f"soul.md     -> {upsert(client, SOUL_URI, SOUL_V2)}")

        a2 = run(client, "v2 啰嗦讲师")

        step("回滚：把 v1 写回去，验证行为可逆")
        note(f"soul.md     -> {upsert(client, SOUL_URI, SOUL_V1)}")
        a3 = run(client, "回滚后的 v1")

        hr("量化")
        note(f"v1 长度 {len(a1)} 字符 / v2 长度 {len(a2)} 字符 / 回滚后 {len(a3)} 字符")
        if a1:
            note(f"v2 / v1 长度比 = {len(a2) / len(a1):.1f}x")

        hr("为什么放在这里而不是配置文件")
        note("1. 它和「用户是谁」在同一套 URI 空间里，可以一起检索、一起做权限。")
        note("2. 多租户天然隔离：viking://~ 按 API Key 展开成不同 user 目录。")
        note("3. 可以带版本：每次 write 都会刷新语义与向量，历史内容可按需回溯。")
        note("4. 可以由 agent 自己改自己 —— 把 write 权限开给它，就是自进化。")
    finally:
        client.close()


if __name__ == "__main__":
    main()
