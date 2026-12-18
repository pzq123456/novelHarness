"""主循环共享状态机：固定脚本与 LLM 决策共用同一套提交/仲裁/结算逻辑。

关键顺序不变：先持久化事件，再投影世界状态，最后更新角色视角。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from domain.events import (
    event_for_action,
    event_for_announcement,
    event_for_rejection,
    event_for_settlement,
)
from domain.schemas import (
    ActionProposal,
    CharacterContext,
    CharacterView,
    DecisionTrace,
    ValidationResult,
    WorldEvent,
)
from scenarios.qingyun_market.scenario import LoadedScenario
from world.ledger import EventLedger
from world.perception import project_event
from world.reducer import apply_event
from world.state import WorldState
from world.validator import arbitrate_actions, validate_action, validate_settlement


@dataclass
class TickRecord:
    tick: int
    proposals: list[ActionProposal]
    accepted: list[WorldEvent]
    rejected: list[WorldEvent]
    settled: list[WorldEvent]


@dataclass
class RunResult:
    run_id: str
    world: WorldState
    views: dict[str, CharacterView]
    events: list[WorldEvent]
    ticks: list[TickRecord]
    traces: list[DecisionTrace] = field(default_factory=list)


class SimulationSession:
    def __init__(
        self,
        scenario: LoadedScenario,
        *,
        ledger: EventLedger | None = None,
        run_id: str = "run_001",
        max_ticks: int = 5,
        settlement_tick: int = 4,
        settle_item_id: str = "foundation_pill",
    ) -> None:
        self.scenario = scenario
        self.ledger = ledger
        self.run_id = run_id
        self.max_ticks = max_ticks
        self.settlement_tick = settlement_tick
        self.settle_item_id = settle_item_id

        self.world = scenario.world.copy()
        self.views = {cid: view.model_copy(deep=True) for cid, view in scenario.views.items()}
        self.events: list[WorldEvent] = []
        self.ticks: list[TickRecord] = []
        self.traces: list[DecisionTrace] = []
        self.last_event_id: str | None = None

    def start(self) -> None:
        if self.ledger is not None:
            self.ledger.create_run(
                self.run_id, self.scenario.id, self.scenario.seed, self.max_ticks
            )
        item = self.world.items[self.settle_item_id]
        self.commit(
            event_for_announcement(
                sequence_id=self.world.next_sequence_id,
                world_time=self.world.world_time,
                item_id=self.settle_item_id,
                location_id=item.location_id or "",  # type: ignore[arg-type]
                starting_price=item.price,
            )
        )

    def commit(self, event: WorldEvent) -> None:
        if self.ledger is not None:
            self.ledger.append(self.run_id, event)
        self.world = apply_event(self.world, event)
        self.views = project_event(event, self.world, self.views)
        self.events.append(event)
        self.last_event_id = event.event_id

    def set_tick(self, tick: int) -> None:
        self.world.world_time = tick

    def process_proposals(
        self,
        proposals: list[ActionProposal],
        *,
        order: list[str] | None = None,
        payload_overrides: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[TickRecord, list[tuple[ActionProposal, ValidationResult]]]:
        """顺序仲裁 + 逐个重新校验；返回本 Tick 记录与全部校验结果。"""
        overrides = payload_overrides or {}
        ordered = arbitrate_actions(proposals, order)
        accepted: list[WorldEvent] = []
        rejected: list[WorldEvent] = []
        decisions: list[tuple[ActionProposal, ValidationResult]] = []

        for proposal in ordered:
            result = validate_action(proposal, self.world)
            decisions.append((proposal, result))
            actor = self.world.characters.get(proposal.actor_id)
            common = {
                "sequence_id": self.world.next_sequence_id,
                "world_time": self.world.world_time,
                "location_id": actor.location_id if actor else None,
                "causation_id": self.last_event_id,
            }
            if result.accepted:
                event = event_for_action(
                    proposal,
                    result,
                    payload_overrides=overrides.get(proposal.id, {}),
                    **common,
                )
                self.commit(event)
                accepted.append(event)
            else:
                event = event_for_rejection(proposal, result, **common)
                self.commit(event)
                rejected.append(event)

        return (
            TickRecord(
                tick=self.world.world_time,
                proposals=list(proposals),
                accepted=accepted,
                rejected=rejected,
                settled=[],
            ),
            decisions,
        )

    def settle(self, tick: int) -> list[WorldEvent]:
        if tick != self.settlement_tick:
            return []
        result = validate_settlement(self.world, self.settle_item_id)
        if not result.accepted:
            return []
        item = self.world.items[self.settle_item_id]
        event = event_for_settlement(
            sequence_id=self.world.next_sequence_id,
            world_time=self.world.world_time,
            item_id=self.settle_item_id,
            location_id=item.location_id or "",  # type: ignore[arg-type]
            winner_id=item.highest_bidder_id or "",  # type: ignore[arg-type]
            seller_id=result.resolved_owner_id,
            price=result.resolved_price or 0,
            causation_id=self.last_event_id,
        )
        self.commit(event)
        return [event]

    def save_tick(self, record: TickRecord) -> None:
        if self.ledger is not None:
            self.ledger.save_snapshot(self.run_id, record.tick, self.world)
            self.ledger.save_views(self.run_id, self.views)
            self.ledger.save_view_snapshot(self.run_id, record.tick, self.views)
        self.ticks.append(record)

    def context_snapshot_id(self, tick: int, character_id: str) -> str:
        return f"ctx_{self.run_id}_t{tick}_{character_id}"

    def record_decision(
        self,
        context: CharacterContext,
        proposal: ActionProposal,
        result: ValidationResult,
        *,
        model_name: str,
        prompt_version: str,
    ) -> DecisionTrace:
        snapshot_id = self.context_snapshot_id(context.tick, context.character.id)
        if self.ledger is not None:
            self.ledger.save_context_snapshot(self.run_id, snapshot_id, context)
        trace = DecisionTrace(
            proposal_id=proposal.id,
            character_id=context.character.id,
            context_snapshot_id=snapshot_id,
            model_name=model_name,
            prompt_version=prompt_version,
            proposal=proposal,
            validation_result="accepted" if result.accepted else "rejected",
            rejection_reason=None if result.accepted else result.reason,
            tick=context.tick,
            world_time=context.world_time,
        )
        self.traces.append(trace)
        if self.ledger is not None:
            self.ledger.save_decision_trace(self.run_id, trace)
        return trace

    def finish(self) -> RunResult:
        if self.ledger is not None:
            self.ledger.finish_run(self.run_id)
        return RunResult(
            run_id=self.run_id,
            world=self.world,
            views=self.views,
            events=self.events,
            ticks=self.ticks,
            traces=self.traces,
        )
