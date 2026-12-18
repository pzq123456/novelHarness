"""四层漏斗式生成法的 Prompt 模板：

1. Architect：把题材设定扩成整篇故事骨架（人物圣经 + 分章卡 + 终局反转）
2. Chapter Writer：按章一气呵成写 2500～3000 字（全局极简大纲 + 分章卡 + 动态记忆 + 上章末尾 600 字 + 文风红线）
3. Memory Curator：从本章正文自主提炼 3～6 条影响后续的核心事实，合并更新记忆库
4. Editor：只查严重吃书/人设崩塌/未完成分章任务，有硬伤才打回

Prompt 全部是纯函数，方便单测和单独调参。
"""

from __future__ import annotations

from engine.novella.schemas import (
    ChapterCard,
    MemoryBank,
    NovellaSetting,
    StoryBible,
)

DEFAULT_STYLE_REDLINES: tuple[str, ...] = (
    "禁止纯静态装饰性环境堆砌，环境细节必须服务于危机、异常或人物抉择。",
    "禁止总结式旁白、说教和“他明白了/她意识到”式的直白解释，用动作、对话和潜台词呈现。",
    "禁止把正文写成事件流水账、会议纪要或数据报表。",
    "允许并鼓励人物隐瞒、嫁祸、破坏公物、损人不利己，允许他们基于错误认知行动。",
)


def _render_setting(setting: NovellaSetting) -> str:
    lines = [
        f"标题：{setting.title}",
        f"类型：{setting.genre}",
        f"核心设定：{setting.premise}",
    ]
    if setting.world_bible:
        lines += ["", "## 世界观与场景", setting.world_bible.strip()]
    if setting.hard_rules:
        lines += ["", "## 硬约束（不得违背）"]
        lines += [f"- {rule}" for rule in setting.hard_rules]
    if setting.characters:
        lines += ["", "## 人物初始设定"]
        for character in setting.characters:
            lines.append(f"### {character.name}（{character.role}）")
            for label, value in (
                ("表面形象", character.public_face),
                ("核心欲望", character.desire),
                ("隐藏秘密", character.secret),
                ("错误认知", character.misbelief),
                ("精神压力点", character.pressure_point),
                ("人物弧光", character.arc),
            ):
                if value:
                    lines.append(f"- {label}：{value}")
    redlines = list(setting.style_redlines) or list(DEFAULT_STYLE_REDLINES)
    lines += ["", "## 文风与反套路红线"]
    lines += [f"- {line}" for line in redlines]
    if setting.extra_instructions:
        lines += ["", "## 额外要求", setting.extra_instructions.strip()]
    return "\n".join(lines)


def build_architect_prompt(
    setting: NovellaSetting,
    *,
    total_chapters: int,
    words_per_chapter: int,
) -> str:
    total_words = total_chapters * words_per_chapter
    return (
        f"你是资深长篇小说架构师。请根据下面的题材设定，规划一部 {total_chapters} 章、"
        f"约 {total_words} 字的中篇连载小说骨架。\n\n"
        f"# 题材设定\n{_render_setting(setting)}\n\n"
        "# 规划要求\n"
        "1. 先确定核心冲突、终局反转与逐章升级曲线（危机必须不断恶化，不能原地打转或注水）。\n"
        f"2. 输出恰好 {total_chapters} 张分章卡（ChapterCard，chapter_no 从 1 递增）。"
        "每张卡只规定 4 件事：\n"
        "   - chapter_goal / turn：本章开始时人物想要什么，结尾时局面如何恶化或翻转；\n"
        "   - info_gap_change：本章哪一个秘密被揭露、被误解或被谁掌握了；\n"
        "   - plant_foreshadow / payoff_foreshadow：给后面埋什么雷、回收前面哪条伏笔；\n"
        "   - hook：章末让读者必须点下一章的钩子。\n"
        f"3. 每章 word_target 约 {words_per_chapter} 字；total_words_target 约 {total_words} 字。\n"
        "4. 人物必须沿用设定里的欲望/秘密/错误认知/压力点，可补充表面形象与弧光，但不得推翻既有设定；"
        "每个主要人物都要有足以推动剧情的私心与越界冲动。\n"
        "5. 伏笔必须在后续章节回收，不能挖坑不填；终局反转必须由前文伏笔支撑。\n"
        "6. 不要把每章写成“发现问题—顺利解决”的重复循环；要允许角色做出不可逆的、甚至损人不利己的选择。\n"
        "7. 只输出符合 StoryBible schema 的结构化结果，不要输出额外解释。"
    )


