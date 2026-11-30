import create_agent

"""场景 4｜让 agent 自己决定记什么

痛点：如果记忆写入只由代码里几个 if 决定，agent 就没法自己判断
「这句话值不值得记」。写死在业务逻辑里，规则会越堆越多。

OpenViking 的做法：把记忆当成**工具**交给模型。
create_openviking_tools() 会生成一组 viking_* 工具，和普通 LangChain tool
完全一样挂在 LangGraph agent 上，由模型自己决定什么时候调。

viking_find     语义检索（查记忆/资源）
viking_store    把「值得记的话」追加到会话并提交（写操作）
viking_read     读某个 URI 的全文 / 摘要 / 概览
viking_browse   列目录、按 glob 找文件
viking_grep     在指定 URI 内做文本匹配

注意权限设计：默认不给你 viking_forget，需要显式 allow_forget=True 才有删除权。
写和删分开，是刻意的。

运行：python s4_agent_decides.py
"""

from __future__ import annotations

import json

from langchain_openviking import create_openviking_tools
from langgraph.prebuilt import create_react_agent

from common import MEMORIES, ensure_session, hr, jdump, llm, ls_names, note, ov, step, wait_task

SESSION_ID = "s4-agent-decides"

SYSTEM = f"""你是研发项目助理，接入了 OpenViking 长期记忆。

判断规则（自己执行，不要问用户「要不要记」）：
1. 用户透露了稳定的、以后还会用到的事实 —— 项目代号、负责人、截止日期、
   口径约定、系统约束 —— 调用 viking_store 存下来，然后正常回答。
2. 一次性信息（今天的天气、临时的数字、"这次就这样"）不要存。
3. 回答前如果涉及以前提过的人和事，先用 viking_find 查一遍，别装作记得。

调用 viking_store 时必须带上 session_id="{SESSION_ID}"。
存进去的内容要写成一句独立、可脱离上下文理解的事实。
"""


def collect_tool_calls(messages) -> list[str]:
    calls: list[str] = []
    for msg in messages:
        for call in getattr(msg, "tool_calls", None) or []:
            calls.append(f"{call.get('name')}({json.dumps(call.get('args', {}), ensure_ascii=False)})")
    return calls


def main() -> None:
    client = ov()
    try:
        ensure_session(client, SESSION_ID)

        hr("场景 4｜让 agent 自己决定记什么")

        tools = create_openviking_tools(
            client=client,
            auto_initialize=False,
            profile="agent",
            tool_names=["viking_find", "viking_store", "viking_read", "viking_browse"],
        )
        note(f"挂给 agent 的工具: {[t.name for t in tools]}")

        agent = create_agent(llm(temperature=0), tools, prompt=SYSTEM)

        # ---------- 第 1 轮：抛一条值得记的事实 ----------
        step("第 1 轮：用户顺口透露了一个截止日期和负责人")
        q1 = "PMC 二期的验收改到 12 月 18 号了，负责人是陈工。这周先把材料成本那部分收尾。"
        r1 = agent.invoke({"messages": [("user", q1)]}, config={"recursion_limit": 30})
        print(f"\n用户: {q1}")
        print(f"助手: {r1['messages'][-1].content}")
        calls1 = collect_tool_calls(r1["messages"])
        note(f"本轮工具调用: {calls1 or '（没有调用工具）'}")

        # viking_store 默认 commit=True，提交后服务端会把摘要与记忆抽取排进队列。
        # 这里只是为了让下一次 ls 能看到结果，生产环境不需要阻塞。
        try:
            client.wait_processed(timeout=120)
        except Exception as exc:
            note(f"等待处理队列失败（不影响后续演示）: {exc}")

        hr("服务端多出来的记忆")
        note(f"memories/ 顶层: {ls_names(client, MEMORIES)}")
        note(f"memories/entities/: {ls_names(client, f'{MEMORIES}/entities')}")
        note(f"memories/events/: {ls_names(client, f'{MEMORIES}/events')}")

        # ---------- 第 2 轮：问一件它没被告知的事 ----------
        step("第 2 轮：问一件事，看它会不会先查再答")
        q2 = "PMC 二期现在是谁在盯？什么时候要交？"
        r2 = agent.invoke({"messages": [("user", q2)]}, config={"recursion_limit": 30})
        print(f"\n用户: {q2}")
        print(f"助手: {r2['messages'][-1].content}")
        calls2 = collect_tool_calls(r2["messages"])
        note(f"本轮工具调用: {calls2 or '（没有调用工具）'}")

        # ---------- 第 3 轮：混合信息，看它能不能拆 ----------
        step("第 3 轮：给一条「长期目标 + 当日排期」混合的信息，看它怎么拆")
        q3 = "今天先把 BOM 展开那个递归查询压到 10 秒以内，明天再优化汇率那块。"
        r3 = agent.invoke({"messages": [("user", q3)]}, config={"recursion_limit": 30})
        print(f"\n用户: {q3}")
        print(f"助手: {r3['messages'][-1].content}")
        calls3 = collect_tool_calls(r3["messages"])
        note(f"本轮工具调用: {calls3 or '（没有调用工具）'}")

        stored = " ".join(c for c in calls3 if c.startswith("viking_store"))
        leaked = [w for w in ("明天", "今天先", "今天再") if w in stored]
        if stored and not leaked:
            note("判定：只存了「10 秒」这个长期性能约束，排期被它自己过滤掉了 —— 想要的行为。")
        elif stored and leaked:
            note(f"判定：把排期也一起存了（命中 {leaked}）—— 想只存目标，得收紧 system prompt。")
        else:
            note("判定：整句都没存 —— 保守没错，但丢掉了「10 秒」这条长期约束。")
        note("这条边界不靠代码分支保证，靠 prompt 约束 + 模型判断，所以会有波动。")

        hr("要点")
        note("agent 并没有直接写 memories/*.md，它写的是「会话消息 + commit」，")
        note("再由服务端 ExtractLoop 提炼成记忆。所以工具层简单，语义层在服务端。")
        note("如果模型判断失误（该记不记 / 不该记乱记），改的是 system prompt 的策略，")
        note("不是加代码分支 —— 这是把判断权交出去以后的正确调优位置。")
    finally:
        client.close()


if __name__ == "__main__":
    main()
