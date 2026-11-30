# 六个场景：代码要点与实测记录

> 本文是 README 的深度页。每个场景只回答一个问题：**这件事该由哪一层负责。**
> 部署与密钥见 [deploy.md](deploy.md)。

---

## 场景 1｜多轮对话记得上下文

`s1_multi_turn.py`

```python
RunnableWithMessageHistory(
    chain,
    lambda sid: OpenVikingChatMessageHistory(session_id=sid, client=client),
    input_messages_key="question",
    history_messages_key="history",
)
```

`build_chain()` 每次调用都新建，进程内零缓存。第二轮仍答得出第一轮的 `Spring Boot + Redis`，因为 history 是从服务端读回来的。

默认 `commit_policy="never"`：只写消息，不归档、不抽记忆。**写消息 ≠ 写记忆**，这条分界线在这里体现得最干净。

---

## 场景 2｜会话变长 / 爆 context

`s2_context_overflow.py`

```python
# 关键：不开 working memory，commit 只搬原文、不生成概览
commit = session.commit(
    keep_recent_count=4,
    options={"enable_working_memory": True},
)
wait_task(client, commit.get("task_id"))

# 预算决定注入什么
ctx = session.get_session_context(token_budget=3000)
```

这一版的实际行为比文档描述更微妙，值得单独记：

```
budget= 200000 | 概览 2875 字符 | 原文 4 条 | active 193 tok | archive 2493 tok
budget=   4000 | 概览 2875 字符 | 原文 4 条 | active 193 tok | archive 2493 tok
budget=   3000 | 概览 2875 字符 | 原文 4 条 | active 193 tok | archive 2493 tok
budget=   1500 | 概览    0 字符 | 原文 4 条 | active 193 tok | archive    0 tok ← 概览被丢弃
```

三点结论：

1. **`enable_working_memory` 默认是 `false`。** 关着时 `commit` 只产出 `messages.jsonl` + `memory_diff.json`，不生成 `.overview.md`；`get_session_context` 于是退化成纯裁剪——压缩比很好看，开头的信息是真丢了。
2. **概览有体积，且是整体丢弃而非截断。** 12 轮对话的 working memory 实测 2875 字符 / 服务端计 2493 token；预算给 1500 时 `archiveTokens=0`、`droppedArchives=1`，它宁可只给最近 4 条原文。所以预算要 ≥ 概览体积。
3. **它不是等比压缩，是结构化重组。** 12 轮这个量级，概览（2493 tok）比原文（约 921 tok）还长。轮数越多、单轮越杂，相对收益才显出来；这就是它默认关闭的原因。

验收方式：拿 `token_budget=3000` 的上下文去问第 2、4 轮的口径（这两条已被归档），模型仍答出「不含税单价 × 用量 + 运费分摊」「返利按季度预估冲减单价，年末按实际调整回溯四季度」。

> `pre_archive_abstracts` 在 v0.5.6 里被固定成空数组（源码注释写明「保持 API 向下兼容」），不要再指望它返回各归档段的 L0 摘要；只有最新一段的 `latest_archive_overview` 可用。

---

## 场景 3｜跨会话记住偏好 / 事实

`s3_cross_session.py`

会话 A 说一遍偏好 → `commit()` → 服务端抽出 `memories/preferences/user/<主题>.md`；会话 B（新 session_id）先 `find` 再答。

脚本做的是**对照实验**：同一个问题问两次，一次不带记忆、一次带记忆，差异直接可见（金额量级、是否列表、结论位置）：

```
【无记忆】这批零件成本合计为 2,581,479 元。（还附了计算明细）
【有记忆】合计成本为 258.15 万元。
          A 件：123.46 万元 / B 件：89.01 万元 …
```

这一步证明的不是"能存"，而是"能召回并且照做"。存了但没 `find`，模型照样报错量级——这是最容易自我欺骗的地方。

---

## 场景 4｜让 agent 自己决定记什么

`s4_agent_decides.py`

```python
tools = create_openviking_tools(
    client=client,
    profile="agent",
    tool_names=["viking_find", "viking_store", "viking_read", "viking_browse"],
)
agent = create_react_agent(llm(temperature=0), tools, prompt=SYSTEM)
```

`viking_store` 是「把话追加到会话并 commit」，不是直接写记忆文件——提炼仍由服务端做。所以工具层很薄，语义判断集中在一处。

默认不给 `viking_forget`，要删除权得显式 `allow_forget=True`。写和删分开是刻意的。

脚本第三轮给的是一条「长期目标 + 当日排期」的混合信息（`今天先把 BOM 压到 10 秒，明天再优化汇率`），看模型能不能拆开：实测它存了「10 秒」这个约束、明确说「今天/明天的排期属于临时安排，没存」。这一步用来调 system prompt 里的判断策略——边界会晃，但不该用代码分支去兜。

---

## 场景 5｜自动提炼 + 去重合并

`s5_extract_merge.py`

三轮会话，用户连续改口：

```
PyCharm  →  换成 IntelliJ IDEA 了  →  两个都在用，别只记一个
```

每次 `commit` 后打印 `preferences/` 的文件数、文件名、内容，最后检查有没有留下互相矛盾的三条。实测三轮之后仍然只有 **1 个文件、3 条互不矛盾的句子**：

```
preferences/user/开发工具.md
- 编写 Java 的主力 IDE 已换成 IntelliJ IDEA。
- 编写 Python 的 IDE 是 PyCharm。
- 两个 IDE 同时在用，IntelliJ IDEA 与 PyCharm 并存，不要只记其中一个。
```

