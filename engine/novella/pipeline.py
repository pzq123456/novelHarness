"""中长篇轻量生成流水线：Architect → (Chapter Writer → Memory Curator → Editor) × N 章。

设计原则：
* 不再逐 tick 模拟或按场景碎切正文；每章由 Chapter Writer 一气呵成写完约 2500～3000 字。
* 连续性不靠死板账本，而靠 Memory Curator 每章自主提炼 3～6 条核心事实、维护 6～15 条动态记忆。
* Editor 只做主编级轻审：揪出吃书 / 人设崩塌 / 未完成分章任务才打回，最多重写 ``max_revisions`` 次。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from engine.agents.models import build_model
from engine.config import Settings
from engine.config import settings as default_settings
from engine.novella.prompts import (
    build_architect_prompt,
    build_chapter_writer_prompt,
    build_editor_prompt,
    build_memory_curator_prompt,
)
from engine.novella.schemas import (
    ChapterArtifact,
    ChapterCard,
    EditorReview,
    MemoryBank,
    NovellaResult,
    NovellaSetting,
    StoryBible,
)

PREV_TAIL_CHARS = 600


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return str(content)


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _parse_json_text(text: str) -> dict[str, Any]:
    cleaned = _strip_code_fence(text)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        data = None
        for index, char in enumerate(cleaned):
            if char != "{":
                continue
            try:
                candidate, _ = decoder.raw_decode(cleaned[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                data = candidate
                break
        if data is None:
            raise ValueError("模型输出不是合法 JSON 对象") from None
    if not isinstance(data, dict):
        raise TypeError("模型输出必须是 JSON 对象")
    return data


def _coerce_structured(response: Any, schema: type[BaseModel]) -> BaseModel:
    if isinstance(response, schema):
        return response
    if isinstance(response, dict):
        return schema.model_validate(response)
    content = getattr(response, "content", response)
    return schema.model_validate(_parse_json_text(_message_text(content)))


async def call_text(model: Any, prompt: str) -> str:
    response = await model.ainvoke(prompt)
    if isinstance(response, str):
        return response
    content = getattr(response, "content", response)
    return _message_text(content)


async def call_structured(
    model: Any, schema: type[BaseModel], prompt: str, config: Settings
) -> Any:
    structured = model
    if hasattr(model, "with_structured_output"):
        try:
            structured = model.with_structured_output(
                schema, method=config.structured_output_mode
            )
        except TypeError:
            structured = model.with_structured_output(schema)
    response = await structured.ainvoke(prompt)
    return _coerce_structured(response, schema)


def clean_chapter_text(raw: str) -> str:
    """清理模型偶发输出的代码围栏 / Markdown 标题 / 章节标题行。"""
    text = _strip_code_fence(raw)
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines:
        first = lines[0].strip()
        if (
            first.startswith("#")
            or (re.match(r"^第\s*[0-9零一二三四五六七八九十百]+\s*章", first) and len(first) <= 40)
        ):
            lines.pop(0)
    return "\n".join(lines).strip()


def normalize_bible(
    bible: StoryBible,
    setting: NovellaSetting,
    *,
    total_chapters: int,
    words_per_chapter: int,
) -> StoryBible:
    """对齐章数与字数目标，按 chapter_no 排序并补齐缺章占位卡。"""
    cards = sorted(bible.chapters, key=lambda card: card.chapter_no)
    by_no: dict[int, ChapterCard] = {}
    for index, card in enumerate(cards, start=1):
        chapter_no = card.chapter_no if card.chapter_no > 0 else index
        by_no.setdefault(chapter_no, card)
    normalized: list[ChapterCard] = []
    for chapter_no in range(1, total_chapters + 1):
        card = by_no.get(chapter_no)
        if card is None:
            card = ChapterCard(
                chapter_no=chapter_no,
                title=f"第{chapter_no}章",
                chapter_goal="承接上章钩子继续推进核心冲突",
                turn="局势进一步恶化，人物被迫做出更极端的抉择",
                info_gap_change="新的信息差被揭开或被误判",
                hook="留下必须回应的新悬念",
            )
        normalized.append(
            card.model_copy(
                update={
                    "chapter_no": chapter_no,
                    "word_target": words_per_chapter,
                }
            )
        )
    return bible.model_copy(
        update={
            "title": bible.title or setting.title,
            "total_chapters": total_chapters,
            "total_words_target": total_chapters * words_per_chapter,
            "chapters": normalized,
        }
    )


async def generate_bible(
    setting: NovellaSetting,
    *,
    total_chapters: int,
    words_per_chapter: int,
    model: Any,
    config: Settings,
) -> StoryBible:
    prompt = build_architect_prompt(
        setting,
        total_chapters=total_chapters,
        words_per_chapter=words_per_chapter,
    )
    bible = await call_structured(model, StoryBible, prompt, config)
    return normalize_bible(
        bible,
        setting,
        total_chapters=total_chapters,
        words_per_chapter=words_per_chapter,
    )


async def curate_memory(
    card: ChapterCard,
    chapter_text: str,
    old_memory: MemoryBank,
    *,
    model: Any,
    config: Settings,
) -> MemoryBank:
    prompt = build_memory_curator_prompt(card, chapter_text, old_memory)
    memory = await call_structured(model, MemoryBank, prompt, config)
    facts = [str(fact).strip() for fact in memory.facts if str(fact).strip()]
    if not facts:
        facts = list(old_memory.facts)
    return MemoryBank(chapter_no=card.chapter_no, facts=facts)


async def edit_chapter(
    card: ChapterCard,
    chapter_text: str,
    memory: MemoryBank,
    bible: StoryBible,
    *,
    model: Any,
    config: Settings,
    setting: NovellaSetting | None = None,
) -> EditorReview:
    prompt = build_editor_prompt(card, chapter_text, memory, bible, setting=setting)
    return await call_structured(model, EditorReview, prompt, config)


def _write_json(path: Path, payload: Any) -> None:
    if hasattr(payload, "model_dump"):
        payload = payload.model_dump(mode="json")
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _bible_markdown(bible: StoryBible) -> str:
    lines = [
        f"# {bible.title}",
        "",
        f"- 一句话故事：{bible.logline}",
        f"- 核心设定：{bible.premise}",
        f"- 主题：{bible.theme}",
        f"- 篇幅：{bible.total_chapters} 章 / 约 {bible.total_words_target} 字",
        f"- 终局反转：{bible.ending_twist}",
        "",
        "## 世界规则",
        *(f"- {rule}" for rule in bible.world_rules),
        "",
        "## 人物圣经",
    ]
    for character in bible.characters:
        lines += [
            f"### {character.name}（{character.role}）",
            f"- 表面形象：{character.public_face}",
            f"- 核心欲望：{character.desire}",
            f"- 隐藏秘密：{character.secret}",
            f"- 错误认知：{character.misbelief}",
            f"- 精神压力点：{character.pressure_point}",
            f"- 人物弧光：{character.arc}",
        ]
    lines += ["", "## 分章卡"]
    for card in bible.chapters:
        lines += ["", card.render()]
    return "\n".join(lines) + "\n"


async def run_novella(
    setting: NovellaSetting,
    *,
    output_dir: str | Path,
    chapters: int | None = None,
    words_per_chapter: int | None = None,
    config: Settings = default_settings,
    architect_model: Any = None,
    writer_model: Any = None,
    curator_model: Any = None,
    editor_model: Any = None,
    max_revisions: int = 1,
    progress: Callable[[str], None] | None = None,
) -> NovellaResult:
    """一键生成中长篇：Architect 规划 → 逐章 Writer / Curator / Editor 循环。"""
    total_chapters = int(chapters or setting.total_chapters)
    words = int(words_per_chapter or setting.words_per_chapter)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def report(message: str) -> None:
        if progress is not None:
            progress(message)

    base_model = None

    def get_base():
        nonlocal base_model
        if base_model is None:
            base_model = build_model(config)
        return base_model

    architect_llm = architect_model if architect_model is not None else get_base()
    writer_llm = writer_model if writer_model is not None else get_base()
    curator_llm = curator_model if curator_model is not None else get_base()
    editor_llm = editor_model if editor_model is not None else get_base()

    report(f"[Architect] 规划 {total_chapters} 章 / 每章约 {words} 字……")
    bible = await generate_bible(
        setting,
        total_chapters=total_chapters,
        words_per_chapter=words,
        model=architect_llm,
        config=config,
    )
    _write_json(out_dir / "story_bible.json", bible)
    (out_dir / "story_bible.md").write_text(_bible_markdown(bible), encoding="utf-8")
    report(f"[Architect] 《{bible.title}》大纲完成，终局反转：{bible.ending_twist}")

    memory = MemoryBank(chapter_no=0, facts=[])
    prev_tail = ""
    artifacts: list[ChapterArtifact] = []

    for card in bible.chapters:
        attempts = 0
        revision_feedback = ""
        chapter_text = ""
        candidate_memory = memory
        review = EditorReview()
        while True:
            attempts += 1
            prompt = build_chapter_writer_prompt(
                bible,
                card,
                memory,
                prev_tail,
                setting,
                revision_feedback=revision_feedback,
            )
            report(
                f"[Writer] 第{card.chapter_no}章《{card.title}》第 {attempts} 稿……"
            )
            raw = await call_text(writer_llm, prompt)
            chapter_text = clean_chapter_text(raw)
            if not chapter_text:
                raise RuntimeError(f"第 {card.chapter_no} 章 Writer 返回空正文")
            report(f"[Memory Curator] 提炼第{card.chapter_no}章核心记忆……")
            candidate_memory = await curate_memory(
                card,
                chapter_text,
                memory,
                model=curator_llm,
                config=config,
            )
            report(f"[Editor] 审读第{card.chapter_no}章……")
            review = await edit_chapter(
                card,
                chapter_text,
                candidate_memory,
                bible,
                model=editor_llm,
                config=config,
                setting=setting,
            )
            if review.passed:
                break
            if attempts > max_revisions:
                report(
                    f"[Editor] 第{card.chapter_no}章达到最大修订次数，保留当前稿并记录问题。"
                )
                break
            revision_feedback = review.render_notes() or review.revision_instructions
            if not revision_feedback.strip():
                break
            report(
                f"[Editor] 第{card.chapter_no}章未通过（{revision_feedback}），"
                f"带修改指令重写……"
            )

        memory = candidate_memory
        artifact = ChapterArtifact(
            chapter_no=card.chapter_no,
            title=card.title,
            text=chapter_text,
            word_count=len(re.sub(r"\s+", "", chapter_text)),
            attempts=attempts,
            memory=candidate_memory,
            review=review,
        )
        artifacts.append(artifact)
        (out_dir / f"chapter_{card.chapter_no:03d}.md").write_text(
            f"# 第{card.chapter_no}章 {card.title}\n\n{chapter_text}\n",
            encoding="utf-8",
        )
        _write_json(out_dir / f"memory_{card.chapter_no:03d}.json", candidate_memory)
        _write_json(out_dir / f"review_{card.chapter_no:03d}.json", review)
        prev_tail = chapter_text[-PREV_TAIL_CHARS:]
        report(
            f"[Done] 第{card.chapter_no}章完成：{artifact.word_count} 字，"
            f"记忆库 {len(memory.facts)} 条，Editor={'通过' if review.passed else '带问题保留'}"
        )

    parts = [
        f"# {bible.title}\n\n> {bible.logline}\n"
    ]
    for artifact in artifacts:
        parts.append(
            f"## 第{artifact.chapter_no}章 {artifact.title}\n\n{artifact.text}"
        )
    final_text = "\n\n".join(parts) + "\n"
    (out_dir / "full_novel.md").write_text(final_text, encoding="utf-8")

    result = NovellaResult(
        setting_id=setting.id,
        title=bible.title,
        bible=bible,
        chapters=artifacts,
        final_text=final_text,
        output_dir=str(out_dir),
        meta={
            "model": config.model_name,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "chapters": total_chapters,
            "words_per_chapter": words,
            "total_chars": sum(artifact.word_count for artifact in artifacts),
        },
    )
    _write_json(out_dir / "result.json", result)
    return result
