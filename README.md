# OpenViking 记忆实验室

[![全景架构图：应用层经 SDK 访问 OpenViking 服务端，会话原文、归档概览、长期记忆三块存储共用一套向量索引](overview.png)](docs/scenarios.md)

**用 Docker 跑一个 OpenViking，把「Agent 该怎么记事」拆成六个可运行的脚本。**
每个脚本只回答一件事：这段记忆该由哪一层负责。

[场景与代码要点](docs/scenarios.md) · [部署与密钥](docs/deploy.md) · [怎么跑](#怎么跑) · [验证结果](#验证结果)

---

## 从哪里开始阅读

| 你的目的 | 建议路线 |
|---|---|
| 判断这个库适不适合我 | [这是什么问题](#这是什么问题) → [验证结果](#验证结果) → [边界](#边界) |
| 在本机跑起来 | [怎么跑](#怎么跑) → [常见问题](#常见问题) |
| 看六个场景各自怎么写 | [场景与代码要点](docs/scenarios.md) |
| 部署、换模型、换 embedding | [部署与密钥](docs/deploy.md) |

## 这是什么问题

Agent 的记忆常被当成一件事，其实它是四个独立决定：**存什么、什么时候存、存在哪、怎么取回来**。四件事混着写，代码很快变成一坨 if-else，半年后没人说得清一条偏好是哪次对话改的。

| 你实际遇到的 | 这里怎么处理 |
|---|---|
| 换个进程或重启，前面聊的全忘了 | 会话托管在服务端，换对象读回的是同一份 |
| 聊到三十轮开始报 context 超限 | 前 N 条切归档，按 token 预算重组上下文 |
| 每次都重复交代"金额用万元" | commit 后抽取成偏好文件，新会话检索召回 |
| 改口三次，记忆里留下三条矛盾的话 | 服务端按 diff 合并成 update，不是 add |

## 功能是什么

- **多轮对话不丢上下文**：换 chain 对象、换进程，上一轮提的技术栈照样想得起来。
- **长对话不炸窗口**：20 条压成一份概览加最近 4 条原文，被归档轮次的参数仍能答对。
- **跨会话记得偏好**：这次说"金额用万元、两位小数"，下次开新会话它自己照做。
- **agent 自己决定记什么**：给它存储工具，它留下"查询压到 10 秒"，过滤掉"今天/明天"的排期。
- **改口自动合并**：连说三次换 IDE，最后仍是一个文件、三句互不矛盾的话。
- **改文件即改人格**：同一个 prompt，只换 `soul.md`，回答长度差 9–10 倍。

## 三个核心设计

### 1. 应用层不碰向量

embedding、摘要、抽取、合并全部配在服务端 `ov.conf`，应用侧只有 `find / write / read / commit` 四个动作（[common.py](common.py)）。**我们没有做应用侧的向量管理**，也没有把抽取 prompt 暴露成可调参数——它是黑盒，换来配置一处、六个场景共用。

### 2. 写消息和写记忆是两件事

`add_message` 只把话记进会话，`commit` 才触发摘要与长期记忆抽取，默认 `commit_policy="never"`（[s1](s1_multi_turn.py) / [s4](s4_agent_decides.py)）。**我们没有做"每轮自动沉淀"**，那是场景 4 里由模型显式打开的行为，不是默认路径。

### 3. 记忆是文件，不是表

`viking://~/memories/preferences/user/*.md` 有目录、有 URI、有 ACL、有版本 diff（[细节](docs/scenarios.md)）。**我们没有做 SQL 查询层，也没有事务**——换来每条记忆可读、可 diff、可回滚。

## 怎么跑

```bash
cp ov.conf.template data/ov.conf && cp .env.example .env   # 填 LLM 与 embedding 凭据
docker compose up -d && python bootstrap.py                 # 起服务端，建数据用户
pip install -r requirements.txt && python run_all.py        # 跑完六个场景
```

`ov.conf` 里 `embedding` 与 `vlm` 两项都必需。缺 `vlm` 时 `/ready` 仍然通过，但 `commit` 的后台任务会 401，细节见 [部署与密钥](docs/deploy.md)。跑完用 `python viking_cli.py tree viking://~/memories` 可以直接读落盘的记忆文件。

## 验证结果

环境：OpenViking `v0.5.6`，Docker 单机，Windows 11；embedding 用 SiliconFlow `BAAI/bge-m3`（1024 维）；vlm 用 DeepSeek `deepseek-flash`。

| 结果 | 口径与分母 | 来源 |
|---|---|---|
| 12 轮对话 → 概览 2875 字符 / 2493 tok | 单会话 12 条消息，归档前原文约 921 tok | [场景 2](docs/scenarios.md#场景-2会话变长--爆-context) |
| 金额从 `2,581,479 元` 变为 `258.15 万元` | 同一问题问两次，唯一变量是有无召回 | [场景 3](docs/scenarios.md#场景-3跨会话记住偏好--事实) |
| 3 轮改口 → 1 个文件、1 次 update、0 次 add | `memory_diff.json` 的 `summary` 字段 | [场景 5](docs/scenarios.md#场景-5自动提炼--去重合并) |
| 回答长度 120 → 1200 → 90 字符 | 同一 prompt 三次，仅替换 `soul.md` | [场景 6](docs/scenarios.md#场景-6改-agent-自己的行为方式) |
| 全量串跑 4 分 17 秒，退出码 0 | 6 个场景，每个独立子进程，本机 Docker Desktop | [run_all.py](run_all.py) |

| 项 | 状态 | 证据 |
|---|---|---|
| 六场景主链路 | `完整验收` | `python run_all.py` 退出码 0 |
| 记忆查看命令行 | `局部实测` | 本机跑通 stats / tree / find |
| 多租户隔离 | `代码已有` | 依赖 `viking://~` 按 key 展开，未做越权测试 |
| 生产级鉴权加固 | `未见实现` | 单机 dev root key，无 TLS |

## 边界

- **没做的**：并发压测、多用户配额、TLS、备份恢复。这是单机实验环境，不是可直接上生产的部署方案。
- **没验证的**：只在 Windows 11 + Docker Desktop 跑过；Linux 宿主机、k8s、Swarm 均未测。
- **会崩的**：`vlm` 的 key 失效时 `/ready` 仍是绿的，但每次 `commit` 的后台任务全部 401，表现为记忆永远为空且没有明显报错。
- **会静默丢信息的**：`token_budget` 小于概览体积时，概览被整段丢弃（`droppedArchives=1`），不报错、不截断，只给最近几条原文。
- **换 embedding 不清索引**：两套向量空间混用，检索仍返回结果但排序失真，比直接报错更难发现。

## 仓库结构

```
openviking-memory-lab/
├── overview.svg/.png      第一屏全景图（源文件 + README 引用的 PNG）
├── docker-compose.yml     OpenViking 服务端，端口 1933
├── ov.conf.template       服务端配置模板 → 复制成 data/ov.conf
├── .env.example           环境变量模板 → 复制成 .env
├── bootstrap.py           建数据用户并把 key 写回 .env（幂等）
├── common.py              连接 / LLM / 等后台任务 / 读写文件
├── s1..s6_*.py            六个场景，各一个可独立运行的脚本
├── run_all.py             顺序跑 / 指定跑 / --reset
├── viking_cli.py          查看库里的记忆与会话
└── docs/                  深度页：部署与密钥 / 场景代码要点
```

## 常见问题

| 现象 | 检查顺序 |
|---|---|
| `commit` 成功但检索不到新记忆 | 看返回的 `task_id` → 它是两段式，摘要还在后台，需要 `wait_task` |
| `/ready` 绿，但一条记忆都没有 | 看 `stats.failedArchives` → 再查 `ov.conf` 的 `vlm` key 是否有效 |
| `PERMISSION_DENIED: ROOT API keys cannot access...` | 用的是 root key，换成 `bootstrap.py` 写回 `.env` 的 user key |
| 概览生成了，上下文里却没有 | 看 `stats.droppedArchives` → `token_budget` 小于概览 token 数 |
| 读 `preferences/xxx` 报 `Directory URI` | 偏好是两层目录，要读 `preferences/user/xxx.md` |
| 容器日志刷 `ov.conf not found` 并返回 503 | Windows 上挂载路径写成 `/c/...` 了，改成 `C:/...` |
---

复现：`python run_all.py`，全量 4 分 17 秒、退出码 0。耗时主要在 `vlm` 的推理 token 上，换非推理模型可显著缩短。设计取舍与 13 个实测坑见 [场景与代码要点](docs/scenarios.md)。
