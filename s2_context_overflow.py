"""场景 2｜会话变长、爆 context

痛点：聊到第 30 轮，全量 messages 早就超过模型窗口；粗暴截断又会丢掉
开头那些「说了但没再提」的关键约束（比如「金额一律不含税」）。

OpenViking 的做法是两段式：
  1) commit(keep_recent_count=N, enable_working_memory=True)
     —— 把前面的消息切进 archive_001/messages.jsonl（原文不丢），
        同时由服务端 vlm 生成 .overview.md（Working Memory 七段式结构概览）。
  2) get_session_context(token_budget=X)
     —— 按预算组装：如果概览装得下，就是「概览 + 最近 N 条原文」；
        装不下就整体丢弃概览，只给最近原文。

本脚本演示的重点不是「压缩率有多高」，而是一个容易踩错的真实行为：
  * working memory 默认是关的（effective_enable_working_memory=false），
    关着的时候 commit 只搬原文、不生成概览，get_session_context 退化成纯裁剪；
  * 开了之后概览也有体积（本项目实测 2153 token），预算给小了会被整段丢掉。

运行：python s2_context_overflow.py


严格来说，这个文件里没有定义「类」，而是一个演示脚本（场景 3）。它做的事可以高度概括为：

用对照实验验证 OpenViking 的跨会话记忆能力。

具体流程：

写入偏好：在会话 A 中，用户陈述一条长期要求（金额用万元、保留两位小数、短句分点、结论先行），然后 commit() 触发服务端异步抽取结构化记忆，并等待任务完成。
检查记忆产物：列出 viking://~/memories 下的 profile.md、preferences/ 等文件，确认服务端确实把偏好落盘了。
跨会话验证：换到一个全新的会话 B，用同一个成本汇总问题问两次——一次不带记忆，一次先 find() 召回偏好再问。
预期结论：带记忆的回答会遵守格式要求，不带记忆的回答通常直接报原始元数或自动列表格，从而证明记忆可以跨会话生效。
一句话总结：在会话 A 埋入偏好 → 服务端抽取并持久化 → 会话 B 召回并注入 → 对比有无记忆的回答差异。

"""

from __future__ import annotations

from common import (
    ensure_session,
    flatten_text,
    hr,
    jdump,
    llm,
    note,
    ov,
    rough_tokens,
    step,
    wait_task,
)

SESSION_ID = "s2-overflow"

# 关键：commit 默认 enable_working_memory=False。
# 关着时只把原文切进 archive（messages.jsonl），**不生成 .overview.md**，
# 于是 get_session_context 只能给你「最近 N 条原文」——压缩比很好看，但开头的信息真丢了。
COMMIT_OPTIONS = {"enable_working_memory": True}

# 12 轮，每轮都在往上下文里堆细节，模拟真实的长时间技术对话。
TURNS: list[tuple[str, str]] = [
    ("PMC 项目的材料成本核算模块要重构，先帮我把现状理一下。",
     "现状：单一 BOM 展开、按整车厂口径汇总、手工维护汇率表；单价与用量耦合在同一张表里，改一个零件要连带重算。"),
    ("单价的口径现在是怎么算的？",
     "当前是不含税单价 × 用量 + 运费分摊。运费按重量占比分摊到零件，月末再按实际运费回冲差额。"),
    ("汇率怎么处理？",
     "汇率表按月初中间价固化，月内不再变动；跨月未结算的订单用下单月汇率，差异记入汇兑损益科目。"),
    ("供应商返利怎么进成本？",
     "返利按季度预估，用预计返利率直接冲减单价，年末按实际返利做一次调整，调整额回溯到四个季度。"),
    ("模具费呢？",
     "模具费单独建资产卡片，按预计产量分摊到单件；产量不达预期时会产生分摊差异，需要单独挂账。"),
    ("废品率怎么考虑？",
     "废品率按工序设置，用良品率倒数放大用量。当前是三段工序各自设一个固定值，没有和实际质量数据联动。"),
    ("包装和物流成本放在哪一层？",
     "包装计入直接材料，厂内物流计入制造费用，厂外物流单独走运费分摊。这个拆法财务和工艺两边一直有分歧。"),
    ("多工厂的情况下成本怎么合并？",
     "各工厂独立核算，集团层做成本还原；同一零件在不同工厂的单价不强制拉平，但要在报表里标注差异原因。"),
    ("为什么不用标准成本法？",
     "试过，标准成本法的差异分析维度太粗，材料价差和量差混在一起，定位不到具体零件，业务方不接受。"),
    ("那现在性能瓶颈在哪？",
     "BOM 展开是递归查库，一个整车两万多个节点，冷启动要 40 秒；批量核算时数据库连接池被打满。"),
    ("有做过缓存吗？",
     "做过零件单价的一级缓存，但失效策略是定时全刷，改价后要等 15 分钟才生效，业务方抱怨很多。"),
    ("好，先按这些信息给我一版重构方案要点。",
     "要点：BOM 展开改为预计算 + 增量更新；单价拆成「价」和「量」两张表；汇率、返利、模具费各自独立为调整项；缓存改事件驱动失效。"),
]