def build_chapter_writer_prompt(
    bible: StoryBible,
    card: ChapterCard,
    memory: MemoryBank,
    prev_tail: str,
    setting: NovellaSetting,
    *,
    revision_feedback: str = "",
) -> str:
    redlines = list(setting.style_redlines) or list(DEFAULT_STYLE_REDLINES)
    redline_text = "\n".join(f"- {line}" for line in redlines)
    hard_rule_lines = list(setting.hard_rules) + list(bible.world_rules)
    hard_rules = ""
    if hard_rule_lines:
        hard_rules += "\n# 题材硬约束（不得违背）\n" + "\n".join(
            f"- {rule}" for rule in dict.fromkeys(hard_rule_lines)
        )
    if setting.world_bible:
        hard_rules += f"\n\n# 世界观与生态设定（描写必须自洽）\n{setting.world_bible.strip()}"
    if setting.extra_instructions:
        hard_rules += (
            "\n\n# 创作者补充要求（尤其章末结局与基调，必须落实）\n"
            f"{setting.extra_instructions.strip()}"
        )
    feedback_block = ""
    if revision_feedback:
        feedback_block = (
            "\n\n# 主编打回意见（必须针对性修改，不要只做表面润色）\n"
            f"{revision_feedback}"
        )
    return (
        f"你是这部小说的主笔，正在写第 {card.chapter_no} 章《{card.title}》。"
        f"请一气呵成写出约 {card.word_target} 字（允许 ±10% 浮动）的完整章节正文。\n\n"
        f"# 全书极简大纲\n{bible.compact_outline()}\n"
        f"{hard_rules}\n\n"
        f"# 本章分章卡（必须完成）\n{card.render()}\n\n"
        f"# 动态记忆备忘录（前文核心事实，必须严格遵守，不得吃书）\n{memory.render()}\n\n"
        "# 上一章结尾原文（必须自然承接其语气、节奏与画面，不要重复其内容）\n"
        f"{prev_tail or '（这是第 1 章，没有上文。）'}\n\n"
        f"# 文风与反套路红线\n{redline_text}\n\n"
        "# 硬性写作要求\n"
        "1. 只写本章正文：不要输出标题、大纲、解释、修改说明或字数统计。\n"
        "2. 正文必须覆盖分章卡的目标、转折、信息差变动、伏笔与结尾钩子。\n"
        "3. 视角切换与场景取舍完全由你决定：可以在情绪断点处自然切换 A/B/C 线，"
        "不必按时间碎切，也不要在场景之间重复交代同一信息。\n"
        "4. 可以自由补充环境、动作、对话、心理与细节，但不得新增推翻记忆备忘录或分章卡的重大事实"
        "（例如凭空复活死人、凭空获得未铺垫的关键能力或物品、让不该知道秘密的人突然全知）。\n"
        "5. 人物说话和行动要符合各自已知信息、私心与错误认知；允许他们隐瞒、误判、越界。\n"
        "6. 环境描写必须服务于危机、异常或人物抉择；对话要有潜台词，结尾要留下真实的悬念。\n"
        "7. 不要用“与此同时”“镜头转到”之类生硬转场词，用画面和节奏自然衔接。"
        f"{feedback_block}"
    )


