"""Event → State：事件提交与世界状态更新。纯函数，返回新的 WorldState。

原则：先持久化事件（Event Ledger），再据此更新状态投影。
相同的初始状态 + 相同的事件序列 ⇒ 相同的世界状态（可重放）。

题材事件（成交、结算、验货……）的语义由 ``StoryPlugin.apply_event`` 解释；
引擎只处理所有题材通用的事件，并统一推进 world_time / next_sequence_id。
"""

from __future__ import annotations

from collections.abc import Iterable

from engine.complications import schedule_complications
from engine.events import event_from_dict
from engine.plugin import StoryPlugin
from engine.schemas import WorldEvent
from engine.state import WorldState


def apply_event(
    world: WorldState,
    event: WorldEvent,
    plugin: StoryPlugin | None = None,
) -> WorldState:
    """把一个事件投影到世界状态，返回新的 WorldState（不修改输入）。"""
    next_world = world.copy()

    if plugin is not None:
        plugin.apply_event(next_world, event)
        # 延迟并发症调度随状态投影一起发生，重放事件序列即可得到同样的挂起项。
        schedule_complications(next_world, event, plugin.complications_deck)

    if event.event_type == "CharacterMoved":
        character = next_world.characters.get(event.actor_id or "")  # type: ignore[arg-type]
        if character is not None:
            character.location_id = event.payload["to_location_id"]

    # 其余事件（对话、观察、观望、拒绝、流言……）只影响角色认知
    # （由 perception 投影），不改变世界客观状态。

    next_world.world_time = max(next_world.world_time, event.world_time)
    next_world.next_sequence_id = max(next_world.next_sequence_id, event.sequence_id + 1)
    return next_world


def replay_events(
    initial_world: WorldState,
    events: Iterable[WorldEvent],
    plugin: StoryPlugin | None = None,
) -> WorldState:
    """从初始状态重放事件序列，得到当前世界状态。"""
    world = initial_world.copy()
    for event in events:
        world = apply_event(world, event, plugin)
    return world


def replay_dicts(
    initial_world: WorldState,
    records: Iterable[dict],
    plugin: StoryPlugin | None = None,
) -> WorldState:
    """从 SQLite / JSON 记录重放。"""
    return replay_events(initial_world, (event_from_dict(record) for record in records), plugin)
