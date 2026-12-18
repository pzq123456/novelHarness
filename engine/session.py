"""主循环共享状态机：固定脚本与 LLM 决策共用同一套提交/仲裁/结算逻辑。

关键顺序不变：先持久化事件，再投影世界状态，最后更新角色视角。
题材语义（开局公告、结算规则……）全部委托给 ``StoryPlugin``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.complications import build_complication_event, due_complications
from engine.events import event_for_action, event_for_rejection
from engine.ledger import EventLedger
from engine.perception import project_event
from engine.plugin import StoryPlugin
from engine.reducer import apply_event
from engine.scenario import LoadedScenario
from engine.schemas import (
    ActionProposal,
    CharacterContext,
    CharacterView,
    DecisionTrace,
    ValidationResult,
    WorldEvent,
)
from engine.state import WorldState
from engine.validator import arbitrate_actions, validate_action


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
    scenario_tags: list[str] = field(default_factory=list)
    plugin: StoryPlugin = field(default_factory=StoryPlugin)
    # 场景随机种子（用于章节预算/受控随机特写的确定性复现）。
    seed: int = 0


class SimulationSession:
    def __init__(
        self,
        scenario: LoadedScenario,
        *,
        ledger: EventLedger | None = None,
        run_id: str = "run_001",
        max_ticks: int = 5,
        # None = 用插件自己的结算刻度；传具体数值可覆盖（测试用来禁用/提前结算）。
        settlement_tick: int | None = None,
        plugin: StoryPlugin | None = None,
    ) -> None:
        self.scenario = scenario
        self.ledger = ledger
        self.run_id = run_id
        self.max_ticks = max_ticks
        self.plugin = plugin if plugin is not None else scenario.plugin
        self.settlement_tick = (
            self.plugin.settlement_tick if settlement_tick is None else settlement_tick
        )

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
        for event in self.plugin.on_start(self):
            self.commit(event)

    def commit(self, event: WorldEvent) -> None:
        if self.ledger is not None:
            self.ledger.append(self.run_id, event)
        self.world = apply_event(self.world, event, self.plugin)
        self.views = project_event(event, self.world, self.views)
        self.events.append(event)
        self.last_event_id = event.event_id

    def set_tick(self, tick: int) -> None:
        self.world.world_time = tick

    def begin_tick(self, tick: int) -> None:
        """Tick 开始：推进时间 → 引爆到期并发症 → 触发插件自动事件（如维生消耗）。"""
        self.set_tick(tick)
        self._fire_due_complications(tick)
        for event in self.plugin.on_tick(self):
            self.commit(event)

    def _fire_due_complications(self, tick: int) -> None:
        deck = self.plugin.complications_deck
        if deck is None:
            return
        while True:
            due = due_complications(self.world, tick)
            if not due:
                return
            entry = due[0]
            card = deck.card(str(entry.get("card_id", "")))
            if card is None:
                # 卡池被修改后遗留的悬挂项：直接清理，避免死循环。
                pending = self.world.extras.get("_pending_complications") or []
                self.world.extras["_pending_complications"] = [
                    item for item in pending
                    if not (isinstance(item, dict) and item.get("instance_id") == entry.get("instance_id"))
                ]
                continue
            event = build_complication_event(
                card,
                entry,
                sequence_id=self.world.next_sequence_id,
                world_time=tick,
                causation_id=entry.get("trigger_event_id"),
            )
            self.commit(event)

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
            result = validate_action(proposal, self.world, self.plugin)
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
                    plugin=self.plugin,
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
        """按结算刻度触发题材插件的结算逻辑；插件自行提交事件。"""
        if self.settlement_tick is None or tick != self.settlement_tick:
            return []
        return self.plugin.on_settle(self)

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
            scenario_tags=list(self.scenario.tags),
            plugin=self.plugin,
            seed=self.scenario.seed,
        )
