"""青云坊市固定行动脚本：构造一次明确的竞价冲突与结算（不调用 LLM）。"""

from __future__ import annotations

from engine.runner import ScheduledAction
from engine.schemas import ActionProposal


def _proposal(
    index: str,
    actor_id: str,
    action_type: str,
    *,
    target_id: str | None = None,
    amount: int | None = None,
    rationale: str = "",
) -> ActionProposal:
    return ActionProposal(
        id=index,
        actor_id=actor_id,
        action_type=action_type,  # type: ignore[arg-type]
        target_id=target_id,
        amount=amount,
        rationale=rationale,
    )


def fixed_script() -> dict[int, list[ScheduledAction]]:
    """青云坊市固定行动脚本：构造一次明确的竞价冲突与结算。"""
    return {
        0: [
            ScheduledAction(_proposal("p_000", "lin_yuan", "bid", target_id="foundation_pill", amount=120, rationale="谨慎试探")),
            ScheduledAction(_proposal("p_001", "li_tianming", "bid", target_id="foundation_pill", amount=150, rationale="压制对手")),
        ],
        1: [
            ScheduledAction(_proposal("p_002", "lin_yuan", "bid", target_id="foundation_pill", amount=180, rationale="加到预算上限")),
            ScheduledAction(_proposal("p_003", "li_tianming", "bid", target_id="foundation_pill", amount=200, rationale="孤注一掷")),
        ],
        2: [
            ScheduledAction(
                _proposal("p_004", "su_yue", "observe", target_id="foundation_pill", rationale="查验丹药来源"),
                {"belief": "卖家身份可疑"},
            ),
            ScheduledAction(
                _proposal("p_005", "su_yue", "talk", target_id="li_tianming", rationale="试探竞争对手"),
                {"audience": ["lin_yuan"], "text": "这枚丹药的来路，你可知晓？"},
            ),
        ],
        3: [
            ScheduledAction(_proposal("p_006", "lin_yuan", "observe", target_id="foundation_pill", rationale="确认竞品动态")),
            ScheduledAction(_proposal("p_007", "li_tianming", "wait", rationale="暂时观望")),
        ],
        4: [
            ScheduledAction(_proposal("p_008", "lin_yuan", "wait", rationale="等待结算")),
        ],
    }
