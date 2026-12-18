"""多章故事模拟：Director 选角 + 角色决策 + 拍卖结算，事实全部落账。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from agents.character import decide
from agents.director import build_plot_seed, direct
from app.config import Settings
from app.config import settings as default_settings
from domain.schemas import ActionProposal, CharacterContext, Direction
from scenarios.qingyun_market.scenario import LoadedScenario
from simulation.runner import _decide_tick, _record_decisions
from simulation.session import RunResult, SimulationSession
from world.ledger import EventLedger


@dataclass
class ChapterMeta:
    chapter_no: int
    tick_start: int
    tick_end: int
    scene_goal: str
    event_ids: list[str] = field(default_factory=list)
    directions: list[Direction] = field(default_factory=list)
    proposal_ids: list[str] = field(default_factory=list)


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
        return await decide(context, model=model, config=config)

    decide_fn = decider or default_decider
    max_ticks = chapters * ticks_per_chapter
    session = SimulationSession(
        scenario,
        ledger=ledger,
        run_id=run_id,
        max_ticks=max_ticks,
        settlement_tick=ticks_per_chapter - 1,
        settle_item_id="foundation_pill",
    )
    session.start()

    chapter_metas: list[ChapterMeta] = []
    for chapter_no in range(1, chapters + 1):
        event_start = len(session.events)
        proposal_ids: list[str] = []
        directions: list[Direction] = []
        seed_committed = False

        for offset in range(ticks_per_chapter):
            tick = (chapter_no - 1) * ticks_per_chapter + offset
            direction = direct(
                session.world,
                session.views,
                session.events,
                chapter_no=chapter_no,
                tick=tick,
            )
            directions.append(direction)

            if direction.plot_seed and not seed_committed:
                seed = build_plot_seed(
                    direction.plot_seed,
                    session.world,
                    tick=tick,
                    sequence_id=session.world.next_sequence_id,
                    causation_id=session.last_event_id,
                )
                if seed is not None:
                    session.commit(seed)
                    seed_committed = True

            proposals, contexts = await _decide_tick(session, direction.actor_ids, tick, decide_fn)
            proposal_ids.extend(p.id for p in proposals)
            record, decisions = session.process_proposals(proposals)
            _record_decisions(session, contexts, decisions, config)
            record.settled = session.settle(tick)
            session.save_tick(record)

        chapter_metas.append(
            ChapterMeta(
                chapter_no=chapter_no,
                tick_start=(chapter_no - 1) * ticks_per_chapter,
                tick_end=chapter_no * ticks_per_chapter - 1,
                scene_goal=directions[-1].scene_goal,
                event_ids=[e.event_id for e in session.events[event_start:]],
                directions=directions,
                proposal_ids=proposal_ids,
            )
        )

    return StoryResult(run=session.finish(), chapters=chapter_metas)
