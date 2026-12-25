---
name: ll-paper-generate
description: 按指定范围与参数生成试卷、标准答案、解析和答对/答错判定要点，并支持针对知识点的专项题与变式题。
---

# ll-paper-generate：智能试卷生成

## 目标

根据用户指定的教材范围与出题要求，生成试卷与配套答案、解析、判定要点，以及专项/变式题。只写试卷与试题，不写答题与诊断数据。只使用已经由 `ll-parse` 解析并入库的章节与知识点出题。

## 前置门禁（必须最先执行）

1. 接到请求后先做轻量查询：`../ll-runtime/scripts/cli.py course list`；确定 `course_id` 后再查 `../ll-runtime/scripts/cli.py source chapters --course <id>` 与 `../ll-runtime/scripts/cli.py kp list --course <id>`。
2. 找不到课程，或课程下没有已解析的章节与知识点时，**立即停止并告知用户**：需要先调用 `ll-parse` 解析教材并建立知识点索引。不要自行解析教材，不要自动调用 `ll-parse` 或代跑解析流程。
3. 用户附带的原始教材文件（例如 `@语法俱乐部/Chapter01.md`）只能作为范围线索：不要读取整本教材，不要批量解析其他章节，不要自行提取知识点或生成解析结果。
4. 用户要求的范围不在已解析数据中时，明确说明缺少哪些章节或知识点，请用户先用 `ll-parse` 解析对应章节；不要擅自扩大范围去解析全部章节。
5. 只有确认已有可用的章节 Markdown 与知识点后，才读取与本次出题范围对应的章节内容并继续后续流程。

## 流程

1. **确定范围与题目素材**：在通过前置门禁后，用 `../ll-runtime/scripts/cli.py source chapters --course <id>` 确认章节结构，用 `../ll-runtime/scripts/cli.py kp list --course <id>` / `../ll-runtime/scripts/cli.py kp show` 取知识点；只读取指定范围对应的章节 Markdown（`markdown/chapter_*.md`）作为出题依据，不遍历或解析其他章节。
2. **确定参数**：考试范围、题目数量、题型分布、难度（easy/medium/hard）、知识点覆盖方式（even/focus/specified）、考试模式（comprehensive/special/variant）。不设置题目分数。用户没指定的参数可以省略，脚本会采用合理默认值并在 `defaults_applied` 里列出——把默认值告知用户。MVP 支持六种题型：单选、多选、判断、填空、简答、计算。
3. **生成题目**：每道题都要有 `question_type`、`question_content`、`options`（选择题）、`knowledge_point_ids`、`difficulty`、`answer`、`explanation`、`grading_rubric`（简答/计算题的答对/答错判定要点，必填）、`source_references`（教材出处）。题目不设置分数。综合题（关联多个知识点）必须指定 `primary_knowledge_point_id` 区分主要与辅助知识点。题干直接写题目内容，不要添加“判断：”“填空：”等题型前缀。题目只基于指定教材，不编造教材中不存在的定义、公式或结论。
4. **入库并同步 Markdown**：`../ll-runtime/scripts/cli.py paper create --json '<payload>'`，返回 `paper_id` 与题目，并同步把试卷与答案写入课程目录的 `papers/<paper_id>.md` 和 `papers/<paper_id>-answers.md`（返回 `paper_markdown_path` 与 `answers_markdown_path`）。把生成的 Markdown 试卷路径告知用户。试卷 Markdown 按题型分组，题目连续编号，选项使用列表；答案 Markdown 与试卷同结构，知识点显示名称而不是 ID。
5. **展示与导出**：
   - 试卷视图（不含答案）：`../ll-runtime/scripts/cli.py paper show --course <id> --paper <P...>`
   - 答案与判定要点：`../ll-runtime/scripts/cli.py paper answers --course <id> --paper <P...>`
   - Markdown 导出（试卷与答案分开，同时更新上述 Markdown 文件）：`../ll-runtime/scripts/cli.py paper export --course <id> --paper <P...>`
6. **变式题 / 专项题**：针对一个或少数知识点说「再出几道新题」时，默认生成 3～5 题，调用 `../ll-runtime/scripts/cli.py variant create --json '<payload>'`（`knowledge_point_ids`、`questions`、可选 `mode`: `variant` 或 `special`）。脚本会与历史试题比对，出现重复会返回错误并列出重复项，此时重新生成而不是绕过。

## 边界

- 只写 Paper、Question（含答案、解析、判定要点）以及对应的 Markdown 试卷文件；不写答题记录、批改结果与掌握状态。
- 每道题必须关联知识点 ID 并保存难度（由出题时判断，诊断阶段直接使用）。
- 不保存题目分数、总分或分值；对错由后续 `ll-paper-grade` 记录为答对/答错。
- 不确定或质量不合格的题目要标记或重新生成，不要留在试卷里。
- 变式题作为独立试卷保存，不混入已有试卷。
- 缺少已解析数据时必须阻塞并提示用户使用 `ll-parse`，不得通过读取原始教材、全量解析章节或自动调用 `ll-parse` 的方式继续。
