"""Character Decision Graph 的 State 协议。"""

from __future__ import annotations

from typing import Any, TypedDict

from engine.schemas import ActionProposal, CharacterContext


class CharacterDecisionState(TypedDict):
    # 允许原始 dict 进入 state，身份补全与 schema 复核集中在 finalize 节点。
    context: CharacterContext
    prompt: str
    proposal: ActionProposal | dict[str, Any] | None
    error: str | None
