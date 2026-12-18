"""延迟并发症（ComplicationDeck）：关键动作落账后，按题材配置延迟引爆故障/变异卡。

设计要点：

* 卡池来自题材包的 ``complications.yaml``（由 ``StoryPlugin.complications_path`` 指定），
  引擎只负责通用的触发匹配、延迟调度与到期事件构造。
* 挂起的并发症写入 ``world.extras["_pending_complications"]``，随世界状态一起快照、
  重放；因此同一个事件序列在重放时一定得到同样的延迟故障。
* 到期事件入账后，``payload.complication_instance_id`` 让调度器把对应挂起项移除。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from engine.events import make_event
from engine.schemas import WorldEvent
from engine.state import WorldState

PENDING_KEY = "_pending_complications"

# 默认延迟顺序：同一 tick 内按 due_tick、instance_id 升序引爆。
_DEFAULT_DELAY = 1


class ComplicationSpec(BaseModel):
    """一张延迟并发症卡：由什么动作触发、延迟几个 tick、引爆什么事件。"""

    id: str
    title: str = ""
    # 二选一：匹配已接受行动事件的 payload["action_type"]，或匹配事件类型。
    trigger_action: str | None = None
    trigger_event_type: str | None = None
    delay_ticks: int = Field(default=_DEFAULT_DELAY, ge=0)
    event: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)

    def matches(self, event: WorldEvent) -> bool:
        return bool(
            (self.trigger_action and event.payload.get("action_type") == self.trigger_action)
            or (self.trigger_event_type and event.event_type == self.trigger_event_type)
        )


class ComplicationDeck(BaseModel):
    id: str = ""
    complications: list[ComplicationSpec] = Field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> ComplicationDeck:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        deck = cls.model_validate(raw)
        deck.validate_deck()
        return deck

    def validate_deck(self) -> None:
        ids = [card.id for card in self.complications]
        if len(ids) != len(set(ids)):
            raise ValueError("complication id 重复")
        for card in self.complications:
            if not card.trigger_action and not card.trigger_event_type:
                raise ValueError(f"并发症 {card.id} 缺少 trigger_action / trigger_event_type")
            if not card.event.get("type"):
                raise ValueError(f"并发症 {card.id} 缺少 event.type")

    def card(self, card_id: str) -> ComplicationSpec | None:
        for card in self.complications:
            if card.id == card_id:
                return card
        return None

    def match(self, event: WorldEvent) -> list[ComplicationSpec]:
        return [card for card in self.complications if card.matches(event)]


def schedule_complications(
    world: WorldState, event: WorldEvent, deck: ComplicationDeck | None
) -> None:
    """在事件投影之后调用：先清理已引爆实例，再按触发条件挂载新的延迟并发症。"""
    pending = world.extras.get(PENDING_KEY)
    fired_instance = event.payload.get("complication_instance_id")
    if isinstance(pending, list) and fired_instance:
        pending = [
            entry
            for entry in pending
            if not (isinstance(entry, dict) and entry.get("instance_id") == fired_instance)
        ]
        world.extras[PENDING_KEY] = pending

    if deck is None or not deck.complications:
        return
    matched = deck.match(event)
    if not matched:
        return
    if not isinstance(pending, list):
        pending = []
        world.extras[PENDING_KEY] = pending
    for card in matched:
        pending.append(
            {
                "instance_id": f"{card.id}@{event.event_id}",
                "card_id": card.id,
                "due_tick": int(event.world_time) + int(card.delay_ticks),
                "trigger_event_id": event.event_id,
            }
        )


def due_complications(world: WorldState, tick: int) -> list[dict[str, Any]]:
    """返回截至 ``tick`` 到期且尚未引爆的挂起项（只读，按确定性顺序排序）。"""
    pending = world.extras.get(PENDING_KEY) or []
    due = [
        entry
        for entry in pending
        if isinstance(entry, dict) and int(entry.get("due_tick", 0)) <= tick
    ]
    return sorted(due, key=lambda entry: (int(entry.get("due_tick", 0)), str(entry.get("instance_id", ""))))


def build_complication_event(
    card: ComplicationSpec,
    entry: dict[str, Any],
    *,
    sequence_id: int,
    world_time: int,
    causation_id: str | None = None,
) -> WorldEvent:
    """把并发症卡的事件模板解析为 WorldEvent，并带上实例追踪字段。"""
    spec = card.event
    payload = dict(spec.get("payload") or {})
    payload["complication_id"] = card.id
    payload["complication_instance_id"] = entry["instance_id"]
    payload["trigger_event_id"] = entry.get("trigger_event_id")
    return make_event(
        str(spec["type"]),
        sequence_id=sequence_id,
        world_time=world_time,
        actor_id=spec.get("actor_id"),
        target_id=spec.get("target_id"),
        location_id=spec.get("location_id"),
        causation_id=causation_id or entry.get("trigger_event_id"),
        payload=payload,
        observers=list(spec.get("observers") or []),
        importance=int(spec.get("importance", 7)),
        is_private=bool(spec.get("is_private", False)),
    )
