---
name: ll-teach
description: 基于用户指定教材的 Markdown 内容讲解章节、小节或知识点，标注教材外的补充信息；不写业务数据。
---

# ll-teach：基于教材的知识讲解

## 目标

用户指定一门课程（`course_id`）和讲解范围时，用用户自己的教材内容讲清楚。讲解风格、深度、示例与推导方式跟随用户要求。

## 输入

- `course_id`
- 讲解范围：整本教材、章节、小节或知识点（章节/小节 ID 或知识点 ID）
- 讲解要求（可选）：总结重点、解释概念、举例、推导等

## 流程

1. 用脚本定位范围，不要凭记忆讲解：
   - 章节结构：`../ll-runtime/scripts/cli.py source chapters --course <course_id>`
   - 知识点：`../ll-runtime/scripts/cli.py kp list --course <course_id> [--chapter ID] [--section ID]`
   - 单个知识点详情：`../ll-runtime/scripts/cli.py kp show --course <course_id> --knowledge <knowledge_id>`
2. 只读取对应章节的教材 Markdown（`markdown/chapter_*.md` 与知识点给出的 `markdown_path` / `markdown_anchor`）。Markdown 是阅读教材内容的唯一入口，不要把原始 PDF 等非 Markdown 文件当内容入口。
3. 用教材原文组织讲解；涉及知识点时优先使用知识点索引里的名称和核心概念。
4. 教材没有覆盖、但你为了讲清楚而加入的内容，必须显式标记为「补充信息」，并与教材内容区分开。
5. 讲解完成后，如需快速验证掌握情况，可调用 `ll-paper-generate` 生成少量针对性题目（默认 3～5 题，范围限定为当前知识点，考试模式为专项测试或变式测试）。

## 边界

- 讲解过程不写任何业务数据，也不修改知识点掌握状态。是否学会不由讲解或用户口头确认决定，掌握程度只以答题证据为依据。
- 指定的范围在教材中不存在或没有对应 Markdown 内容时，明确说明找不到对应教材内容，不编造。
- 教材内容不确定（解析置信度低或缺少 Markdown 位置/锚点）时，提示用户核对原教材，不要把不确定内容当成确定事实。
- 不要改写 `learning.db` 或 Markdown 文件；任何持久化都由负责写入的专业 Skill 完成。
