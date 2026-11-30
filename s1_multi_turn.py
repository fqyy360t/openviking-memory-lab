"""场景 1｜多轮对话记得上下文

痛点：Agent 默认只在进程内存里存 messages。进程一重启、换台机器、多副本部署，
上下文就没了；把 messages 塞进 Redis 又只有「原始消息」，没有可检索的结构。

OpenViking 的做法：会话本身就是一份落在服务端的上下文目录
（viking://user/<uid>/sessions/<sid>/），每轮消息实时写入，
下一次读回来的是一个普通的 LangChain BaseChatMessageHistory。

本脚本的核心演示点：
  两轮对话之间**故意重建** history 对象和 chain（模拟另起一个进程），
  第二轮模型仍然知道第一轮说过什么 —— 因为它不是从内存里读的。

运行：python s1_multi_turn.py
"""

from __future__ import annotations

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables.history import RunnableWithMessageHistory
from langchain_openviking import OpenVikingChatMessageHistory

from common import ensure_session, hr, llm, note, ov, step

SESSION_ID = "s1-multi-turn"


def build_chain(client):
    """每次调用都新建 —— 刻意不共享任何进程内状态。"""
    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "你是研发成本中心的助手。回答控制在两句话内；"
                "如果问题涉及之前提过的事，直接引用，不要反问。",
            ),
            MessagesPlaceholder("history"),
            ("human", "{question}"),
        ]
    )

    chain = prompt | llm() | StrOutputParser()

    return RunnableWithMessageHistory(
        chain,
        # 关键：history 不是内存字典，而是 OpenViking 的会话视图。
        # 默认 commit_policy="never" —— 只写消息、不做归档和记忆抽取，
        # 适合「纯对话记忆」这种场景。
        lambda session_id: OpenVikingChatMessageHistory(session_id=session_id, client=client),
        input_messages_key="question",
        history_messages_key="history",
    )


def ask(client, question: str) -> str:
    chain = build_chain(client)
    answer = chain.invoke(
        {"question": question},
        config={"configurable": {"session_id": SESSION_ID}},
    )
    print(f"\n用户: {question}")
    print(f"助手: {answer}")
    return answer


def main() -> None:
    client = ov()
    try:
        ensure_session(client, SESSION_ID)

        hr("场景 1｜多轮对话记得上下文")

        step("第 1 轮：抛出一个需要被记住的工程背景")
        ask(
            client,
            "我们在改 PMC 项目的材料成本核算模块，技术栈是 Spring Boot + MyBatis，"
            "防重提交用的是 Redis 分布式锁。先记一下，别复述。",
        )

        step("第 2 轮：新建 chain 和 history 对象（等价于换了个进程）再问")
        note("注意：build_chain() 每次都重新构造，进程内没有任何缓存")
        ask(client, "我刚才说防重提交用的是什么方案？")

        step("第 3 轮：再追问一层，验证多轮累积而不是只记最后一轮")
        ask(client, "那这个模块是哪个项目的？技术栈呢？")

        hr("落盘证据")
        info = client.get_session(SESSION_ID)
        note(
            "服务端会话元信息: "
            f"message_count={info.get('message_count')} "
            f"total_message_count={info.get('total_message_count')} "
            f"commit_count={info.get('commit_count')} "
            f"retention_mode={info.get('retention_mode')} "
            f"uri={info.get('uri')}"
        )

        # 关键验证：再新建一个 history 对象读回来。
        # 注意 get_session() 只返回元数据，不含消息正文，必须走 messages 视图。
        hist = OpenVikingChatMessageHistory(session_id=SESSION_ID, client=client)
        msgs = hist.messages
        note(f"跨对象读回 {len(msgs)} 条消息: {[type(m).__name__ for m in msgs]}")
        text = "\n".join(m.content or "" for m in msgs)
        note(f"消息正文总长度: {len(text)} 字符")
        note(f"包含 'Spring Boot' ? {'Spring Boot' in text}")
        note(f"包含 'PMC' ? {'PMC' in text}")
        note(f"包含 'Redis' ? {'Redis' in text}")

        hr("这个场景没有用到的能力")
        note("没有 commit，所以不会产生归档摘要、也不会写长期记忆。")
        note("下一场景 s2 就是把这个「不做」变成「按预算做」。")
    finally:
        client.close()


if __name__ == "__main__":
    main()
