"""章节生产流水线：分镜字数预算 → 逐场 Writer → 局部 Critic → 缝合 → 细节固化 → 存档。

* 逐场渲染：每场只写 600～1200 字甜点区，用 ``prev_tail``（上一场末尾 200 字）保持文气连贯；
* 受控随机特写：命中 ``closeup_card`` 的场次注入「油画特写」指令与安全沙盒，Critic 只盯事实穿帮；
* 局部隔离：单场触发重写只重写当前场，不牵连已完成的其他场次；
* 细节固化：特写场过审后自动抽取静态环境细节写入账本 ``scene_details``，后续分镜自动带上。
"""

from __future__ import annotations

import re

from engine.agents.models import build_model
from engine.config import Settings
from engine.config import settings as default_settings
from engine.director import (
    allocate_word_budget,
    build_beat_sheet,
    collect_locked_details,
)
from engine.ledger import EventLedger
from engine.plugin import StoryPlugin
from engine.render.critic import check_deterministic_facts, review_scene
from engine.render.fallback import safe_chapter_text
from engine.render.selector import build_narrative_context, select_events
from engine.render.writer import write_scene
from engine.rules import RuleBook
from engine.schemas import Chapter, Critique, SceneDraft
from engine.state import WorldState
from engine.story import ChapterMeta, StoryResult

DEFAULT_TOTAL_WORDS = 3500
PREV_TAIL_CHARS = 200

_SENTENCE_SPLIT = re.compile(r"[。！？；\n]+")


def _needs_revision(critique: Critique, is_closeup: bool) -> bool:
    """特写场只对确定性硬事实错误重写（保护自由发挥的灵气）；常规场按审查结论。"""
    if is_closeup:
        return False
    return critique.revision_needed


def _clean_scene_goal(raw: str) -> str:
    """去掉 Director 追加在章节目标末尾的“当前张力”后缀，避免提前剧透终局张力。"""
    return raw.split("；当前张力：")[0].strip()


def _merge_critiques(critiques: list[Critique]) -> Critique:
    if not critiques:
        return Critique()
    if len(critiques) == 1:
        return critiques[0]
    fact_violations: list[str] = []
    warnings: list[str] = []
    continuity: list[str] = []
    consistency: list[str] = []
    feedback: list[str] = []
    hooks: list[str] = []
    scores: list[int] = []
    revision_needed = False
    for index, critique in enumerate(critiques, start=1):
        for item in critique.fact_violations:
            if item not in fact_violations:
                fact_violations.append(item)
        for item in critique.warnings:
            if item not in warnings:
                warnings.append(item)
        for item in critique.continuity_issues:
            if item not in continuity:
                continuity.append(item)
        if critique.quality_score:
            scores.append(critique.quality_score)
        if critique.character_consistency:
            consistency.append(f"第{index}场：{critique.character_consistency}")
        if critique.hook_comment:
            hooks.append(critique.hook_comment)
        if critique.feedback:
            feedback.append(f"第{index}场：{critique.feedback}")
        revision_needed = revision_needed or critique.revision_needed
    return Critique(
        fact_violations=fact_violations,
        warnings=warnings,
        continuity_issues=continuity,
        character_consistency="；".join(consistency),
        quality_score=round(sum(scores) / len(scores)) if scores else 0,
        revision_needed=revision_needed,
        feedback="\n".join(feedback),
        hook_comment="；".join(hooks),
    )


def _extract_static_details(text: str, world: WorldState, limit: int = 2) -> list[str]:
    """从特写场正文里确定性抽取静态环境细节（无人物名、无数字、长度适中）。"""
    names = [character.name for character in world.characters.values() if character.name]
    details: list[str] = []
    for raw in _SENTENCE_SPLIT.split(text):
        sentence = raw.strip(" \t，,、：:\"'“”")
        if not (8 <= len(sentence) <= 60):
            continue
        if any(name in sentence for name in names):
            continue
        if re.search(r"\d", sentence):
            continue
        if sentence in details:
            continue
        details.append(sentence)
        if len(details) >= limit:
            break
    return details