def build_memory_curator_prompt(
    card: ChapterCard,
    chapter_text: str,
    old_memory: MemoryBank,
) -> str:
    return (
        "你是资深网文编辑兼记忆整理员。下面是你刚审完的第 "
        f"{card.chapter_no} 章正文与旧记忆库。\n\n"
        f"# 旧记忆库（截至第 {old_memory.chapter_no} 章）\n{old_memory.render()}\n\n"
        f"# 本章正文（第 {card.chapter_no} 章《{card.title}》）\n{chapter_text.strip()}\n\n"
        f"# 本章分章卡\n{card.render()}\n\n"
        "# 任务\n"
        "请以资深编辑的眼光判断：本章有哪些**新出现的事实、人物关系变化、受伤/死亡/物品损毁、"
        "资源消耗、暴露或被误解的秘密、承诺与伏笔**，会影响后续章节？\n\n"
        "# 输出要求（MemoryBank）\n"
        "1. 只保留真正影响后续的核心事实，更新后的记忆库总数控制在 6～15 条，每条一句话、具体可核对"
        "（谁/做了什么/结果/现在谁知道）。\n"
        "2. 自主合并或改写状态已变化的旧条目，删除已过时或无关紧要的条目；"
        "像“布袋系紧了”“当时刮风”“某句寒暄”这类细节直接丢弃，不要写进记忆库。\n"
        "3. 本章新产生且会影响后续的事实控制在 3～6 条；不要复述纯环境描写。\n"
        "4. 不得编造正文里没有发生的事实；不要编造具体数值。\n"
        "5. chapter_no 填当前章节号，facts 填完整更新后的记忆库。\n"
        "6. 只输出符合 MemoryBank schema 的结构化结果。"
    )


def build_editor_prompt(
    card: ChapterCard,
    chapter_text: str,
    memory: MemoryBank,
    bible: StoryBible,
    setting: NovellaSetting | None = None,
) -> str:
    extra = ""
    if setting is not None and setting.extra_instructions:
        extra = (
            "\n# 创作者补充要求（评判基调与结局是否落实时参考）\n"
            f"{setting.extra_instructions.strip()}\n"
        )
    return (
        "你是这本连载的主编。请对照本章分章卡、动态记忆备忘录与全书极简大纲，"
        f"审读第 {card.chapter_no} 章《{card.title}》正文。\n\n"
        f"# 全书极简大纲\n{bible.compact_outline()}\n\n"
        f"# 本章分章卡\n{card.render()}\n\n"
        f"# 动态记忆备忘录（含本章最新事实）\n{memory.render()}\n"
        f"{extra}\n"
        f"# 本章正文\n{chapter_text.strip()}\n\n"
        "# 审读标准（只抓严重问题，不因文风偏好打回）\n"
        "1. 连贯性硬伤：吃书/前后矛盾（死人复活、物品/能力凭空出现、已公开秘密被当成无人知晓、"
        "违背记忆备忘录里的明确事实）。\n"
        "2. 人设崩塌：人物行动明显违背其欲望/秘密/错误认知/压力点，且正文没有给出可信的铺垫或转折。\n"
        "3. 分章任务：本章是否完成了分章卡的目标、转折、信息差变动、伏笔与结尾钩子；"
        "是否严重注水、跑题或写成流水账；是否违背创作者补充要求中的结局与基调。\n\n"
        "# 输出要求（EditorReview）\n"
        "- 只有存在明确硬伤或未完成分章任务时才 passed=false；小瑕疵不要打回。\n"
        "- 三类问题分别填 continuity_issues / character_issues / pacing_issues，每条具体可核对。\n"
        "- passed=false 时在 revision_instructions 里给出具体、可执行的修改指令（指明必须改什么，"
        "不要要求重写全文）。\n"
        "- 只输出符合 EditorReview schema 的结构化结果。"
    )
