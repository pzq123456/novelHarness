"""Python 主循环：固定脚本（里程碑 1）与 LLM 决策（里程碑 2）共用同一状态机。

世界时间、角色激活顺序、事件提交、资源仲裁和状态更新始终由 Python 掌握；
LangGraph 只在需要推理时被调用，仅负责"提出行动意图"。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from engine.config import Settings
from engine.config import settings as default_settings
from engine.context import build_character_context
from engine.events import event_for_model_failure
from engine.ledger import EventLedger
from engine.scenario import LoadedScenario
from engine.schemas import ActionProposal, CharacterContext
from engine.session import RunResult, SimulationSession, TickRecord

__all__ = [
    "RunResult",
    "ScheduledAction",
    "TickRecord",
    "run_llm_simulation",
    "run_simulation",
]


@dataclass
class ScheduledAction:
    """固定脚本中的一个行动 + 生成事件时附加的 payload。"""

    proposal: ActionProposal
    payload: dict[str, Any] = field(default_factory=dict)


def run_simulation(
    scenario: LoadedScenario,
    script: dict[int, list[ScheduledAction]],
    *,
    max_ticks: int = 5,
    order: list[str] | None = None,
    settlement_tick: int | None = None,
    ledger: EventLedger | None = None,
    run_id: str = "run_001",
) -> RunResult:
    """里程碑 1：跑固定脚本。不调用任何 LLM。"""
    session = SimulationSession(
        scenario,
        ledger=ledger,
        run_id=run_id,
        max_ticks=max_ticks,
        settlement_tick=settlement_tick,
    )
    session.start()
    for tick in range(max_ticks):
        session.begin_tick(tick)
        scheduled = script.get(tick, [])
        record, _ = session.process_proposals(
            [entry.proposal for entry in scheduled],
            order=order,
            payload_overrides={entry.proposal.id: entry.payload for entry in scheduled},
        )
        record.settled = session.settle(tick)
        session.save_tick(record)
    return session.finish()


async def _decide_tick(
    session: SimulationSession,
    actor_ids: list[str],
    tick: int,
    decide_fn: Callable[[CharacterContext], Awaitable[ActionProposal]],
) -> tuple[list[ActionProposal], dict[str, CharacterContext]]:
    """一个 Tick 的角色决策：每个角色独立 context，一次 Graph 调用。"""
    proposals: list[ActionProposal] = []
    contexts: dict[str, CharacterContext] = {}
    for character_id in actor_ids:
        proposal_id = f"prop_{session.run_id}_t{tick}_{character_id}"
        context = build_character_context(
            session.world,
            character_id,
            session.views,
            session.events,
            tick=tick,
            proposal_id=proposal_id,
            plugin=session.plugin,
        )
        try:
            proposal = await decide_fn(context)
        except Exception as exc:  # noqa: BLE001 - 模型故障必须被隔离，不能破坏账本
            session.commit(
                event_for_model_failure(
                    sequence_id=session.world.next_sequence_id,
                    world_time=session.world.world_time,
                    character_id=character_id,
                    error=f"{type(exc).__name__}: {exc}",
                    causation_id=session.last_event_id,
                )
            )
            continue
        proposals.append(proposal)
        contexts[proposal.id] = context
    return proposals, contexts


def _record_decisions(
    session: SimulationSession,
    contexts: dict[str, CharacterContext],
    decisions: list[tuple[ActionProposal, Any]],
    config: Settings,
) -> None:
    for proposal, result in decisions:
        context = contexts.get(proposal.id)
        if context is not None:
            session.record_decision(
                context,
                proposal,
                result,
                model_name=config.model_name,
                prompt_version=config.prompt_version,
            )


async def run_llm_simulation(
    scenario: LoadedScenario,
    *,
    actor_ids: list[str] | None = None,
    max_ticks: int = 5,
    order: list[str] | None = None,
    settlement_tick: int | None = None,
    ledger: EventLedger | None = None,
    run_id: str = "run_llm_001",
    config: Settings = default_settings,
    model: Any | None = None,
    decider: Callable[[CharacterContext], Awaitable[ActionProposal]] | None = None,
) -> RunResult:
    """里程碑 2：由 Character Graph 为每个角色生成意图，Python 负责其余一切。

    模型调用失败只记入 ModelCallFailed 事件，不产生 ActionProposal、
    不写账本行动、不修改世界状态。
    """
    from engine.agents.character import decide

    async def default_decider(context: CharacterContext) -> ActionProposal:
        return await decide(context, model=model, config=config, plugin=scenario.plugin)

    decide_fn = decider or default_decider
    session = SimulationSession(
        scenario,
        ledger=ledger,
        run_id=run_id,
        max_ticks=max_ticks,
        settlement_tick=settlement_tick,
    )
    session.start()
    selected = actor_ids if actor_ids is not None else sorted(scenario.world.characters)

    for tick in range(max_ticks):
        session.begin_tick(tick)
        proposals, contexts = await _decide_tick(session, selected, tick, decide_fn)
        record, decisions = session.process_proposals(proposals, order=order)
        _record_decisions(session, contexts, decisions, config)
        record.settled = session.settle(tick)
        session.save_tick(record)

    return session.finish()
