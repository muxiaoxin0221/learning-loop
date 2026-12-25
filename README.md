# AI Learning Loop

基于用户提供的教材，完成「教材解析 → 知识讲解 → 自动出卷 → 答题批改 → 掌握诊断」的学习闭环。

## 组成

仓库 `skill/` 下包含 6 个 Skill 目录：

| Skill | 作用 | 写入数据 |
| --- | --- | --- |
| `ll-parse` | 解析教材为章节 Markdown，建立章节/小节/知识点索引，支持增量更新 | 教材来源、章节、知识点、更新批次 |
| `ll-teach` | 基于教材 Markdown 讲解章节、小节或知识点 | 不写业务数据 |
| `ll-paper-generate` | 按范围与参数生成试卷、答案、解析、评分标准及变式题 | 试卷、试题、Markdown 试卷 |
| `ll-paper-grade` | 批改用户答案：客观题确定性评分，主观题按评分标准分项评分 | 作答批次、逐题批改记录 |
| `ll-diagnose` | 根据有效答题证据评估知识点/章节掌握状态 | 掌握状态、诊断记录 |
| `ll-runtime` | 共享运行时，只承载 `scripts/cli.py` 等 Python 脚本，不直接处理用户请求 | 由业务 Skill 调用 |

推荐使用顺序：

```text
ll-parse → ll-teach（可选）→ ll-paper-generate → ll-paper-grade → ll-diagnose
```

`ll-diagnose` 可由 `ll-paper-grade` 在评分完成后自动触发，也可单独执行。`ll-teach` 可在讲解后调用 `ll-paper-generate` 做少量专项题验证。
