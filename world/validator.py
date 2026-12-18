"""行动合法性校验：纯函数，只读世界状态，不产生副作用。

Pydantic 负责结构与范围；这里负责世界规则（资源、位置、物品状态等）。
"""

from __future__ import annotations

from domain.schemas import ActionProposal, ValidationResult
from world.state import WorldState


def _reject(action: ActionProposal | None, reason: str, errors: list[str]) -> ValidationResult:
    return ValidationResult(
        accepted=False,
        reason=reason,
        errors=errors,
        action=action,
    )


def validate_action(proposal: ActionProposal, world: WorldState) -> ValidationResult:
    """按顺序校验一个行动意图，返回接受/拒绝及原因。"""
    actor = world.characters.get(proposal.actor_id)
    if actor is None:
        return _reject(proposal, f"未知角色: {proposal.actor_id}", [f"unknown actor: {proposal.actor_id}"])

    action_type = proposal.action_type
    target_id = proposal.target_id
    amount = proposal.amount

    if action_type in ("bid", "buy", "talk", "observe") and not target_id:
        return _reject(proposal, f"{action_type} 需要 target_id", ["missing target_id"])

    if action_type == "bid" and amount is None:
        return _reject(proposal, "竞价需要提供 amount", ["missing amount for bid"])

    if action_type == "bid":
        item = world.items.get(target_id)  # type: ignore[arg-type]
        if item is None:
            return _reject(proposal, f"未知物品: {target_id}", [f"unknown item: {target_id}"])
        if item.status != "auction":
            return _reject(proposal, f"物品未在拍卖中: {item.name}", ["item is not on auction"])
        if item.location_id != actor.location_id:
            return _reject(proposal, "角色与拍卖品不在同一地点", ["actor is not at the item location"])
        if item.highest_bidder_id == actor.id:
            return _reject(proposal, "已经是当前最高出价者", ["already the highest bidder"])
        floor = item.highest_bid if item.highest_bid is not None else item.price
        if item.highest_bid is None:
            if amount < floor:  # type: ignore[operator]
                return _reject(proposal, f"出价低于起拍价 {floor}", ["bid below starting price"])
        elif amount <= floor:  # type: ignore[operator]
            return _reject(proposal, f"出价未超过当前最高价 {floor}", ["bid does not exceed current bid"])
        if amount > actor.spirit_stones:  # type: ignore[operator]
            return _reject(proposal, "灵石不足", ["insufficient spirit stones"])
        return ValidationResult(
            accepted=True,
            reason=f"{actor.name} 出价 {amount}",
            action=proposal,
            resolved_price=amount,
            resolved_owner_id=item.owner_id,
        )

    if action_type == "buy":
        item = world.items.get(target_id)  # type: ignore[arg-type]
        if item is None:
            return _reject(proposal, f"未知物品: {target_id}", [f"unknown item: {target_id}"])
        if item.status != "available":
            return _reject(proposal, f"物品不可直接购买 (status={item.status})", ["item is not available for purchase"])
        if item.quantity < 1:
            return _reject(proposal, "物品库存不足", ["out of stock"])
        if item.owner_id is None:
            return _reject(proposal, "物品没有卖家", ["item has no owner"])
        if item.owner_id == actor.id:
            return _reject(proposal, "不能购买自己的物品", ["cannot buy own item"])
        if item.location_id != actor.location_id:
            return _reject(proposal, "角色与物品不在同一地点", ["actor is not at the item location"])
        if amount is not None and amount != item.price:
            return _reject(proposal, f"出价与标价不符 (标价 {item.price})", ["amount does not match list price"])
        if item.price > actor.spirit_stones:
            return _reject(proposal, "灵石不足", ["insufficient spirit stones"])
        return ValidationResult(
            accepted=True,
            reason=f"{actor.name} 买下 {item.name}",
            action=proposal,
            resolved_price=item.price,
            resolved_owner_id=item.owner_id,
        )

    if action_type == "talk":
        interlocutor = world.characters.get(target_id)  # type: ignore[arg-type]
        if interlocutor is None:
            return _reject(proposal, f"未知交谈对象: {target_id}", [f"unknown interlocutor: {target_id}"])
        if interlocutor.id == actor.id:
            return _reject(proposal, "不能与自己交谈", ["cannot talk to self"])
        if interlocutor.location_id != actor.location_id:
            return _reject(proposal, "双方不在同一地点", ["interlocutor is not at the same location"])
        return ValidationResult(accepted=True, reason=f"{actor.name} 与 {interlocutor.name} 交谈", action=proposal)

    if action_type == "observe":
        observed_character = world.characters.get(target_id)  # type: ignore[arg-type]
        observed_item = world.items.get(target_id)  # type: ignore[arg-type]
        if observed_character is None and observed_item is None:
            return _reject(proposal, f"未知观察对象: {target_id}", [f"unknown observation target: {target_id}"])
        target_location = (
            observed_character.location_id if observed_character is not None else observed_item.location_id  # type: ignore[union-attr]
        )
        if target_location != actor.location_id:
            return _reject(proposal, "观察对象不在同一地点", ["target is not at the same location"])
        return ValidationResult(accepted=True, reason=f"{actor.name} 观察 {target_id}", action=proposal)

    if action_type == "leave":
        destination = world.locations.get(target_id)  # type: ignore[arg-type]
        if destination is None:
            return _reject(proposal, f"未知目的地: {target_id}", [f"unknown destination: {target_id}"])
        if destination.id == actor.location_id:
            return _reject(proposal, "已经在目的地", ["already at destination"])
        return ValidationResult(accepted=True, reason=f"{actor.name} 前往 {destination.name}", action=proposal)

    if action_type == "wait":
        return ValidationResult(accepted=True, reason=f"{actor.name} 观望", action=proposal)

    return _reject(proposal, f"未知行动类型: {action_type}", ["unknown action type"])


def arbitrate_actions(
    proposals: list[ActionProposal],
    order: list[str] | None = None,
) -> list[ActionProposal]:
    """顺序仲裁：Director 可指定角色行动顺序；未指定则保持提交顺序。

    MVP 不使用并发锁。后续行动会看到前面行动提交后的世界状态，因此
    "两个人同时买最后一枚丹药" 由顺序 + 重新校验解决。
    """
    if order is None:
        return list(proposals)
    rank = {actor_id: index for index, actor_id in enumerate(order)}
    indexed = sorted(
        enumerate(proposals),
        key=lambda pair: (rank.get(pair[1].actor_id, len(rank) + pair[0]), pair[0]),
    )
    return [proposal for _, proposal in indexed]


def validate_settlement(world: WorldState, item_id: str) -> ValidationResult:
    """拍卖结算规则（由 Python / Director 触发，不来自角色行动）。"""
    item = world.items.get(item_id)
    if item is None:
        return _reject(None, f"未知物品: {item_id}", [f"unknown item: {item_id}"])
    if item.status != "auction":
        return _reject(None, "物品不在拍卖中", ["item is not on auction"])
    if item.highest_bidder_id is None or item.highest_bid is None:
        return _reject(None, "尚无有效出价", ["no valid bid"])
    winner = world.characters.get(item.highest_bidder_id)
    if winner is None:
        return _reject(None, "中标角色不存在", ["unknown winner"])
    if winner.spirit_stones < item.highest_bid:
        return _reject(None, "中标者灵石不足", ["winner cannot afford the bid"])
    return ValidationResult(
        accepted=True,
        reason=f"{winner.name} 以 {item.highest_bid} 灵石中标",
        resolved_price=item.highest_bid,
        resolved_owner_id=item.owner_id,
    )
