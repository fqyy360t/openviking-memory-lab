"""一键跑完六个场景。

每个场景是独立进程 —— 这样场景 1 里「换一个进程还记得上下文」才是真的，
不是同一个 Python 进程里的假象。

用法：
    python run_all.py            # 顺序跑 1..6（每个场景前自动清空记忆）
    python run_all.py 3 5        # 只跑指定场景
    python run_all.py --keep     # 不自动清空，接着上一次的记忆跑
    python run_all.py --reset    # 只清空，不跑

为什么要每场景前清空：s3 会写入偏好、s5 会验证「改口合并」，
如果不清，s5 的最终偏好里会混进 s3 留下的条目，看起来像「没合并干净」。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from common import MEMORIES, hr, ls_names, note, ov

HERE = Path(__file__).parent
SCENARIOS = {
    "1": ("s1_multi_turn.py", "多轮对话记得上下文"),
    "2": ("s2_context_overflow.py", "会话变长 / 爆 context"),
    "3": ("s3_cross_session.py", "跨会话记住偏好 / 事实"),
    "4": ("s4_agent_decides.py", "让 agent 自己决定记什么"),
    "5": ("s5_extract_merge.py", "自动提炼 + 去重合并"),
    "6": ("s6_soul_rewrite.py", "改 agent 自己的行为方式"),
}


def reset() -> None:
    """清空记忆与会话，方便反复演示。只动当前 API Key 对应的用户空间。"""
    client = ov()
    try:
        for uri in (MEMORIES, "viking://~/sessions"):
            entries = ls_names(client, uri)
            note(f"{uri}: {len(entries)} 项")
            for name in entries:
                target = f"{uri}/{name}"
                try:
                    client.rm(target, recursive=True)
                except Exception as exc:
                    note(f"  删除 {name} 失败: {exc}")
        note("清理完成")
    finally:
        client.close()


def main(argv: list[str]) -> int:
    flags = [a for a in argv if a.startswith("-")]
    picks = [a for a in argv if not a.startswith("-")]
    auto_reset = "--keep" not in flags

    # --reset 单独用时：只清空，不跑场景
    if "--reset" in flags and not picks:
        hr("重置")
        reset()
        return 0

    picks = picks or list(SCENARIOS)
    for key in picks:
        if key not in SCENARIOS:
            print(f"未知场景: {key}（可选 1-6）")
            return 2
        if auto_reset:
            hr(f"重置（场景 {key} 开始前）")
            reset()
        script, title = SCENARIOS[key]
        hr(f"运行场景 {key}｜{title}")
        code = subprocess.call([sys.executable, str(HERE / script)], cwd=str(HERE))
        if code != 0:
            print(f"\n场景 {key} 退出码 {code}，已中断。")
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
