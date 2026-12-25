---
name: ll-diagnose
description: 综合答题记录评估知识点掌握程度，汇总章节状态，定位薄弱知识点及教材位置，并给出后续学习建议。
---

# ll-diagnose：学习掌握程度诊断

## 目标

基于有效答题证据评估每个知识点的掌握状态并汇总到章节层级，指出薄弱知识点及其教材位置。只写 Mastery 与诊断记录，不修改原始答题和批改记录。

## 流程

1. **运行诊断**：`../ll-runtime/scripts/cli.py diagnose run --json '{"course_id": "...", "paper_attempt_id": "..."}'`（`paper_attempt_id` 可省略，省略时基于全部历史答题记录）。批改完成后 `ll-paper-grade` 会自动触发这一步，用户也可以单独要求重新评估。
2. **查看已有状态**：`../ll-runtime/scripts/cli.py mastery show --course <id> [--knowledge <K...>]`。
3. **向用户汇报**：各章节与知识点掌握状态、掌握不足或尚未评估的知识点、对应教材章节 / 小节 / Markdown 路径与锚点、建议重新学习的内容与后续练习方向。

## 判定规则（MVP 默认，可配置）

- 四级状态：`unassessed`（未评估）、`weak`（掌握不足）、`basic`（基本掌握）、`mastered`（已掌握）。
- 只采信状态为 `graded` 的答题证据；`pending_review` 与未评分记录不计入。
- 同一道题重复作答只保留最近一次有效结果，不重复累计。
- 综合题只计入主要考查知识点（`primary_knowledge_point_id`），辅助知识点不计入证据。
- 未评估：没有有效证据。
- 掌握不足：有有效证据，但尚未答对中等难度题。
- 基本掌握：至少答对 1 道简单题和 1 道中等难度题。
- 已掌握：至少答对 1 道简单题、1 道中等难度题和 1 道困难题。
- 难度直接使用出题时保存的 `difficulty`，诊断阶段不重新判断。
- 章节状态由所属知识点汇总：未评估的知识点不能被当作已掌握。

## 配置

证据条数与判定规则写在课程配置里，通过 `../ll-runtime/scripts/cli.py course config --course <id> --json '<patch>'` 修改（例如 `{"mastery": {"levels": {"basic": {"easy": 1, "medium": 2}}}}`）。修改规则后重跑 `diagnose run` 只重算掌握状态，不改变原始答题记录。

## 边界

- 只写 Mastery 与诊断记录；不写试卷、题目、答题与批改记录。
- 诊断结果引用 `paper_attempt_id` 与支撑证据的 `attempt_id`，不重复生成逐题批改明细（明细由 `ll-paper-grade` 输出）。
- 证据不足或无法判断时如实报告为未评估或不确定，不夸大掌握程度。