async def generate_chapter(
    story: StoryResult,
    meta: ChapterMeta,
    *,
    ledger: EventLedger | None = None,
    run_id: str = "story_001",
    config: Settings = default_settings,
    writer_model=None,
    critic_model=None,
    max_revisions: int = 2,
    rulebook: RuleBook | None = None,
    plugin: StoryPlugin | None = None,
    total_words: int = DEFAULT_TOTAL_WORDS,
    outline_model=None,
) -> Chapter:
    resolved_plugin = plugin if plugin is not None else story.run.plugin
    if getattr(resolved_plugin, "render_mode", "scene") == "longform":
        from engine.render.longform import generate_chapter_longform

        return await generate_chapter_longform(
            story,
            meta,
            ledger=ledger,
            run_id=run_id,
            config=config,
            writer_model=writer_model,
            critic_model=critic_model,
            outline_model=outline_model,
            max_revisions=max_revisions,
            rulebook=rulebook,
            plugin=resolved_plugin,
            total_words=total_words or 3000,
        )

    # 惰性初始化：只有当 Writer 或 Critic 未注入时才构造真实模型。
    # 这样离线测试/自定义模型场景不会因为缺少 API key 而在 build_model 处失败。
    base_model = None

    def get_base_model():
        nonlocal base_model
        if base_model is None:
            base_model = build_model(config)
        return base_model

    # Writer 默认拿原始 ChatModel，才能 bind_tools 挂载场记只读工具；
    # Critic 默认使用结构化输出。
    writer = writer_model if writer_model is not None else get_base_model()
    critic = (
        critic_model
        if critic_model is not None
        else get_base_model().with_structured_output(
            Critique, method=config.structured_output_mode
        )
    )

    events = [
        event for event in story.run.events if event.event_id in set(meta.event_ids)
    ]
    world: WorldState | None = None
    views: dict | None = None
    if ledger is not None:
        world = ledger.load_snapshot(run_id, meta.tick_end)
        views = ledger.load_view_snapshots(run_id, meta.tick_end)
    world = world or story.run.world
    views = views or story.run.views

    tags = list(getattr(story.run, "scenario_tags", []) or [])
    plugin = plugin if plugin is not None else story.run.plugin
    rules = rulebook or plugin.rulebook
    world_rules = rules.render_for_tags(tags)

    selected = select_events(events, meta.tick_start, meta.tick_end)
    context = build_narrative_context(
        events,
        world,
        views,
        chapter_no=meta.chapter_no,
        tick_start=meta.tick_start,
        tick_end=meta.tick_end,
        scene_goal=meta.scene_goal,
        selected_events=selected,
        all_events=story.run.events,
        world_rules=world_rules,
        plugin=plugin,
    )

    # 1. 时空分镜：优先用模拟阶段产出的 beat_sheet；没有则现算一份。
    beat_sheet = meta.beat_sheet
    if beat_sheet is None:
        beat_sheet = build_beat_sheet(
            world,
            views,
            story.run.events,
            chapter_no=meta.chapter_no,
            tick_start=meta.tick_start,
            tick_end=meta.tick_end,
            goal=meta.scene_goal,
            locked_details=collect_locked_details(ledger, run_id),
            plugin=plugin,
        )
        meta.beat_sheet = beat_sheet

    # 2. 篇幅预算 + 受控随机特写（固定 seed 可复现）。
    seed = int(getattr(story.run, "seed", 0) or 0)
    allocate_word_budget(
        beat_sheet,
        total_words=total_words,
        seed=seed,
        closeup_cards=plugin.closeup_cards(),
        probability=plugin.closeup_probability(),
    )

    # 3. 逐场渲染 + 局部 Critic + 4. 特写细节固化。
    event_lookup = {event.event_id: event for event in events}
    first_drafts: list[str] = []
    final_texts: list[str] = []
    scene_critiques: list[Critique] = []
    prev_tail = ""
    title = ""

    for scene in beat_sheet.scenes:
        scene_events = sorted(
            (
                event_lookup[event_id]
                for event_id in scene.source_event_ids
                if event_id in event_lookup
            ),
            key=lambda e: e.sequence_id,
        )
        if not scene.source_event_ids:
            scene_events = list(selected)
        # 逐场上下文：取该场时间点的世界/视角快照，避免把“终局事实”提前泄露给前场，
        # 也避免 LLM Critic 拿终局状态去挑前场的错（如开春场景不许出现“已秋收”）。
        scene_world = world
        scene_views = views
        if ledger is not None:
            snap_world = ledger.load_snapshot(run_id, scene.tick_end)
            snap_views = ledger.load_view_snapshots(run_id, scene.tick_end)
            if snap_world is not None:
                scene_world = snap_world
            if snap_views:
                scene_views = snap_views
        scene_goal = _clean_scene_goal(scene.goal or meta.scene_goal) or meta.scene_goal
        scene_context = build_narrative_context(
            events,
            scene_world,
            scene_views,
            chapter_no=meta.chapter_no,
            tick_start=meta.tick_start,
            tick_end=scene.tick_end,
            scene_goal=scene_goal,
            selected_events=scene_events or selected,
            all_events=story.run.events,
            world_rules=world_rules,
            plugin=plugin,
        )
        scene_context = scene_context.model_copy(
            update={
                "relevant_characters": scene.present_characters
                or scene_context.relevant_characters
            }
        )
        if ledger is not None and run_id:
            fresh = collect_locked_details(ledger, run_id).get(scene.location_id, [])
            for detail in fresh:
                if detail not in scene.locked_details:
                    scene.locked_details.append(detail)
        is_closeup = scene.closeup_card is not None

        draft = await write_scene(
            scene_context,
            scene_events,
            scene_world,
            model=writer,
            config=config,
            ledger=ledger,
            run_id=run_id,
            chapter_no=meta.chapter_no,
            rulebook=rules,
            active_tags=tags,
            tick=scene.tick_end,
            plugin=plugin,
            target_words=scene.target_words,
            prev_tail=prev_tail,
            closeup_card=scene.closeup_card,
            scene_goal=scene_context.scene_goal,
            locked_details=list(scene.locked_details),
        )
        if not title:
            title = draft.title
        first_drafts.append(draft.text)
        hard, _soft = check_deterministic_facts(
            draft.text,
            scene_context,
            scene_world,
            plugin,
            require_character=not is_closeup,
        )
        critique = await review_scene(
            scene_context,
            draft,
            scene_world,
            model=critic,
            config=config,
            plugin=plugin,
            relax_character_presence=is_closeup,
        )

        revisions = 0
        allowed = scene_context.allowed_amounts
        while (hard or _needs_revision(critique, is_closeup)) and revisions < max_revisions:
            feedback = critique.feedback or "；".join(hard)
            if hard:
                feedback = (
                    "必须整句删除并重写以下事实错误：" + "；".join(hard)
                    + f"\n允许出现的数额仅限 {allowed}；任何其它数字（含中文数字）都必须删掉。"
                    + "\n只重写本场正文，不要牵连其他场次。\n" + feedback
                )
            if critique.warnings:
                feedback += "\n（软性提醒，可顺手润色，不必为此改写事实）：" + "；".join(
                    critique.warnings
                )
            draft = await write_scene(
                scene_context,
                scene_events,
                scene_world,
                model=writer,
                config=config,
                feedback=feedback,
                ledger=ledger,
                run_id=run_id,
                chapter_no=meta.chapter_no,
                rulebook=rules,
                active_tags=tags,
                tick=scene.tick_end,
                plugin=plugin,
                target_words=scene.target_words,
                prev_tail=prev_tail,
                closeup_card=scene.closeup_card,
                scene_goal=scene_context.scene_goal,
                locked_details=list(scene.locked_details),
            )
            hard, _soft = check_deterministic_facts(
                draft.text,
                scene_context,
                scene_world,
                plugin,
                require_character=not is_closeup,
            )
            critique = await review_scene(
                scene_context,
                draft,
                scene_world,
                model=critic,
                config=config,
                plugin=plugin,
                relax_character_presence=is_closeup,
            )
            revisions += 1

        if hard:
            # 事实硬门（只兜底本场）：宁可牺牲文笔，也不让编造的事实进入成品。
            draft = SceneDraft(
                title=draft.title or f"第{meta.chapter_no}章 记事",
                text=safe_chapter_text(
                    scene_context, scene_events or selected, scene_world, plugin=plugin
                ),
            )
            critique = await review_scene(
                scene_context,
                draft,
                scene_world,
                model=critic,
                config=config,
                plugin=plugin,
                relax_character_presence=is_closeup,
            )

        if not title and draft.title:
            title = draft.title
        scene_text = draft.text.strip()
        final_texts.append(scene_text)
        scene_critiques.append(critique)

        # 4. 细节固化：特写场过审后把新产生的静态环境细节锁进账本，后续不得矛盾。
        if is_closeup and ledger is not None and run_id:
            for detail in _extract_static_details(scene_text, scene_world):
                if detail not in scene.locked_details:
                    scene.locked_details.append(detail)
                    ledger.add_scene_detail(
                        run_id, scene.location_id, detail, meta.chapter_no
                    )
            beat_sheet.locked_details[scene.location_id] = list(scene.locked_details)

        prev_tail = scene_text[-PREV_TAIL_CHARS:]

    draft_text = "\n\n".join(part.strip() for part in first_drafts if part.strip())
    final_text = "\n\n".join(part for part in final_texts if part)
    critique = _merge_critiques(scene_critiques)
    title = re.sub(r"^第\s*\d+\s*章\s*", "", title).strip() or f"第{meta.chapter_no}章"
    chapter = Chapter(
        chapter_no=meta.chapter_no,
        title=title,
        tick_start=meta.tick_start,
        tick_end=meta.tick_end,
        event_ids=[event.event_id for event in selected],
        scene_goal=meta.scene_goal,
        draft_text=draft_text,
        text=final_text,
        critique=critique,
    )
    if ledger is not None:
        # 保存完整 NarrativeContext 快照（不再写 context_json=None）。
        ledger.save_scene(run_id, chapter, context)
    return chapter
