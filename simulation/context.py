"""确定性 Character Context Builder：把世界状态与角色视角投影成只读决策上下文。

这里不调用 LLM。给定相同的 (world, view, events)，输出必须完全一致，
因此可以独立测试信息差，并作为可复查的 context snapshot 持久化。
"""

from __future__ import annotations

from domain.schemas import (
    CharacterContext,
    CharacterSummary,
    CharacterView,
    Experience,
    ItemSummary,
    Location,
    WorldEvent,
)
from world.state import WorldState

_ACTION_ORDER = ("bid", "buy", "talk", "observe", "leave", "wait")


def _item_name(world: WorldState, item_id: str | None) -> str:
    if item_id is None:
        return "某物"
    item = world.items.get(item_id)
    return item.name if item else item_id


def _actor_name(world: WorldState, actor_id: str | None) -> str:
    if actor_id is None:
        return "某人"
    character = world.characters.get(actor_id)
    return character.name if character else actor_id


def describe_event(event: WorldEvent, world: WorldState, viewer_id: str) -> str:
    """把事件翻译成自然语言；对他人被拒行动的敏感细节做脱敏。"""
    payload = event.payload
    actor_name = _actor_name(world, event.actor_id)
    event_type = event.event_type

    if event_type == "AuctionAnnounced":
        return (
            f"坊市宣布拍卖 {_item_name(world, payload.get('item_id'))}，"
            f"起拍价 {payload.get('starting_price')} 灵石"
        )
    if event_type == "BidPlaced":
        return f"{actor_name} 对 {_item_name(world, payload.get('item_id'))} 出价 {payload.get('amount')} 灵石"
    if event_type == "ItemPurchased":
        return (
            f"{payload.get('buyer_id')} 以 {payload.get('price')} 灵石"
            f"买下 {_item_name(world, payload.get('item_id'))}"
        )
    if event_type == "AuctionSettled":
        return (
            f"{_actor_name(world, payload.get('winner_id'))} 以 {payload.get('price')} 灵石"
            f"拍得 {_item_name(world, payload.get('item_id'))}"
        )
    rationale = f"（意图：{payload['rationale']}）" if payload.get("rationale") else ""
    if event_type == "DialogueSpoken":
        target = _actor_name(world, event.target_id)
        text = payload.get("text")
        return f"{actor_name} 与 {target} 交谈" + (f"：{text}" if text else "") + rationale
    if event_type == "ObservationMade":
        return (
            f"{actor_name} 查看了 "
            f"{_actor_name(world, payload.get('observed_id')) or _item_name(world, payload.get('observed_id'))}"
            + rationale
        )
    if event_type == "CharacterMoved":
        return f"{actor_name} 前往 {payload.get('to_location_id')}"
    if event_type == "CharacterWaited":
        return f"{actor_name} 选择观望{rationale}"
    if event_type == "ActionRejected":
        if event.actor_id and event.actor_id != viewer_id:
            return f"{actor_name} 的一个行动未能成功"  # 不暴露他人的资源细节
        return f"你的 {payload.get('action_type')} 行动未被接受：{payload.get('reason')}"
    return f"{actor_name}：{event_type}"


def _available_actions(world: WorldState, character_id: str) -> list[str]:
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
    for item in local_items:
        if item.status == "auction":
            candidates.add("bid")
        if (
            item.status == "available"
            and item.owner_id not in (None, character_id)
            and item.quantity > 0
            and item.price <= character.spirit_stones
        ):
            candidates.add("buy")
    if any(loc.id != location_id for loc in world.locations.values()):
        candidates.add("leave")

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
        )
        for item in sorted(world.items.values(), key=lambda i: i.id)
        if item.location_id == character.location_id
    ]

    events_by_id = {event.event_id: event for event in events}
    recent_experiences = [
        Experience(
            event_id=events_by_id[event_id].event_id,
            event_type=events_by_id[event_id].event_type,
            world_time=events_by_id[event_id].world_time,
            description=describe_event(events_by_id[event_id], world, character_id),
        )
        for event_id in view.experienced_event_ids[-experience_limit:]
        if event_id in events_by_id
    ]
    known_facts = [
        "听说：" + describe_event(events_by_id[event_id], world, character_id)
        for event_id in view.known_event_ids
        if event_id in events_by_id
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
        available_actions=_available_actions(world, character_id),
    )
