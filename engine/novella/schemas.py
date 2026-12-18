"""中长篇轻量流水线的数据协议（纯 Pydantic）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class CharacterBible(BaseModel):
    """轻量人物圣经：只保留会驱动剧情的关键欲望/秘密/认知偏差。"""

    name: str
    role: str = ""
    public_face: str = ""
    desire: str = ""
    secret: str = ""
    misbelief: str = ""
    pressure_point: str = ""
    arc: str = ""


class ChapterCard(BaseModel):
    """分章卡：只规定本章目标、转折、信息差变动、伏笔与钩子。"""

    chapter_no: int
    title: str = ""
    word_target: int = 3000
    chapter_goal: str = ""
    turn: str = ""
    info_gap_change: str = ""
    plant_foreshadow: list[str] = Field(default_factory=list)
    payoff_foreshadow: list[str] = Field(default_factory=list)
    hook: str = ""

    def render(self) -> str:
        lines = [
            f"第 {self.chapter_no} 章《{self.title or '未命名'}》（目标约 {self.word_target} 字）",
            f"- 本章目标：{self.chapter_goal}",
            f"- 本章转折：{self.turn}",
            f"- 信息差变动：{self.info_gap_change}",
        ]
        if self.plant_foreshadow:
            lines.append("- 必须埋下的伏笔：" + "；".join(self.plant_foreshadow))
        if self.payoff_foreshadow:
            lines.append("- 必须回收的伏笔：" + "；".join(self.payoff_foreshadow))
        lines.append(f"- 结尾钩子：{self.hook}")
        return "\n".join(lines)


class StoryBible(BaseModel):
    """整篇骨架：核心冲突、人物圣经与分章卡。"""

    title: str
    logline: str = ""
    premise: str = ""
    theme: str = ""
    total_chapters: int = 4
    total_words_target: int = 12000
    ending_twist: str = ""
    world_rules: list[str] = Field(default_factory=list)
    characters: list[CharacterBible] = Field(default_factory=list)
    chapters: list[ChapterCard] = Field(default_factory=list)

    def compact_outline(self) -> str:
        """给 Writer 的全局极简大纲：不泄露细节，只锚定航向。"""
        lines = [
            f"《{self.title}》 {self.total_chapters} 章 / 约 {self.total_words_target} 字",
            f"一句话故事：{self.logline}",
        ]
        if self.theme:
            lines.append(f"主题：{self.theme}")
        if self.ending_twist:
            lines.append(f"终局反转（不要提前揭晓）：{self.ending_twist}")
        lines.append("")
        lines.append("## 人物核心驱动力")
        for character in self.characters:
            parts = [character.name]
            if character.role:
                parts.append(f"（{character.role}）")
            details = []
            if character.desire:
                details.append(f"欲望：{character.desire}")
            if character.secret:
                details.append(f"秘密：{character.secret}")
            if character.misbelief:
                details.append(f"错误认知：{character.misbelief}")
            if character.pressure_point:
                details.append(f"压力点：{character.pressure_point}")
            line = "".join(parts)
            if details:
                line += "｜" + "；".join(details)
            lines.append(f"- {line}")
        lines.append("")
        lines.append("## 分章卡总览")
        for card in sorted(self.chapters, key=lambda c: c.chapter_no):
            lines.append(
                f"- 第{card.chapter_no}章《{card.title}》：{card.chapter_goal}"
                f" → 转折：{card.turn}；钩子：{card.hook}"
            )
        return "\n".join(lines)


class MemoryBank(BaseModel):
    """动态事实备忘录：由 Memory Curator 自主维护，只保留影响后续的核心事实。"""

    chapter_no: int = 0
    facts: list[str] = Field(default_factory=list)

    def render(self) -> str:
        if not self.facts:
            return "- 暂无（前文尚未建立记忆）"
        return "\n".join(f"- {fact}" for fact in self.facts)


class EditorReview(BaseModel):
    """主编审读结果：只拦严重硬伤与未完成分章任务，不打回文风偏好。"""

    passed: bool = True
    continuity_issues: list[str] = Field(default_factory=list)
    character_issues: list[str] = Field(default_factory=list)
    pacing_issues: list[str] = Field(default_factory=list)
    revision_instructions: str = ""

    def render_notes(self) -> str:
        lines: list[str] = []
        for label, items in (
            ("连贯性硬伤", self.continuity_issues),
            ("人设问题", self.character_issues),
            ("节奏/任务未完成", self.pacing_issues),
        ):
            for item in items:
                lines.append(f"- [{label}] {item}")
        if self.revision_instructions:
            lines.append(f"修改指令：{self.revision_instructions}")
        return "\n".join(lines)


class NovellaSetting(BaseModel):
    """题材设定输入：世界观与人物原始设定 + 文风红线 + 目标篇幅。"""

    id: str
    title: str
    genre: str = ""
    premise: str
    world_bible: str = ""
    hard_rules: list[str] = Field(default_factory=list)
    characters: list[CharacterBible] = Field(default_factory=list)
    style_redlines: list[str] = Field(default_factory=list)
    total_chapters: int = Field(default=4, ge=1)
    words_per_chapter: int = Field(default=3000, ge=500)
    extra_instructions: str = ""


class ChapterArtifact(BaseModel):
    chapter_no: int
    title: str
    text: str
    word_count: int
    attempts: int = 1
    memory: MemoryBank = Field(default_factory=MemoryBank)
    review: EditorReview = Field(default_factory=EditorReview)


class NovellaResult(BaseModel):
    setting_id: str
    title: str
    bible: StoryBible
    chapters: list[ChapterArtifact] = Field(default_factory=list)
    final_text: str = ""
    output_dir: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
