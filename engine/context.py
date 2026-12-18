"""确定性 Character Context Builder：把世界状态与角色视角投影成只读决策上下文。

这里不调用 LLM。给定相同的 (world, view, events)，输出必须完全一致，
因此可以独立测试信息差，并作为可复查的 context snapshot 持久化。
"""

from __future__ import annotations

from engine.events import INTERNAL_EVENT_TYPES
from engine.plugin import StoryPlugin
from engine.schemas import (
    CharacterContext,
    CharacterSummary,
    CharacterView,
    Experience,
    ItemSummary,
    Location,
    WorldEvent,
)
from engine.state import WorldState

# 引擎通用行动的展示顺序；题材行动（竞价、直购……）由插件追加。
_ACTION_ORDER = ("talk", "observe", "leave", "wait")


def _item_name(world: WorldState, item_id: str | None) -> str:
    if item_id is None:
        return "某物"
    item = world.items.get(item_id)
    return item.name if item else "未知物品"


def _actor_name(world: WorldState, actor_id: str | None) -> str | None:
    """仅返回真实角色名；找不到时返回 None，绝不把内部 id 当作名字输出。"""
    if actor_id is None:
        return None
    character = world.characters.get(actor_id)
    return character.name if character else None


def _location_name(world: WorldState, location_id: str | None) -> str:
    if location_id is None:
        return "未知地点"
    location = world.locations.get(location_id)
    return location.name if location else "未知地点"


def _rationale_for(event: WorldEvent, viewer_id: str) -> str:
    """兼容旧事件：只有行动者本人能看到自己的意图，旁观者一律不可见。"""
    if viewer_id != event.actor_id:
        return ""
    rationale = event.payload.get("rationale")
    return f"（意图：{rationale}）" if rationale else ""


def describe_event(
    event: WorldEvent,
    world: WorldState,
    viewer_id: str,
    plugin: StoryPlugin | None = None,
) -> str:
    """把事件翻译成自然语言；对信息边界和内部 id 做严格脱敏。

    题材事件优先交给插件描述；引擎只兜底所有题材通用的事件类型。
    """
    if plugin is not None:
        text = plugin.describe_event(event, world, viewer_id)
        if text is not None:
            return text

    payload = event.payload
    actor_name = _actor_name(world, event.actor_id) or "某人"
    event_type = event.event_type
    rationale = _rationale_for(event, viewer_id)

    if event_type == "DialogueSpoken":
        target = _actor_name(world, event.target_id) or "对方"
        text = payload.get("text")
        return f"{actor_name} 与 {target} 交谈" + (f"：{text}" if text else "") + rationale
    if event_type == "ObservationMade":
        observed = _actor_name(world, payload.get("observed_id")) or _item_name(
            world, payload.get("observed_id")
        )
        return f"{actor_name} 查看了 {observed}" + rationale
    if event_type == "CharacterMoved":
        return f"{actor_name} 前往 {_location_name(world, payload.get('to_location_id'))}"
    if event_type == "CharacterWaited":
        return f"{actor_name} 选择观望" + rationale
    if event_type == "ActionRejected":
        if event.actor_id and event.actor_id != viewer_id:
            return f"{actor_name} 的一个行动未能成功"  # 不暴露他人的资源细节
        return (
            f"你的 {payload.get('action_type')} 行动未被接受：{payload.get('reason')}"
        )
    if event_type == "ModelCallFailed":
        return "系统记录：模型调用失败"
    text = payload.get("text")
    if isinstance(text, str) and text:
        return text
    return f"{actor_name}：{event_type}"


def base_available_actions(world: WorldState, character_id: str) -> set[str]:
    """所有题材共通的候选行动；题材行动由插件在此基础上追加。"""
    character = world.characters[character_id]
    location_id = character.location_id
    candidates: set[str] = {"wait"}

    other_characters = [
        c for c in world.characters.values()
        if c.location_id == location_id and c.id != character_id
    ]
    local_items = [i for i in world.items.values() if i.location_id == location_id]
    if other_characters or local_items:
        candidates.add("observe")
    if other_characters:
        candidates.add("talk")
    if any(loc.id != location_id for loc in world.locations.values()):
        candidates.add("leave")
    return candidates


def available_actions(
    world: WorldState,
    character_id: str,
    plugin: StoryPlugin | None = None,
) -> list[str]:
    if plugin is not None:
        custom = plugin.available_actions(world, character_id)
        if custom is not None:
            return custom
    candidates = base_available_actions(world, character_id)
    return [action for action in _ACTION_ORDER if action in candidates]


def build_character_context(
    world: WorldState,
    character_id: str,
    views: dict[str, CharacterView],
    events: list[WorldEvent],
    *,
    tick: int = 0,
    proposal_id: str = "",
    experience_limit: int = 6,
    plugin: StoryPlugin | None = None,
) -> CharacterContext:
    """构造一个角色的专属上下文。纯函数，可独立测试。"""
    character = world.characters[character_id]
    view = views.get(character_id, CharacterView(character_id=character_id))
    location = world.locations.get(
        character.location_id,
        Location(id=character.location_id, name=character.location_id),
    )

    visible_characters = [
        CharacterSummary(
            id=other.id,
            name=other.name,
            tier=other.tier,
            location_id=other.location_id,
            cultivation=other.cultivation,
            personality=list(other.personality),
            relationship_to_self=character.relationships.get(other.id, 0),
        )
        for other in sorted(world.characters.values(), key=lambda c: c.id)
        if other.id != character_id and other.location_id == character.location_id
    ]

    available_items = [
        ItemSummary(
            id=item.id,
            name=item.name,
            owner_id=item.owner_id,
            location_id=item.location_id,
            status=item.status,
            price=item.price,
            quantity=item.quantity,
            highest_bid=item.highest_bid,
            highest_bidder_id=item.highest_bidder_id,
            description=item.description,
            attributes=dict(item.attributes),
        )
        for item in sorted(world.items.values(), key=lambda i: i.id)
        if item.location_id == character.location_id
    ]

    events_by_id = {event.event_id: event for event in events}
    visible_experienced_ids = [
        event_id
        for event_id in view.experienced_event_ids
        if event_id in events_by_id
        and events_by_id[event_id].event_type not in INTERNAL_EVENT_TYPES
    ][-experience_limit:]
    recent_experiences = [
        Experience(
            event_id=events_by_id[event_id].event_id,
            event_type=events_by_id[event_id].event_type,
            world_time=events_by_id[event_id].world_time,
            description=describe_event(
                events_by_id[event_id], world, character_id, plugin=plugin
            ),
        )
        for event_id in visible_experienced_ids
    ]
    known_facts = [
        "听说：" + describe_event(events_by_id[event_id], world, character_id, plugin=plugin)
        for event_id in view.known_event_ids
        if event_id in events_by_id
        and events_by_id[event_id].event_type not in INTERNAL_EVENT_TYPES
    ]

    return CharacterContext(
        proposal_id=proposal_id,
        tick=tick,
        character=character.model_copy(deep=True),
        world_time=world.world_time,
        location=location.model_copy(deep=True),
        visible_characters=visible_characters,
        available_items=available_items,
        recent_experiences=recent_experiences,
        known_facts=known_facts,
        beliefs=list(view.beliefs),
        current_goals=list(character.goals),
        world_notes=list(plugin.describe_world_state(world)) if plugin is not None else [],
        available_actions=available_actions(world, character_id, plugin),
    )
