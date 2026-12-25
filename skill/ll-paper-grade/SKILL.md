---
name: ll-paper-grade
description: 批改用户提交的答案：客观题确定性判断对错，主观题依据判定要点判断对错，低置信度存疑待确认，并触发学习诊断。
---

# ll-paper-grade：自动阅卷

## 目标

读取试卷、标准答案与判定要点，把用户答案整理成逐题记录并判断答对或答错，结果持久化；全部题目批改完成后触发 `ll-diagnose`。系统只记录答对/答错，不计算分数。

## 流程

1. **读取试卷**：`../ll-runtime/scripts/cli.py paper answers --course <id> --paper <P...>` 取题目、标准答案与判定要点。
2. **整理答案**：按 `question_id` 归位用户答案，支持整套提交、部分提交、答案文件；未作答的题目记为未作答。
   - 图片或扫描答案无法可靠识别时不要猜测：要求用户重新提交或录入文字后再批改（提交时把该项标 `unreadable: true`，脚本会拒绝并提示）。
3. **提交并判定客观题**：`../ll-runtime/scripts/cli.py answer submit --json '<payload>'`（`course_id`、`paper_id`、`answers`、可选 `submission_method`）。单选/多选/判断/填空由确定性脚本判断答对或答错（多选检查选项集合，填空支持同义表达与数值误差）；简答/计算题此时记为 `pending_grading`。
4. **判定主观题**：依据预先生成的 `grading_rubric` 判断该题答对或答错，给出 `grading_basis` 与 `confidence`（0~1），调用 `../ll-runtime/scripts/cli.py grade record --json '<payload>'` 写回，每项必须给出布尔值 `is_correct`：
   - 处于判定要点边界、表达歧义或判定标准不适用时，`status: "pending_review"`，给出暂定 `is_correct` 与 `note`，提示用户确认。
   - 错误原因可归类（concept/memory/formula/calculation/reasoning/incomplete/reading/unknown）并给出 `error_cause_certainty`；无法确定时用 `unknown` 且 `error_cause_certainty: "uncertain"`，只记录现象，不表述为确定结论。
5. **复核存疑**：用户确认后调用 `../ll-runtime/scripts/cli.py grade review --json '<payload>'`（`confirmed: true`、可选 `is_correct`）把题目转为 `graded`；确认前的 `pending_review` 不计入掌握证据。
6. **版本**：同一张试卷重新提交或重新批改时，`answer submit` 会新建作答批次、`grade record` 会新增 Attempt 版本；历史记录不覆盖。
7. **触发诊断**：全部题目完成判定（无 `pending_grading`）后，脚本自动调用 `ll-diagnose` 并返回 `diagnosis`；你也可以显式调用 `../ll-runtime/scripts/cli.py diagnose run --json '{"course_id": ..., "paper_attempt_id": ...}'`。

## 边界

- 只写 Attempt（逐题答题与对错记录）与 Paper Attempt 汇总；不修改试卷、标准答案、知识点或掌握状态（掌握状态由 `ll-diagnose` 写）。
- 逐题结果包含答对/答错（`is_correct`）、标准答案、用户答案、判定依据、相关知识点与章节，可通过 `../ll-runtime/scripts/cli.py attempt show --course <id> --paper-attempt <PA...>` 查询。
- 不给题目打分，只记录答对/答错；Paper Attempt 只汇总答对、答错与总题数。
- 主观题不能仅凭文本相似度判断对错。
- 每次提交或批改的输出都要把未作答、存疑与不确定项明确告诉用户。
