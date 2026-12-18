"""多章故事模拟：Director 选角 + 角色决策 + 题材结算，事实全部落账。

零 LLM 的 Quest DAG / Storylet（来自插件的 ``story_graph.yaml``）决定相位目标与
剧情种子；每章结束时用 ``build_beat_sheet`` 产出该章的时空分镜草案。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from engine.agents.character import decide
from engine.config import Settings
from engine.config import settings as default_settings
from engine.director import build_beat_sheet, collect_locked_details, direct
from engine.ledger import EventLedger
from engine.runner import _decide_tick, _record_decisions
from engine.scenario import LoadedScenario
from engine.schemas import ActionProposal, ChapterBeatSheet, CharacterContext, Direction
from engine.session import RunResult, SimulationSession
from engine.storylet import StoryContext, StoryletEngine


@dataclass
class ChapterMeta:
    chapter_no: int
    tick_start: int
    tick_end: int
    scene_goal: str
    event_ids: list[str] = field(default_factory=list)
    directions: list[Direction] = field(default_factory=list)
    proposal_ids: list[str] = field(default_factory=list)
    phase_id: str = ""
    storylet_ids: list[str] = field(default_factory=list)
    beat_sheet: ChapterBeatSheet | None = None


@dataclass
class StoryResult:
    run: RunResult
    chapters: list[ChapterMeta]


async def run_story(
    scenario: LoadedScenario,
    *,
    chapters: int = 5,
    ticks_per_chapter: int = 3,
    ledger: EventLedger | None = None,
    run_id: str = "story_001",
    config: Settings = default_settings,
    model: Any | None = None,
    decider: Callable[[CharacterContext], Awaitable[ActionProposal]] | None = None,
) -> StoryResult:
    """跑通 3～5 章所需的事实层：每章由 Director 决定激活谁与是否注入种子。"""

    async def default_decider(context: CharacterContext) -> ActionProposal:
        return await decide(context, model=model, config=config, plugin=scenario.plugin)

    decide_fn = decider or default_decider
    plugin = scenario.plugin
    graph = plugin.story_graph
    storylet_engine = StoryletEngine(graph, seed=scenario.seed) if graph is not None else None

    max_ticks = chapters * ticks_per_chapter
    session = SimulationSession(
        scenario,
        ledger=ledger,
        run_id=run_id,
        max_ticks=max_ticks,
        settlement_tick=ticks_per_chapter - 1,
        plugin=plugin,
    )
    session.start()

    chapter_metas: list[ChapterMeta] = []
    for chapter_no in range(1, chapters + 1):
        event_start = len(session.events)
        tick_start = (chapter_no - 1) * ticks_per_chapter
        tick_end = chapter_no * ticks_per_chapter - 1
        proposal_ids: list[str] = []
        directions: list[Direction] = []
        seed_committed = False
        drawn_storylets: list[str] = []

        for offset in range(ticks_per_chapter):
            tick = tick_start + offset
            session.begin_tick(tick)
            ctx = StoryContext(
                world=session.world,
                views=session.views,
                events=session.events,
                chapter_no=chapter_no,
                tick=tick,
            )
            direction = direct(
                session.world,
                session.views,
                session.events,
                chapter_no=chapter_no,
                tick=tick,
                plugin=plugin,
                storylet_engine=storylet_engine,
            )
            directions.append(direction)

            if (
                direction.plot_seed
                and not seed_committed
                and storylet_engine is not None
            ):
                card = storylet_engine.draw(ctx)
                if card is not None and card.event:
                    seed = storylet_engine.build_event(
                        card,
                        ctx,
                        sequence_id=session.world.next_sequence_id,
                        causation_id=session.last_event_id,
                    )
                    if seed is not None:
                        session.commit(seed)
                        seed_committed = True
                        drawn_storylets.append(card.id)

            proposals, contexts = await _decide_tick(session, direction.actor_ids, tick, decide_fn)
            proposal_ids.extend(p.id for p in proposals)
            record, decisions = session.process_proposals(proposals)
            _record_decisions(session, contexts, decisions, config)
            record.settled = session.settle(tick)
            session.save_tick(record)

        scene_goal = directions[-1].scene_goal
        beat_sheet = build_beat_sheet(
            session.world,
            session.views,
            session.events,
            chapter_no=chapter_no,
            tick_start=tick_start,
            tick_end=tick_end,
            goal=scene_goal,
            phase_id=storylet_engine.current_id if storylet_engine is not None else "",
            locked_details=collect_locked_details(ledger, run_id),
            plugin=plugin,
            storylet_engine=storylet_engine,
        )
        chapter_metas.append(
            ChapterMeta(
                chapter_no=chapter_no,
                tick_start=tick_start,
                tick_end=tick_end,
                scene_goal=scene_goal,
                event_ids=[e.event_id for e in session.events[event_start:]],
                directions=directions,
                proposal_ids=proposal_ids,
                phase_id=storylet_engine.current_id if storylet_engine is not None else "",
                storylet_ids=drawn_storylets,
                beat_sheet=beat_sheet,
            )
        )

    return StoryResult(run=session.finish(), chapters=chapter_metas)