变更审计在归档目录的 `memory_diff.json`（`add` / `update` / `delete`）。第三轮的真实产出：

```json
{
  "operations": {
    "adds": [],
    "updates": [{
      "uri": "viking://user/<uid>/memories/preferences/user/开发工具.md",
      "before": "- 编写 Java 的主力 IDE 已换成 IntelliJ IDEA。\n- PyCharm 现在只用于编写 Python 代码。",
      "after":  "- 编写 Java 的主力 IDE 已换成 IntelliJ IDEA。\n- 编写 Python 的 IDE 是 PyCharm。\n- 两个 IDE 同时在用…"
    }],
    "deletes": []
  },
  "summary": { "total_adds": 0, "total_updates": 1, "total_deletes": 0 }
}
```

这份 diff 就是「为什么不用自己写合并逻辑」的最直接答案：它知道这次是**更新一条已有记忆**，而不是又加一条新偏好。

---

## 场景 6｜改 agent 自己的行为方式

`s6_soul_rewrite.py`

```python
identity = client.read("viking://~/memories/identity.md")
soul     = client.read("viking://~/memories/soul.md")
system   = identity + "\n\n" + soul
```

同一个问题问三遍：v1 极简工程师（约 120 字符）→ v2 啰嗦讲师（1000–1300 字符，约 9–10 倍）→ 回滚 v1（60–90 字符）。图本身不含任何人设，人格完全来自这两个文件。改文件即改行为，不重启、不发布。

因为是 `viking://~`（按 API Key 展开的用户空间），多租户天然隔离。

---

## 实测汇总

环境：OpenViking `v0.5.6`（Docker 单机，端口 1933）；embedding = SiliconFlow `BAAI/bge-m3`（1024 维，0.44s/次）；vlm = DeepSeek `deepseek-flash`（推理模型，单次 commit 后台任务 24–28s）。

| 场景 | 关键数字 | 结论 |
|---|---|---|
| 1 | `message_count=6`，跨对象读回 6 条 Human/AI 交替消息 | 换 chain、换 history 对象仍记得第一轮，因为读的是服务端 |
| 2 | 概览 2875 字符 / 2493 tok；`budget=1500` → `archiveTokens=0` | 预算小于概览体积时概览被整段丢弃，只剩最近 4 条原文 |
| 3 | 无记忆：`2,581,479 元`；有记忆：`258.15 万元` + 两位小数 + 结论前置 | 偏好确实跨 session 生效，且是语义改写而非原话照搬 |
| 4 | 3 轮分别调用 3 / 2 / 5 次工具；第 3 轮只存「10 秒」约束、过滤掉「明天」 | 判断权交给模型后，写不写由 prompt 策略决定，不靠代码分支 |
| 5 | 三轮改口后 `preferences/user/开发工具.md` 仍只有 1 个文件 | `memory_diff.json` 是 `update` 不是 `add`，before/after 可追溯 |
| 6 | v1 ≈ 120 字符 / v2 ≈ 1200 字符 / 回滚 ≈ 90 字符（9–10x） | 同一 prompt，行为完全由 `soul.md` 决定 |

全量运行 `python run_all.py` 退出码 0，六场景串跑耗时 4 分 17 秒。

---

## 踩过的 13 个坑

1. **root key 不能读数据。** 报 `ROOT API keys cannot access tenant-scoped data APIs`。必须 `admin_register_user` 建用户拿 `user_key`。
2. **vlm 没配 / key 错，`/ready` 照样绿。** 失败只出现在 `commit` 的异步任务里，表现为 `stats.failedArchives > 0`、摘要为空。排查先看 `client.get_task(task_id)`。
3. **`commit` 是两段式。** 返回时归档已落盘，摘要和记忆抽取还在后台。要马上检索到新记忆，必须 `wait_task`。
4. **`enable_working_memory` 默认 false。** 不开就只搬原文、不生成 `.overview.md`，`get_session_context` 退化成纯裁剪。想要「概览 + 最近原文」，commit 时必须 `options={"enable_working_memory": True}`。
5. **概览装不下会被整段丢弃**（`archiveTokens=0`、`droppedArchives=1`），不是截断后部分注入。`token_budget` 要大于概览自身的 token 数。
6. **`pre_archive_abstracts` 恒为空数组**（v0.5.6 源码里写死，注释是「保持 API 向下兼容」）。只有 `latest_archive_overview` 有内容。
7. **`get_session()` 只返回元数据，不含消息正文。** 想验证「消息真的存住了」，必须走 `OpenVikingChatMessageHistory(session_id).messages` 或 `get_session_context()`。
8. **偏好文件是两层目录**：`memories/preferences/user/<主题>.md`。只 `ls` 一层会看到 `user` 这个目录名，直接当文件读会报 `Directory URI is not readable as a file`。
9. **`write(mode="create")` 遇已存在返回 409。** 要先 `stat` 一下决定 create 还是 replace（见 `common.upsert`）。
10. **换 embedding 模型必须重建向量索引。** 同一批文本用 `bge-large-zh-v1.5` 和 `bge-m3` 生成的向量不在一个语义空间，混用会让相似度排序失真。
11. **旧写法 `viking://user/memories`（不带 uid）会被新版服务端拒绝。** 用 `viking://~/memories`。
12. **不要把 `memories/tools/`、`memories/skills/` 当记忆类型**，这两个 schema 已禁用；技能走独立的 `viking://~/skills/<name>/SKILL.md`。
13. **Windows 上 `docker -v` 要用 `C:/...` 而不是 `/c/...`**，否则容器里找不到 `ov.conf`，entrypoint 会一直打印 "ov.conf not found" 并返回 503。
