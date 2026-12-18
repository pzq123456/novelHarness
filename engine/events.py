"""事件工厂与事件语义约定。

事件是**通用的**：``event_type`` 只是字符串，具体语义（交易、耕种、悬疑……）
由题材插件解释。引擎只依赖 ``WorldEvent`` 的结构与 ``payload``，
不依赖任何题材的事件名。
event_id 由 sequence_id 派生，保证确定性（可重放、可复现）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.schemas import ActionProposal, ValidationResult, WorldEvent

if TYPE_CHECKING:
    from engine.plugin import StoryPlugin

# 系统内部事件只进入账本/审计，不进入角色视角或叙事可见事实。
INTERNAL_EVENT_TYPES: frozenset[str] = frozenset({"ModelCallFailed"})


def make_event(
    event_type: str,
    *,
    sequence_id: int,
    world_time: int,
    **kwargs: Any,
) -> WorldEvent:
    """按类型构造事件，自动填充确定性的 event_id。"""
    return WorldEvent(
        event_id=f"evt_{sequence_id:06d}",
        sequence_id=sequence_id,
        world_time=world_time,
        event_type=event_type,
        **kwargs,
    )


def event_from_dict(data: dict[str, Any]) -> WorldEvent:
    """从 SQLite / JSON 还原事件。"""
    return WorldEvent.model_validate(data)


# 引擎只认识所有题材共通的行动；题材行动由插件映射。
_EVENT_TYPE_BY_ACTION = {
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
    plugin: StoryPlugin | None = None,
) -> WorldEvent:
    """把已接受行动转为客观事件。参数显式传入，避免渲染层反向依赖。"""
    payload: dict[str, Any] = {"proposal_id": proposal.id}
    # rationale 只保存在 DecisionTrace，不进入公共事件 payload，避免泄露给其他角色。
    action_type = proposal.action_type

    if plugin is not None:
        custom = plugin.event_for_action(
            proposal,
            result,
            sequence_id=sequence_id,
            world_time=world_time,
            location_id=location_id,
            causation_id=causation_id,
            payload_overrides=payload_overrides,
        )
        if custom is not None:
            return custom

    if action_type == "talk":
        payload.update(listener_id=proposal.target_id)
    elif action_type == "observe":
        payload.update(observed_id=proposal.target_id)
    elif action_type == "leave":
        payload.update(to_location_id=proposal.target_id, from_location_id=location_id)
    elif action_type == "wait":
        pass
    else:
        raise ValueError(f"题材插件未映射的行动类型: {action_type}")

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
        # 指定了 audience 的对话视为定向/私密发言：同地点其他人不自动目击。
        is_private=action_type == "talk" and bool(payload.get("audience")),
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
