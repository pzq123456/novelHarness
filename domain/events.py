"""事件类型与事件工厂。

MVP 用带 ``event_type`` 字面量的 Pydantic 子类代替任意 payload，
同时保留 ``payload`` 字段承载具体数据，便于 SQLite 单表存储。
event_id 由 sequence_id 派生，保证确定性（可重放、可复现）。
"""

from __future__ import annotations

from typing import Any, Literal

from .schemas import ActionProposal, ValidationResult, WorldEvent


class AuctionAnnounced(WorldEvent):
    event_type: Literal["AuctionAnnounced"] = "AuctionAnnounced"


class BidPlaced(WorldEvent):
    event_type: Literal["BidPlaced"] = "BidPlaced"


class ItemPurchased(WorldEvent):
    event_type: Literal["ItemPurchased"] = "ItemPurchased"


class AuctionSettled(WorldEvent):
    event_type: Literal["AuctionSettled"] = "AuctionSettled"


class DialogueSpoken(WorldEvent):
    event_type: Literal["DialogueSpoken"] = "DialogueSpoken"


class ObservationMade(WorldEvent):
    event_type: Literal["ObservationMade"] = "ObservationMade"


class CharacterMoved(WorldEvent):
    event_type: Literal["CharacterMoved"] = "CharacterMoved"


class CharacterWaited(WorldEvent):
    event_type: Literal["CharacterWaited"] = "CharacterWaited"


class ActionRejected(WorldEvent):
    event_type: Literal["ActionRejected"] = "ActionRejected"


class ModelCallFailed(WorldEvent):
    event_type: Literal["ModelCallFailed"] = "ModelCallFailed"


class RumorSpread(WorldEvent):
    event_type: Literal["RumorSpread"] = "RumorSpread"


class AppraisalResult(WorldEvent):
    event_type: Literal["AppraisalResult"] = "AppraisalResult"


class VendorMissing(WorldEvent):
    event_type: Literal["VendorMissing"] = "VendorMissing"


class SecretRevealed(WorldEvent):
    event_type: Literal["SecretRevealed"] = "SecretRevealed"


EVENT_TYPES: dict[str, type[WorldEvent]] = {
    cls.model_fields["event_type"].default: cls
    for cls in (
        AuctionAnnounced,
        BidPlaced,
        ItemPurchased,
        AuctionSettled,
        DialogueSpoken,
        ObservationMade,
        CharacterMoved,
        CharacterWaited,
        ActionRejected,
        ModelCallFailed,
        RumorSpread,
        AppraisalResult,
        VendorMissing,
        SecretRevealed,
    )
}


def make_event(
    event_type: str,
    *,
    sequence_id: int,
    world_time: int,
    **kwargs: Any,
) -> WorldEvent:
    """按类型构造事件，自动填充确定性的 event_id。"""
    cls = EVENT_TYPES.get(event_type, WorldEvent)
    return cls(
        event_id=f"evt_{sequence_id:06d}",
        sequence_id=sequence_id,
        world_time=world_time,
        event_type=event_type,
        **kwargs,
    )


def event_from_dict(data: dict[str, Any]) -> WorldEvent:
    """从 SQLite / JSON 还原为具体事件子类。"""
    cls = EVENT_TYPES.get(data.get("event_type"), WorldEvent)
    return cls.model_validate(data)


_EVENT_TYPE_BY_ACTION = {
    "bid": "BidPlaced",
    "buy": "ItemPurchased",
    "talk": "DialogueSpoken",
    "observe": "ObservationMade",
    "leave": "CharacterMoved",
    "wait": "CharacterWaited",
}


def event_for_action(
    proposal: ActionProposal,
    result: ValidationResult,
    *,
    sequence_id: int,
    world_time: int,
    location_id: str | None = None,
    causation_id: str | None = None,
    payload_overrides: dict[str, Any] | None = None,
) -> WorldEvent:
    """把已接受行动转为客观事件。参数显式传入，避免 domain 依赖 world 层。"""
    payload: dict[str, Any] = {"proposal_id": proposal.id}
    if proposal.rationale:
        payload["rationale"] = proposal.rationale
    action_type = proposal.action_type

    if action_type == "bid":
        payload.update(item_id=proposal.target_id, amount=proposal.amount)
    elif action_type == "buy":
        payload.update(
            item_id=proposal.target_id,
            price=result.resolved_price,
            buyer_id=proposal.actor_id,
            seller_id=result.resolved_owner_id,
        )
    elif action_type == "talk":
        payload.update(listener_id=proposal.target_id)
    elif action_type == "observe":
        payload.update(observed_id=proposal.target_id)
    elif action_type == "leave":
        payload.update(to_location_id=proposal.target_id, from_location_id=location_id)

    if payload_overrides:
        payload.update(payload_overrides)

    return make_event(
        _EVENT_TYPE_BY_ACTION[action_type],
        sequence_id=sequence_id,
        world_time=world_time,
        actor_id=proposal.actor_id,
        target_id=proposal.target_id,
        location_id=location_id,
        causation_id=causation_id,
        payload=payload,
    )


def event_for_rejection(
    proposal: ActionProposal,
    result: ValidationResult,
    *,
    sequence_id: int,
    world_time: int,
    location_id: str | None = None,
    causation_id: str | None = None,
) -> WorldEvent:
    """记录被拒绝的行动，保证每次行动都可追溯。"""
    return make_event(
        "ActionRejected",
        sequence_id=sequence_id,
        world_time=world_time,
        actor_id=proposal.actor_id,
        target_id=proposal.target_id,
        location_id=location_id,
        causation_id=causation_id,
        payload={
            "proposal_id": proposal.id,
            "action_type": proposal.action_type,
            "reason": result.reason,
            "errors": result.errors,
        },
        importance=2,
    )


def event_for_announcement(
    *,
    sequence_id: int,
    world_time: int,
    item_id: str,
    location_id: str,
    starting_price: int,
) -> WorldEvent:
    return make_event(
        "AuctionAnnounced",
        sequence_id=sequence_id,
        world_time=world_time,
        target_id=item_id,
        location_id=location_id,
        payload={"item_id": item_id, "starting_price": starting_price},
        importance=7,
    )


def event_for_settlement(
    *,
    sequence_id: int,
    world_time: int,
    item_id: str,
    location_id: str,
    winner_id: str,
    seller_id: str | None,
    price: int,
    causation_id: str | None = None,
) -> WorldEvent:
    return make_event(
        "AuctionSettled",
        sequence_id=sequence_id,
        world_time=world_time,
        actor_id=winner_id,
        target_id=item_id,
        location_id=location_id,
        causation_id=causation_id,
        payload={
            "item_id": item_id,
            "winner_id": winner_id,
            "seller_id": seller_id,
            "price": price,
        },
        importance=9,
    )


def event_for_model_failure(
    *,
    sequence_id: int,
    world_time: int,
    character_id: str,
    error: str,
    causation_id: str | None = None,
) -> WorldEvent:
    """模型调用失败入账，但绝不产生行动意图或修改世界规则状态。"""
    return make_event(
        "ModelCallFailed",
        sequence_id=sequence_id,
        world_time=world_time,
        actor_id=character_id,
        causation_id=causation_id,
        payload={"error": error},
        importance=3,
    )
