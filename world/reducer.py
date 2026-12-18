"""Event → State：事件提交与世界状态更新。纯函数，返回新的 WorldState。

原则：先持久化事件（Event Ledger），再据此更新状态投影。
相同的初始状态 + 相同的事件序列 ⇒ 相同的世界状态（可重放）。
"""

from __future__ import annotations

from collections.abc import Iterable

from domain.events import event_from_dict
from domain.schemas import WorldEvent
from world.state import WorldState


def _pay(next_world: WorldState, buyer_id: str, seller_id: str | None, price: int) -> None:
    buyer = next_world.characters.get(buyer_id)
    if buyer is not None:
        buyer.spirit_stones -= price
    if seller_id is not None and seller_id != buyer_id:
        seller = next_world.characters.get(seller_id)
        if seller is not None:
            seller.spirit_stones += price


def apply_event(world: WorldState, event: WorldEvent) -> WorldState:
    """把一个事件投影到世界状态，返回新的 WorldState（不修改输入）。"""
    next_world = world.copy()
    payload = event.payload
    event_type = event.event_type

    if event_type == "AuctionAnnounced":
        item = next_world.items.get(payload["item_id"])
        if item is not None:
            item.status = "auction"
            item.price = int(payload.get("starting_price", item.price))
            item.highest_bid = None
            item.highest_bidder_id = None
            if event.location_id is not None:
                item.location_id = event.location_id

    elif event_type == "BidPlaced":
        item = next_world.items.get(payload["item_id"])
        if item is not None:
            item.highest_bid = int(payload["amount"])
            item.highest_bidder_id = event.actor_id

    elif event_type == "ItemPurchased":
        item = next_world.items.get(payload["item_id"])
        if item is not None:
            seller_id = item.owner_id
            _pay(next_world, payload["buyer_id"], seller_id, int(payload["price"]))
            item.owner_id = payload["buyer_id"]
            item.status = "sold"
            item.quantity -= 1

    elif event_type == "AuctionSettled":
        item = next_world.items.get(payload["item_id"])
        if item is not None:
            seller_id = item.owner_id
            winner_id = payload["winner_id"]
            _pay(next_world, winner_id, seller_id, int(payload["price"]))
            item.owner_id = winner_id
            item.status = "sold"
            item.quantity -= 1

    elif event_type == "CharacterMoved":
        character = next_world.characters.get(event.actor_id or "")  # type: ignore[arg-type]
        if character is not None:
            character.location_id = payload["to_location_id"]

    elif event_type == "AppraisalResult":
        item = next_world.items.get(payload["item_id"])
        if item is not None:
            suffix = f"（验货：{payload.get('verdict')}）"
            if suffix not in item.description:
                item.description += suffix

    # DialogueSpoken / ObservationMade / CharacterWaited / ActionRejected /
    # RumorSpread / VendorMissing / SecretRevealed / ModelCallFailed
    # 只影响角色认知（由 perception 投影），不改变世界客观状态。

    next_world.world_time = max(next_world.world_time, event.world_time)
    next_world.next_sequence_id = max(next_world.next_sequence_id, event.sequence_id + 1)
    return next_world


def replay_events(initial_world: WorldState, events: Iterable[WorldEvent]) -> WorldState:
    """从初始状态重放事件序列，得到当前世界状态。"""
    world = initial_world.copy()
    for event in events:
        world = apply_event(world, event)
    return world


def replay_dicts(initial_world: WorldState, records: Iterable[dict]) -> WorldState:
    """从 SQLite / JSON 记录重放。"""
    return replay_events(initial_world, (event_from_dict(record) for record in records))
