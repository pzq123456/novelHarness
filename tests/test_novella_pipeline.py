from __future__ import annotations

from pathlib import Path

import pytest

from engine.novella.pipeline import run_novella
from engine.novella.schemas import (
    ChapterCard,
    CharacterBible,
    EditorReview,
    MemoryBank,
    StoryBible,
)
from projects.orbital_farm.setting import load_setting
from projects.slow_tide.setting import load_setting as load_slow_tide_setting


class FakeArchitect:
    def with_structured_output(self, schema, method=None):
        return self

    async def ainvoke(self, prompt):
        return StoryBible(
            title="轨道第7生态舱",
            logline="三个各怀秘密的人争夺净水配额，氧气却在下降。",
            premise="密闭生态舱生存博弈",
            theme="自保与共生的代价",
            total_chapters=4,
            total_words_target=12000,
            ending_twist="嗜血藤产氧成功却带来基因污染",
            characters=[
                CharacterBible(
                    name="林澈", role="农艺师", desire="保住氧气产出", secret="偷种嗜血藤"
                )
            ],
            chapters=[
                ChapterCard(
                    chapter_no=1,
                    title="配额赤字",
                    chapter_goal="林澈申请净水提额被拒",
                    turn="底舱阀门锁死",
                    info_gap_change="周严发现紫红色细根",
                    plant_foreshadow=["3号槽的红色根须"],
                    hook="氧气储备跌破42%",
                ),
                ChapterCard(
                    chapter_no=2,
                    title="压力回流",
                    chapter_goal="林澈追查断水原因",
                    turn="底舱污染扩散",
                    info_gap_change="苏曼截获篡改波形",
                    payoff_foreshadow=["3号槽的红色根须"],
                    hook="隔离草案写到一半",
                ),
            ],
        )


class FakeWriter:
    def __init__(self):
        self.prompts: list[str] = []

    async def ainvoke(self, prompt):
        self.prompts.append(prompt)
        return f"第{len(self.prompts)}稿正文。" + "失重水珠里漂着红色菌丝。" * 40


class FakeCurator:
    def with_structured_output(self, schema, method=None):
        return self

    async def ainvoke(self, prompt):
        return MemoryBank(chapter_no=1, facts=["林澈偷种嗜血藤", "底舱主阀被锁死"])


class FakeEditor:
    def __init__(self, fail_first: bool = False):
        self.fail_first = fail_first
        self.calls = 0

    def with_structured_output(self, schema, method=None):
        return self

    async def ainvoke(self, prompt):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            return EditorReview(
                passed=False,
                continuity_issues=["林澈在断水后仍能随意取水"],
                revision_instructions="删掉无来源的净水，改为她发现阀门锁死。",
            )
        return EditorReview(passed=True)


def test_orbital_farm_setting_loads():
    setting = load_setting()
    assert setting.id == "orbital_farm"
    assert setting.title == "轨道第7生态舱"
    assert len(setting.characters) == 3
    assert all(character.secret for character in setting.characters)
    assert setting.total_chapters == 4


def test_slow_tide_setting_loads():
    setting = load_slow_tide_setting()
    assert setting.id == "slow_tide"
    assert setting.title == "缓潮"
    assert len(setting.characters) == 2
    assert setting.total_chapters == 4
    assert setting.words_per_chapter == 3000
    assert any("拟人化的恶意" in line for line in setting.style_redlines)
    assert "BE" in setting.extra_instructions or "异化" in setting.extra_instructions


@pytest.mark.asyncio
async def test_novella_pipeline_two_chapters_with_revision(tmp_path):
    setting = load_setting()
    writer = FakeWriter()
    editor = FakeEditor(fail_first=True)
    result = await run_novella(
        setting,
        output_dir=tmp_path,
        chapters=2,
        words_per_chapter=1200,
        architect_model=FakeArchitect(),
        writer_model=writer,
        curator_model=FakeCurator(),
        editor_model=editor,
        max_revisions=1,
    )

    assert len(result.chapters) == 2
    assert result.bible.total_chapters == 2
    assert all(card.word_target == 1200 for card in result.bible.chapters)
    # 第 1 章被打回一次后重写通过（2 次调用），第 2 章直接通过（第 3 次调用）。
    assert result.chapters[0].attempts == 2
    assert result.chapters[1].attempts == 1
    assert len(writer.prompts) == 3
    # 第 2 章 Prompt 必须包含上一章末尾与动态记忆事实。
    assert "上一章结尾原文" in writer.prompts[2]
    assert "林澈偷种嗜血藤" in writer.prompts[2]
    # 被打回后第 2 稿 Prompt 必须包含修改指令。
    assert "林澈在断水后仍能随意取水" in writer.prompts[1]
    # 产物落盘。
    for name in (
        "story_bible.json",
        "story_bible.md",
        "chapter_001.md",
        "chapter_002.md",
        "memory_002.json",
        "review_002.json",
        "full_novel.md",
        "result.json",
    ):
        assert (Path(tmp_path) / name).exists()
    assert "轨道第7生态舱" in result.final_text