def main() -> None:
    client = ov()
    try:
        ensure_session(client, SESSION_ID)
        session = client.session(SESSION_ID)

        hr("场景 2｜会话变长、爆 context")

        step(f"灌入 {len(TURNS)} 轮对话（每轮 user + assistant）")
        for user_msg, ai_msg in TURNS:
            session.add_message(role="user", content=user_msg)
            session.add_message(role="assistant", content=ai_msg)

        # 压缩前：给一个大预算，等于拿全量
        full_ctx = session.get_session_context(token_budget=200_000)
        full_text = flatten_text(full_ctx)
        full_tokens = rough_tokens(full_text)
        note(f"压缩前：上下文字面 {len(full_text)} 字符 ≈ {full_tokens} tokens")

        step("commit(keep_recent_count=4, enable_working_memory=True)")
        commit = session.commit(keep_recent_count=4, options=COMMIT_OPTIONS)
        note(f"commit 返回: {jdump(commit, 600)}")

        archive_uri = commit.get("archive_uri")
        task = wait_task(client, commit.get("task_id"))
        if task:
            note(f"后台任务完成，用时 {task.get('processing_seconds', 0):.1f}s")

        # ------------------------------------------------------------------ #
        # 同一份归档，四个预算档：观察「概览装不下就被整体丢弃」的阈值行为
        # ------------------------------------------------------------------ #
        hr("预算决定注入什么（同一份归档，四档对比）")
        probe = "金额和单价统一按什么口径算？返利怎么进成本？"
        kept_text = ""

        for budget in (200_000, 4_000, 3_000, 1_500):
            ctx = session.get_session_context(token_budget=budget)
            overview = ctx.get("latest_archive_overview") or ""
            stats = ctx.get("stats") or {}
            msgs = ctx.get("messages") or []
            mark = "← 概览被丢弃" if not overview else ""
            note(
                f"budget={budget:>7} | 概览 {len(overview):>4} 字符 | 原文 {len(msgs):>2} 条 | "
                f"active {stats.get('activeTokens')} tok | archive {stats.get('archiveTokens')} tok {mark}"
            )
            if budget == 3_000:
                kept_text = flatten_text(ctx)

        overview_tokens = None
        ctx_probe = session.get_session_context(token_budget=200_000)
        overview_text = ctx_probe.get("latest_archive_overview") or ""
        if overview_text:
            overview_tokens = (ctx_probe.get("stats") or {}).get("archiveTokens")

        hr("量化对比")
        note(f"12 轮原文：{full_tokens} tokens（我这里的粗估，服务端口径略高）")
        if overview_tokens:
            note(f"Working Memory 概览：{len(overview_text)} 字符 / 服务端计 {overview_tokens} tokens")
            note("注意：12 轮这个量级，概览比原文还长 —— 它不是等比压缩，是「结构化重组」。")
            note("轮数越多、单轮信息越杂，概览的相对收益才越明显；这也是它默认关闭的原因。")

        if archive_uri:
            hr("归档产物")
            note(f"归档目录: {archive_uri}")
            try:
                note(f"L0 摘要（前 300 字）:\n{client.abstract(archive_uri)[:300]}")
            except Exception as exc:
                note(f"读取 L0 摘要失败: {exc}")
            try:
                note(f"L1 概览（前 500 字）:\n{client.overview(archive_uri)[:500]}")
            except Exception as exc:
                note(f"读取 L1 概览失败: {exc}")

        # ------------------------------------------------------------------ #
        # 真正的验收：预算 3000 时，模型还能答出第 2/4 轮的口径吗
        # ------------------------------------------------------------------ #
        hr("预算 3000 时，还能答出开头的信息吗")
        answer = (
            llm()
            .invoke(
                [
                    ("system", "只根据下面的上下文回答，不要编造。上下文没有就说不知道。"),
                    ("human", f"【上下文】\n{kept_text}\n\n【问题】{probe}"),
                ]
            )
            .content
        )
        print(f"\n用户: {probe}")
        print(f"助手: {answer}")

        hr("要点")
        note("归档不是删除：原文在 archive_uri/messages.jsonl 里完整保留，随时能检索回来。")
        note("get_session_context(token_budget=N) 才是给模型的入口，输出量有界。")
        note("working memory 默认关闭；不开就只有纯裁剪，开小了概览又会被整段丢弃。")
        note("概览由服务端 vlm 生成，所以 ov.conf 里必须配一个能跑的模型。")
    finally:
        client.close()


if __name__ == "__main__":
    main()
