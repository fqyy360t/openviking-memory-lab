# 部署与密钥

> 本文是 README 的深度页，覆盖服务端配置、三种 key 的边界、查看数据的命令行工具。
> 前端演示流程见 [场景说明](scenarios.md)。

---

## 一、服务端配置

从仓库根目录复制模板，`data/` 整个目录不进版本库（含明文密钥与向量索引），所以第一次必须手工复制：

```bash
cp ov.conf.template data/ov.conf
```

`ov.conf` 里两个模型配置是硬性要求，缺任一项都不能正常出结果：

```jsonc
"embedding": { "dense": { "provider": "openai", "api_base": "${SILICONFLOW_BASE_URL}", "dimension": 1024 } },
"vlm":       { "provider": "openai", "api_base": "${LLM_BASE_URL}", "model": "${LLM_MODEL}" }
```

| 配置项 | 负责什么 | 缺了会怎样 |
|---|---|---|
| `embedding` | 把文件切块、向量化，供 `find` 检索 | 检索退化成空结果，写入也失败 |
| `vlm` | 摘要生成、长期记忆抽取、去重合并 | **`/ready` 仍然通过**，但 `commit` 的后台任务 401 |

第二行是最容易误判的一处：健康检查只看服务进程和向量库连通性，不探 `vlm` 的 key 是否有效。症状是 `stats.failedArchives > 0`、`latest_archive_overview` 为空，而日志里可能只有一行异步任务的报错。

关于模型选型：推理模型（如 `deepseek-flash`）可用，但每次摘要会先消耗数百 `reasoning` token，单次 `commit` 的后台任务实测 24–28 秒。要压低延迟就换非推理模型。

`embedding` 默认走 SiliconFlow 云端的 `BAAI/bge-m3`（1024 维，实测 0.44s/次），好处是不依赖本机常驻进程。想省调用量可换成本地 TEI：

```jsonc
"api_base": "http://host.docker.internal:8081/v1",
"model": "bge-large-zh-v1.5",
"dimension": 1024
```

> **换 embedding 模型必须清空向量索引。** 两套模型生成的向量不在同一语义空间，混用会让相似度排序失真。清掉 `data/data/vectordb` 后重启容器重建。

---

## 二、三种 key，别拿错

OpenViking v0.5.6 的鉴权只有两层，但落到手上是三类字符串：

| 类型 | 从哪来 | 能干什么 | 不能干什么 |
|---|---|---|---|
| **root key** | `ov.conf` → `server.root_api_key`，由 `OPENVIKING_ROOT_API_KEY` 注入 | 调 `admin_*`：建账号、建用户、重置 key、列用户 | 读写任何数据（`viking://` 文件、会话、检索）都会被拒 |
| **account 管理员 key** | `admin_create_account(account_id, admin_user_id)` 为 admin 用户签发的 `user_key` | 管本 account 内的用户与组，也能读写自己的空间 | 跨 account |
| **普通 user key** | `admin_register_user(account_id, user_id)` 返回的 `user_key` | 读写 `viking://user/<uid>/` 下的文件、会话、检索 | 调 `admin_*`、访问别人的空间 |

用 root key 打数据接口的报错原文：

```
PERMISSION_DENIED: ROOT API keys cannot access tenant-scoped data APIs in api_key mode.
```

用 user key 打管理接口则是 `Requires role: root`。两个方向都不通，不是"随便填一个都能进"。

### key 的结构

三段点分，前两段可反推归属：

```
<base64(account_id)> . <base64(user_id)> . <86 位随机串>
```

例如 account 为 `default`、user 为 `lab-user` 时，前两段分别是这两个字符串的 base64。排查"串号"时不用查库，拆开就知道这把 key 属于谁。

落盘位置（`data/` 不进版本库）：

```
data/data/viking/_system/accounts.json          # account 清单
data/data/viking/default/_system/users.json     # 每个 user 一条 key
```

### 建用户拿 key

```bash
python - <<'PY'
from openviking_sdk import SyncHTTPClient

c = SyncHTTPClient(url="http://127.0.0.1:1933", api_key="<你的 ROOT_KEY>")
c.initialize()
print(c.admin_register_user("default", "lab-user")["user_key"])
c.close()
PY
```

把输出的 `user_key` 填进 `.env` 的 `OPENVIKING_API_KEY`。

> `admin_regenerate_key()` 会让旧 key 立即失效。脚本里换过 key 后记得同步 `.env`，否则所有场景都会 401。
> 也可以打开 `http://127.0.0.1:1933/studio` 用 Web UI 建用户。

---

## 三、查看库里有什么

studio 页面是**首次接入向导**（选服务 → 填地址 → 连接），不是数据浏览器。日常查看用 `viking_cli.py`：

```bash
python viking_cli.py stats                       # 记忆/会话数量概览
python viking_cli.py tree                        # 整棵 viking:// 树
python viking_cli.py tree viking://~/memories    # 只看长期记忆
python viking_cli.py cat viking://~/memories/soul.md
python viking_cli.py find "汇报格式"              # 语义检索，带 score
python viking_cli.py sessions                    # 会话列表 + 消息数 + commit 次数
```

一次真实输出（跑完场景 3 之后）：

```
用户空间: viking://~
  memories/   3 项
    preferences  目录内 1 项
    entities     目录内 0 项
    events       目录内 0 项
    profile.md   未生成
  sessions/   2 个会话

viking://~/memories
  preferences/
    user/
      成本数据处理格式.md  475B
  identity.md  229B
  soul.md  240B
```

`find` 的返回带相似度分数，可以直接判断召回质量：

```
[2] score=0.7449  viking://user/<uid>/memories/preferences/user/成本数据处理格式.md
    - 处理成本数据时，金额统一以万元为单位并保留两位小数。
```

---

## 四、重置

```bash
python run_all.py --reset   # 清空当前 key 对应的 memories/ 与 sessions/
```

要连向量索引一起清，停容器后删 `data/data` 再启动：

```bash
docker compose down && rm -rf data/data && docker compose up -d
```
