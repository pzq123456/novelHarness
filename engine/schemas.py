"""核心数据协议（纯 Pydantic，不依赖 LLM / LangGraph / 数据库）。

依赖方向：本模块是整个系统的最底层，任何上层模块都可以依赖它，
但它不依赖任何上层模块。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ActionType = str
ItemStatus = str


class Character(BaseModel):
    """角色当前的客观状态。个人经历与认知由 CharacterView 单独管理。"""

    id: str
    name: str
    tier: Literal[1, 2, 3] = 1
    location_id: str
    spirit_stones: int = Field(default=0, ge=0)
    # 已冻结的资金（例如当前最高出价）。可用余额 = spirit_stones - reserved_funds。
    reserved_funds: int = Field(default=0, ge=0)
    cultivation: str = ""
    personality: list[str] = Field(default_factory=list)
    goals: list[str] = Field(default_factory=list)
    relationships: dict[str, int] = Field(default_factory=dict)
    beliefs: list[str] = Field(default_factory=list)
    # 非理性人格字段（只对角色本人可见，不进入其他角色的 CharacterSummary）。
    hidden_agenda: str = ""
    misbelief: str = ""
    pressure_point: str = ""
    # 通用题材属性（技能、身份、自定义资源……）：引擎不解释语义，由插件读写。
    attributes: dict[str, Any] = Field(default_factory=dict)


class Item(BaseModel):
    """可交易/可持有物品。owner_id 可以是角色 id，也可以是 vendor 之类的外部 id。"""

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
    # 通用题材属性（物品类别、种植阶段、自定义字段……）：引擎不解释语义。
    attributes: dict[str, Any] = Field(default_factory=dict)


class Location(BaseModel):
    id: str
    name: str
    description: str = ""
    # 具象陈设细节不放在实体里：由场记写入账本 scene_details 表（纯叙事细节，
    # 不参与事件重放，也不污染实体状态）。
    # 通用题材属性：引擎不解释语义，由插件读写。
    attributes: dict[str, Any] = Field(default_factory=dict)


class Faction(BaseModel):
    """势力实体，参与实体版本演进；MVP 场景可留空。"""

    id: str
    name: str
    description: str = ""
    member_ids: list[str] = Field(default_factory=list)
    relationships: dict[str, int] = Field(default_factory=dict)
    assets: dict[str, Any] = Field(default_factory=dict)


class ActionProposal(BaseModel):
    """角色提出的行动意图。

    Pydantic 只负责结构与范围校验；"余额是否足够" 这类世界规则由 Validator 负责。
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
    world_time: int
    sequence_id: int
    actor_id: str | None = None
    target_id: str | None = None
    location_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    observers: list[str] = Field(default_factory=list)
    importance: int = 1
    # 私密事件不向同地点全员广播，只有参与者与显式 observers/audience 可知。
    is_private: bool = False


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
    """可见角色摘要：只含公开信息，不含资金、隐藏目标与信念。"""

    id: str
    name: str
    tier: Literal[1, 2, 3]
    location_id: str
    cultivation: str
    personality: list[str] = Field(default_factory=list)
    relationship_to_self: int = 0


class ItemSummary(BaseModel):
    """可见物品摘要：竞价中的当前最高价是公开信息。"""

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
    # 透传 Item.attributes，供插件渲染题材化的物品描述。
    attributes: dict[str, Any] = Field(default_factory=dict)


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
    # 站内公共遥测/世界广播（所有角色可见的全局状态，由插件钩子生成）。
    world_notes: list[str] = Field(default_factory=list)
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
    "same_item",
    "secret_copresence",
    "interest_conflict",
    "relationship_shift",
    "resource_crisis",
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
    # 由 world_rules.yaml 按场景 Tag 动态注入的只读硬约束文本。
    world_rules: list[str] = Field(default_factory=list)


PacingMode = Literal["montage", "standard", "slow_burn", "closeup"]


class CloseupCard(BaseModel):
    """受控随机风格化卡（例如“油画特写”）：冻结时间，只放大局部质感。"""

    id: str
    prompt: str
    min_words: int = 300
    max_words: int = 500


class SceneDraft(BaseModel):
    title: str
    text: str


class Critique(BaseModel):
    fact_violations: list[str] = Field(default_factory=list)
    # 软警告：不触发重写、不影响事实硬门，只留痕供润色参考。
    warnings: list[str] = Field(default_factory=list)
    continuity_issues: list[str] = Field(default_factory=list)
    character_consistency: str = ""
    quality_score: int = 0
    revision_needed: bool = False
    feedback: str = ""
    hook_comment: str = ""


class SceneBeat(BaseModel):
    """场景节拍：某一时段、某一地点的一场戏（零 LLM 纯规则产出）。"""

    scene_no: int
    location_id: str
    location_name: str
    tick_start: int
    tick_end: int
    present_characters: list[str] = Field(default_factory=list)
    goal: str = ""
    tension: str = ""
    source_event_ids: list[str] = Field(default_factory=list)
    # 已固化地点陈设：后续章节分镜必须带上，避免前后矛盾。
    locked_details: list[str] = Field(default_factory=list)
    # 节奏 / 字数预算 / 受控随机特写卡（默认值保证向后兼容）。
    pacing: PacingMode = "standard"
    target_words: int = 600
    closeup_card: CloseupCard | None = None


class ChapterBeatSheet(BaseModel):
    """章节分镜草案：章目标 + 相位 + 场景节拍 + 已固化细节 + 未公开线索。"""

    chapter_no: int
    phase_id: str = ""
    goal: str
    scenes: list[SceneBeat] = Field(default_factory=list)
    locked_details: dict[str, list[str]] = Field(default_factory=dict)
    open_threads: list[str] = Field(default_factory=list)
    storylets: list[str] = Field(default_factory=list)


class OutlineScene(BaseModel):
    """长文流水线的大纲场景：按地点/POV 聚合的整场戏，而非按 tick 碎切。"""

    scene_no: int
    location_id: str
    pov_character_id: str = ""
    present_character_ids: list[str] = Field(default_factory=list)
    purpose: str = ""
    entry_emotion: str = ""
    conflict_turn: str = ""
    exit_hook: str = ""
    source_event_ids: list[str] = Field(default_factory=list)
    target_words: int = 1000


class ChapterOutline(BaseModel):
    """戏剧大纲：大纲阶段由确定性 OutlineCritic 先过事实硬门，再交给 Writer。"""

    chapter_no: int
    title: str = ""
    synopsis: str = ""
    scenes: list[OutlineScene] = Field(default_factory=list)

    def render_text(self) -> str:
        lines = [f"第 {self.chapter_no} 章 · {self.title or '未命名'}", self.synopsis]
        for scene in self.scenes:
            lines.append(
                f"第{scene.scene_no}场 [{scene.location_id}] POV={scene.pov_character_id} "
                f"约{scene.target_words}字"
            )
            lines.append(f"  入场情绪：{scene.entry_emotion}")
            lines.append(f"  冲突转折：{scene.conflict_turn}")
            lines.append(f"  退场钩子：{scene.exit_hook}")
            lines.append(f"  依据事件：{', '.join(scene.source_event_ids)}")
        return "\n".join(lines)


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
    outline: ChapterOutline | None = None
