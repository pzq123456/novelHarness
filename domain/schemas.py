"""核心数据协议（纯 Pydantic，不依赖 LLM / LangGraph / 数据库）。

依赖方向：本模块是整个系统的最底层，任何上层模块都可以依赖它，
但它不依赖任何上层模块。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ActionType = Literal["bid", "buy", "talk", "observe", "leave", "wait"]
ItemStatus = Literal["available", "auction", "sold"]


class Character(BaseModel):
    """角色当前的客观状态。个人经历与认知由 CharacterView 单独管理。"""

    id: str
    name: str
    tier: Literal[1, 2, 3] = 1
    location_id: str
    spirit_stones: int = Field(default=0, ge=0)
    cultivation: str = ""
    personality: list[str] = Field(default_factory=list)
    goals: list[str] = Field(default_factory=list)
    relationships: dict[str, int] = Field(default_factory=dict)
    beliefs: list[str] = Field(default_factory=list)


class Item(BaseModel):
    """可交易物品。owner_id 可以是角色 id，也可以是 vendor 之类的外部 id。"""

    id: str
    name: str
    quantity: int = Field(default=1, ge=0)
    owner_id: str | None = None
    location_id: str | None = None
    status: ItemStatus = "available"
    price: int = Field(default=0, ge=0)
    highest_bid: int | None = None
    highest_bidder_id: str | None = None
    description: str = ""


class Location(BaseModel):
    id: str
    name: str
    description: str = ""


class ActionProposal(BaseModel):
    """角色提出的行动意图。

    Pydantic 只负责结构与范围校验；"灵石是否足够" 这类世界规则由 Validator 负责。
    proposal_id 用于可追溯性：每个事件都能回溯到提出它的行动。
    """

    id: str = ""
    actor_id: str
    action_type: ActionType
    target_id: str | None = None
    amount: int | None = Field(default=None, ge=0)
    rationale: str = ""


class WorldEvent(BaseModel):
    """世界客观事件，追加写入 Event Ledger，是事实的唯一权威来源。"""

    event_id: str
    event_type: str
    status: Literal["SIMULATED", "NARRATED"] = "SIMULATED"
    world_time: int
    sequence_id: int
    actor_id: str | None = None
    target_id: str | None = None
    location_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    observers: list[str] = Field(default_factory=list)
    importance: int = 1


class CharacterView(BaseModel):
    """角色个人视角：经历、获知与信念，均不等于世界真相。"""

    character_id: str
    experienced_event_ids: list[str] = Field(default_factory=list)
    known_event_ids: list[str] = Field(default_factory=list)
    beliefs: list[str] = Field(default_factory=list)
    recent_summary: str = ""


class ValidationResult(BaseModel):
    """Validator 输出：接受 / 拒绝 + 可审查的原因。不修改世界。"""

    accepted: bool
    reason: str = ""
    errors: list[str] = Field(default_factory=list)
    action: ActionProposal | None = None
    resolved_price: int | None = None
    resolved_owner_id: str | None = None


class CharacterSummary(BaseModel):
    """可见角色摘要：只含公开信息，不含灵石、隐藏目标与信念。"""

    id: str
    name: str
    tier: Literal[1, 2, 3]
    location_id: str
    cultivation: str
    personality: list[str] = Field(default_factory=list)
    relationship_to_self: int = 0


class ItemSummary(BaseModel):
    """可见物品摘要：拍卖中的当前最高价是公开信息。"""

    id: str
    name: str
    owner_id: str | None = None
    location_id: str | None = None
    status: ItemStatus = "available"
    price: int = 0
    quantity: int = 0
    highest_bid: int | None = None
    highest_bidder_id: str | None = None
    description: str = ""


class Experience(BaseModel):
    """角色亲历事件的只读描述。"""

    event_id: str
    event_type: str
    world_time: int
    description: str


class CharacterContext(BaseModel):
    """角色专属决策上下文：只读、确定性构造，绝不暴露整个账本。"""

    proposal_id: str
    tick: int
    character: Character
    world_time: int
    location: Location
    visible_characters: list[CharacterSummary] = Field(default_factory=list)
    available_items: list[ItemSummary] = Field(default_factory=list)
    recent_experiences: list[Experience] = Field(default_factory=list)
    known_facts: list[str] = Field(default_factory=list)
    beliefs: list[str] = Field(default_factory=list)
    current_goals: list[str] = Field(default_factory=list)
    available_actions: list[str] = Field(default_factory=list)


class DecisionTrace(BaseModel):
    """决策留痕：可回答"角色为什么这样做"，并区分模型错误与上下文缺失。"""

    proposal_id: str
    character_id: str
    context_snapshot_id: str
    model_name: str
    prompt_version: str
    proposal: ActionProposal
    validation_result: str | None = None
    rejection_reason: str | None = None
    tick: int = 0
    world_time: int = 0


TensionKind = Literal[
    "same_item", "secret_copresence", "interest_conflict", "relationship_shift"
]


class Tension(BaseModel):
    """Director 检测到的冲突机会（纯规则产物）。"""

    kind: TensionKind
    description: str
    severity: int
    evidence_event_ids: list[str] = Field(default_factory=list)


class Direction(BaseModel):
    """Director 输出：只决定激活谁、场景目标与是否触发剧情机会。"""

    chapter_no: int
    tick: int
    actor_ids: list[str] = Field(default_factory=list)
    tensions: list[Tension] = Field(default_factory=list)
    scene_goal: str = ""
    plot_seed: str | None = None
    reason: str = ""


class NarrativeContext(BaseModel):
    """Writer 唯一可见的事实边界。角色知识与读者知识在此分离。"""

    chapter_no: int
    world_time_start: int
    world_time_end: int
    required_events: list[str] = Field(default_factory=list)
    relevant_characters: list[str] = Field(default_factory=list)
    facts_to_preserve: list[str] = Field(default_factory=list)
    secrets_to_hide: list[str] = Field(default_factory=list)
    allowed_amounts: list[int] = Field(default_factory=list)
    scene_goal: str
    style_guide: str = ""


class SceneDraft(BaseModel):
    title: str
    text: str


class Critique(BaseModel):
    fact_violations: list[str] = Field(default_factory=list)
    continuity_issues: list[str] = Field(default_factory=list)
    character_consistency: str = ""
    quality_score: int = 0
    revision_needed: bool = False
    feedback: str = ""
    hook_comment: str = ""


class Chapter(BaseModel):
    chapter_no: int
    title: str
    tick_start: int
    tick_end: int
    event_ids: list[str] = Field(default_factory=list)
    scene_goal: str = ""
    draft_text: str = ""
    text: str = ""
    critique: Critique | None = None
