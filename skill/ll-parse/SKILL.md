---
name: ll-parse
description: 解析教材：转换章节 Markdown、建立章节/小节/知识点索引与来源定位、输出质量报告，并支持增量更新。
---

# ll-parse：教材解析与知识索引

## 目标

共享 CLI 脚本由 `ll-runtime` 提供（`../ll-runtime/scripts/cli.py`），所有专业 Skill 复用同一份运行时代码。

把用户提供的教材变成可追溯的章节 Markdown 与层级化知识索引（教材 → 章节 → 小节 → 知识点），并在教材更新时保留历史记录。

## 流程

1. **准备课程**：`../ll-runtime/scripts/cli.py course init --name <课程名>`（重复执行不会重复建课）；`../ll-runtime/scripts/cli.py course list` 查看已有课程。
2. **转换**：用宿主 Agent 可用的工具把 PDF / DOCX / PPTX / TXT / Markdown 转成按章保存的 Markdown；扫描版 PDF 通过 OCR 或视觉解析，无法可靠解析时明确告知用户。原始教材文件保留不动。
   - 表格转为 Markdown 表格，公式转为 LaTeX，图片单独保存并在 Markdown 中引用。
   - 无法转换的内容保留原图引用或说明，并在 Markdown 对应位置写 `<!-- ll:conversion-failed -->` 标记，脚本会把标记计入转换失败项。
   - 只解析当前任务需要的章节，不要把整本教材一次全部重新读一遍。
3. **交付解析**：用户给的是一个文件夹时，对其中每份教材文件分别调用 `../ll-runtime/scripts/cli.py source ingest --json '<payload>'`。payload 包含 `course_id`、`source`（`filename`、`file_type`、`original_path`、`confidence`）与 `chapters`（每章 `number`、`title`、`markdown`、`inferred`、可选 `sections`；小节包含 `number`、`title`、`markdown`、`inferred`）。知识点位置使用章节/小节 + `markdown_path` + `markdown_anchor` 定位，不需要页码。
4. **看质量报告**：返回的 `quality_report` 给出逐章字数、段落数、标题层级、空章节/疑似截断、表格/公式/图片转换失败数与高/中/低总体置信度。
   - 置信度为 **low** 时脚本会 `paused: true` 并退出码 3，暂停后续流程：提示用户核对原教材，不把不确定内容当作确定事实。
   - 为 medium 时把 `warnings` 中的存疑项告知用户。
5. **建立知识点索引**：`../ll-runtime/scripts/cli.py kp add --json '<payload>'` 提交知识点（名称、所属 `chapter_id` / 可选 `section_id`、定义、核心概念、例题、重要程度、`markdown_path`、`markdown_anchor`、`extraction_confidence`）。证据不足的推断结构标 `inferred: true`；缺少名称、章节归属、Markdown 锚点或置信度偏低的知识点会被拒绝并返回原因，不要绕过校验入库。
6. **查询**：`../ll-runtime/scripts/cli.py kp list --course <id> [--chapter ID] [--section ID] [--status active]`、`../ll-runtime/scripts/cli.py kp show --course <id> --knowledge <K...>`、`../ll-runtime/scripts/cli.py source chapters --course <id>`、`../ll-runtime/scripts/cli.py kp relations --course <id>`。
7. **增量更新**：`../ll-runtime/scripts/cli.py source update --json '<payload>'`（带 `source_id`、新 `source.original_path`、重新解析出的 `chapters` 与 `knowledge_points`）。
   - 未变化时返回 `changed: false`，不产生更新批次。
   - 先看变更摘要（新增/修改/删除的章节与知识点数量）；需要预览可加 `dry_run: true`。
   - 删除的知识点逻辑删除（`status = deleted`），历史记录保留。
   - 涉及知识点拆分/合并或匹配不唯一时，脚本返回 `needs_confirmation: true`（退出码 3）与 `proposals`：先向用户展示并取得确认，再带 `confirmed: true` 重跑。
   - 每次更新生成更新批次记录，保留变更前后对照。

## 回复用户

- 用直白中文总结结果：解析了哪个文件、对应哪门课程、包含哪些章节与小节、建立了多少条知识点、质量检查结论（内容是否完整、有无转换失败或需要核对的地方）、数据保存在哪里，以及下一步可以做什么。
- 不要直接贴 CLI 返回的 JSON、代码字段名或内部状态值，例如 `parse_status`、`parse_confidence`、`created`、`updated`、`rejected`、`dry_run`、`source_id`、`chapter_id`、`knowledge_id` 等。用户明确要求排障或需要 ID 时才提供必要字段。
- 不要汇报幂等验证、重复提交验证、二次运行结果等内部过程。`kp add` 只执行正常入库流程，不要为了验证而重复提交，也不要把这类验证写进给用户的回复。
- 置信度为 low 而暂停时，用直白语言说明哪些内容不可靠、需要用户核对什么，不要把 `warnings` / `low_confidence_reasons` 原文整段倒出来。
- 用户未指定范围时先询问；解析完成后给出简明结果摘要即可，不要把命令行输出当汇报正文。

## 边界

- 只写自己负责的数据：Source、Chapter/Section、Knowledge Point、更新批次。
- 知识点 ID 必须稳定：同一课程、同一章节、同一名称得到同一 ID；拆分/合并产生的新知识点用新 ID 并通过 `split_from` / `merged_from` 关联旧知识点。
- 非 Markdown 原始文件不作为讲解、出题、阅卷、诊断的内容入口；Markdown 是 Agent 阅读教材的唯一入口。
- 教材内容通过章节/小节与 Markdown 路径/锚点定位；定位不到的内容不虚构位置。
