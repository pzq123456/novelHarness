"""章节生产流水线：选事件 → 组上下文 → Writer → Critic → 必要时重写 → 存档。"""

from __future__ import annotations

import re

from agents.models import build_model
from app.config import Settings
from app.config import settings as default_settings
from domain.schemas import Chapter, Critique, SceneDraft
from narrative.critic import review_scene
from narrative.fallback import safe_chapter_text
from narrative.selector import build_narrative_context, select_events
from narrative.writer import write_scene
from simulation.story import ChapterMeta, StoryResult
from world.ledger import EventLedger
from world.state import WorldState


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
) -> Chapter:
    base_model = build_model(config)
    writer = writer_model or base_model.with_structured_output(
        SceneDraft, method=config.structured_output_mode
    )
    critic = critic_model or base_model.with_structured_output(
        Critique, method=config.structured_output_mode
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
    )

    draft = await write_scene(context, selected, world, model=writer, config=config)
    critique = await review_scene(context, draft, world, model=critic, config=config)

    draft_text = draft.text
    revisions = 0
    allowed = context.allowed_amounts
    while critique.revision_needed and revisions < max_revisions:
        feedback = critique.feedback or "；".join(critique.fact_violations)
        if critique.fact_violations:
            feedback = (
                "必须整句删除并重写以下事实错误：" + "；".join(critique.fact_violations)
                + f"\n允许出现的灵石数额仅限 {allowed}；任何其它数字（含中文数字）都必须删掉。"
                + "\n" + feedback
            )
        draft = await write_scene(
            context,
            selected,
            world,
            model=writer,
            config=config,
            feedback=feedback,
        )
        critique = await review_scene(context, draft, world, model=critic, config=config)
        revisions += 1

    if critique.fact_violations:
        # 事实硬门：宁可牺牲文笔，也不让编造的事实进入成品。
        draft = SceneDraft(
            title=f"第{meta.chapter_no}章 记事",
            text=safe_chapter_text(context, selected, world),
        )
        critique = await review_scene(context, draft, world, model=critic, config=config)

    title = re.sub(r"^第\s*\d+\s*章\s*", "", draft.title).strip() or f"第{meta.chapter_no}章"
    chapter = Chapter(
        chapter_no=meta.chapter_no,
        title=title,
        tick_start=meta.tick_start,
        tick_end=meta.tick_end,
        event_ids=[event.event_id for event in selected],
        scene_goal=meta.scene_goal,
        draft_text=draft_text,
        text=draft.text,
        critique=critique,
    )
    if ledger is not None:
        ledger.save_scene(run_id, chapter)
    return chapter
