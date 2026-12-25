---
name: ll-runtime
description: AI Learning Loop 的共享运行时，提供教材解析、出卷、批改、诊断等确定性 CLI 脚本；由 ll-* 专业 Skill 调用，不直接面向用户路由。
disable-model-invocation: true
---

# ll-runtime：共享运行时

本 Skill 只承载 AI Learning Loop 的共享 Python 脚本（`scripts/cli.py`），不单独完成业务工作流。其他专业 Skill 通过 `../ll-runtime/scripts/cli.py` 调用同一份运行时代码。

所有确定性操作通过 `scripts/cli.py` 完成，输入输出均为 JSON；数据目录默认 `learning_data/`，可用 `--data-dir` 或 `LL_DATA_DIR` 指定。数据统一存入 SQLite（根目录 `catalog.db` 与每门课的 `learning.db`）。Skill 不直接拼 SQL。
