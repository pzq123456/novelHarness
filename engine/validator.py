"""行动合法性校验：纯函数，只读世界状态，不产生副作用。

``action_type`` 是自由字符串（题材自定义动作名）；引擎只兜底校验 actor 存在与
所有题材通用的 talk / observe / leave / wait，其余动作全部由
``StoryPlugin.validate_action`` 解释；插件不认领的未知动作由引擎兜底拒绝。
"""

from __future__ import annotations

from engine.plugin import StoryPlugin
from engine.schemas import ActionProposal, ValidationResult
from engine.state import WorldState


def _reject(action: ActionProposal | None, reason: str, errors: list[str]) -> ValidationResult:
    return ValidationResult(
        accepted=False,
        reason=reason,
        errors=errors,
        action=action,
    )


def validate_action(
    proposal: ActionProposal,
    world: WorldState,
    plugin: StoryPlugin | None = None,
) -> ValidationResult:
    """按顺序校验一个行动意图，返回接受/拒绝及原因。"""
    actor = world.characters.get(proposal.actor_id)
    if actor is None:
        return _reject(proposal, f"未知角色: {proposal.actor_id}", [f"unknown actor: {proposal.actor_id}"])

    if plugin is not None:
        custom = plugin.validate_action(proposal, world, actor)
        if custom is not None:
            return custom

    action_type = proposal.action_type
    target_id = proposal.target_id

    if action_type in ("talk", "observe", "leave") and not target_id:
        return _reject(proposal, f"{action_type} 需要 target_id", ["missing target_id"])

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
    "两个人同时抢最后一件商品" 由顺序 + 重新校验解决。
    """
    if order is None:
        return list(proposals)
    rank = {actor_id: index for index, actor_id in enumerate(order)}
    indexed = sorted(
        enumerate(proposals),
        key=lambda pair: (rank.get(pair[1].actor_id, len(rank) + pair[0]), pair[0]),
    )
    return [proposal for _, proposal in indexed]
