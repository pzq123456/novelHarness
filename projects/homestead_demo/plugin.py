"""落霞谷开荒题材插件：种田/基建短篇试水（零 LLM 可跑）。

======================================================================
动作词表（P0 之后 ActionType 已放宽为 str，动作名由插件自定义）
======================================================================
    action_type    amount        题材含义
    ------------   -----------   ------------------------------------------------
    claim_field    -             占下肥沃灵田的使用权（争夺）
    claim_spring   -             旱灾时独占泉渠（独吞水源）
    sow            1..现有种子   播种（消耗对应角色的灵谷种）
    irrigate       1..现有存水   取水浇田（非播种者参与即视为合作灌溉）
    talk           -             商议（沿用引擎通用 DialogueSpoken）
    observe        -             查看（沿用引擎通用 ObservationMade）
    wait           -             观望（沿用引擎通用 CharacterWaited）

======================================================================
机制分区（未来可整体抽成 mechanisms/farming.py / mechanisms/economy.py）
======================================================================
* 「种植 / 生长 / 灌溉 / 旱灾 / 收获」全部封装成本文件里与插件类解耦的模块函数
  （见下方 ``mechanism: farming`` 区块），入参就是 ``WorldState`` + 基本类型，
  不依赖 ``SimulationSession`` / 引擎钩子，方便后续搬到可复用机制库。
* 灵田机制状态暂存于 ``world.extras["farming"]["field"]``（P0/G3 之后不再借用
  ``Faction.assets``）；种子/粮囤通过 ``Item.attributes["kind"]`` 识别，不再依赖 id 常量表。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from engine.context import base_available_actions
from engine.events import make_event
from engine.plugin import StoryPlugin
from engine.schemas import (
    ActionProposal,
    CharacterContext,
    CloseupCard,
    ItemSummary,
    Tension,
    ValidationResult,
    WorldEvent,
)
from engine.state import WorldState

PROJECT_DIR = Path(__file__).resolve().parent
RULES_PATH = PROJECT_DIR / "world_rules.yaml"
STORY_GRAPH_PATH = PROJECT_DIR / "story_graph.yaml"
CLOSEUP_CARDS_PATH = PROJECT_DIR / "closeup_cards.yaml"

LOCATION_ID = "luoxia_valley"
FIELD_ITEM_ID = "fertile_field"
WATER_ITEM_ID = "spring_water"

FARMING_EXTRAS_KEY = "farming"
FIELD_EXTRAS_KEY = "field"

# 机制数值锚点（与 world_rules.yaml 的 numeric_anchors 对齐）
YIELD_PER_SEED = 2
COOPERATION_BONUS = 2
MAX_WATER_IN_DROUGHT = 2
SETTLEMENT_TICK = 3

_ACTION_ORDER = (
    "claim_field",
    "claim_spring",
    "sow",
    "irrigate",
    "talk",
    "observe",
    "leave",
    "wait",
)

_FIELD_DEFAULTS: dict[str, Any] = {
    "stage": "fallow",
    "planted_by": None,
    "seeds_sown": 0,
    "drought": False,
    "irrigation": 0,
    "irrigators": [],
    "cooperation": False,
    "harvest": {},
}

_STYLE_GUIDE = (
    "中文田园小说，第三人称限知叙事，质朴克制；"
    "以节气、泥土、水渠、口粮等具体细节推进，不罗列数值；"
    "每章 800～1200 字，结尾留下余味与未决的抉择。"
)

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def _cn_to_int(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    total = 0
    current = 0
    for char in text:
        if char in _CN_DIGITS:
            current = _CN_DIGITS[char]
        elif char in _CN_UNITS:
            total += (current or 1) * _CN_UNITS[char]
            current = 0
        else:
            return None
    return total + current


def _reject(action: ActionProposal | None, reason: str, errors: list[str]) -> ValidationResult:
    return ValidationResult(accepted=False, reason=reason, errors=errors, action=action)


def _name(world: WorldState, character_id: str | None, default: str = "某人") -> str:
    if character_id is None:
        return default
    character = world.characters.get(character_id)
    return character.name if character is not None else default


# ===========================================================================
# mechanism: farming —— 种植 / 灌溉 / 旱灾 / 收获（纯函数，可抽离）
# ===========================================================================


def field_state(world: WorldState) -> dict[str, Any]:
    """只读读取灵田机制状态（``world.extras["farming"]["field"]``）；不修改 world。"""
    farming = world.extras.get(FARMING_EXTRAS_KEY)
    stored: dict[str, Any] | None = None
    if isinstance(farming, dict):
        raw = farming.get(FIELD_EXTRAS_KEY)
        if isinstance(raw, dict):
            stored = raw
    state: dict[str, Any] = dict(_FIELD_DEFAULTS)
    state["irrigators"] = []
    state["harvest"] = {}
    if stored is not None:
        state.update(stored)
    state["irrigators"] = list(state.get("irrigators") or [])
    state["harvest"] = dict(state.get("harvest") or {})
    return state


def _mut_field(world: WorldState) -> dict[str, Any]:
    """取得可写的灵田状态字典（只在 apply_event 路径里调用）。"""
    farming = world.extras.get(FARMING_EXTRAS_KEY)
    if not isinstance(farming, dict):
        farming = {}
        world.extras[FARMING_EXTRAS_KEY] = farming
    raw = farming.get(FIELD_EXTRAS_KEY)
    if not isinstance(raw, dict):
        raw = dict(_FIELD_DEFAULTS)
        raw["irrigators"] = []
        raw["harvest"] = {}
        farming[FIELD_EXTRAS_KEY] = raw
    return raw


def find_item(world: WorldState, kind: str, holder: str | None = None):
    """按 ``Item.attributes["kind"]``（可选 holder）查找物品，避免依赖 id 约定。"""
    for item in world.items.values():
        attrs = item.attributes or {}
        if attrs.get("kind") != kind:
            continue
        if holder is not None and attrs.get("holder") != holder:
            continue
        return item
    return None


def seed_item_for(world: WorldState, actor_id: str):
    return find_item(world, "seed", actor_id)


def grain_item_for(world: WorldState, actor_id: str):
    return find_item(world, "grain", actor_id)


def claim_field(world: WorldState, actor_id: str) -> None:
    field = world.items.get(FIELD_ITEM_ID)
    if field is not None:
        field.owner_id = actor_id


def claim_spring(world: WorldState, actor_id: str) -> None:
    water = world.items.get(WATER_ITEM_ID)
    if water is not None:
        water.owner_id = actor_id


def sow(world: WorldState, actor_id: str, seeds: int) -> None:
    """播种：扣减该角色的灵谷种并重置灵田生长状态。"""
    seed_item = seed_item_for(world, actor_id)
    if seed_item is not None:
        seed_item.quantity = max(0, seed_item.quantity - seeds)
    state = _mut_field(world)
    state.update(
        {
            "stage": "planted",
            "planted_by": actor_id,
            "seeds_sown": seeds,
            "drought": False,
            "irrigation": 0,
            "irrigators": [],
            "cooperation": False,
            "harvest": {},
        }
    )


def strike_drought(world: WorldState) -> None:
    """旱灾：标记旱情，并把泉渠水位压到只剩够浇一遍田。"""
    state = _mut_field(world)
    state["drought"] = True
    water = world.items.get(WATER_ITEM_ID)
    if water is not None:
        water.quantity = min(water.quantity, MAX_WATER_IN_DROUGHT)


def irrigate(world: WorldState, actor_id: str, water_units: int) -> None:
    """浇水：扣泉渠水、累计灌溉量；非播种者参与即计为合作灌溉。"""
    water = world.items.get(WATER_ITEM_ID)
    if water is not None:
        water.quantity = max(0, water.quantity - water_units)
    state = _mut_field(world)
    state["irrigation"] = int(state.get("irrigation") or 0) + water_units
    irrigators = list(state.get("irrigators") or [])
    if actor_id and actor_id not in irrigators:
        irrigators.append(actor_id)
    state["irrigators"] = irrigators
    planted_by = state.get("planted_by")
    if planted_by and actor_id and actor_id != planted_by:
        state["cooperation"] = True


def compute_harvest(world: WorldState) -> tuple[int, dict[str, int], str]:
    """秋收结算（纯计算，不改状态）：返回 (总产量, 各人份数, 说明)。"""
    state = field_state(world)
    planted_by = state.get("planted_by")
    seeds = int(state.get("seeds_sown") or 0)
    if not planted_by or seeds <= 0:
        return 0, {}, "无人播种，灵田撂荒，颗粒无收"

    base = seeds * YIELD_PER_SEED
    drought = bool(state.get("drought"))
    irrigation = int(state.get("irrigation") or 0)
    cooperation = bool(state.get("cooperation"))

    if drought and irrigation <= 0:
        return 0, {planted_by: 0}, "春旱无救，禾苗枯死，颗粒无收"

    total = base + (COOPERATION_BONUS if cooperation else 0)
    if cooperation:
        helpers = [
            cid for cid in sorted({*state.get("irrigators", []), planted_by})
            if cid in world.characters
        ]
        count = len(helpers) or 1
        share = total // count
        shares = {cid: share for cid in helpers}
        shares[planted_by] += total - share * count  # 余数归播种者
        note = (
            "春旱之下两家合力引水，收成平分"
            if drought
            else "两家合力侍弄，收成平分"
        )
    else:
        shares = {planted_by: total}
        note = (
            "独力引水保苗，收成全归播种者"
            if drought
            else "风调雨顺，收成全归播种者"
        )
    return total, shares, note


def apply_harvest(world: WorldState, shares: dict[str, int]) -> None:
    for cid, amount in shares.items():
        grain = grain_item_for(world, cid)
        if grain is not None:
            grain.quantity += int(amount)
    state = _mut_field(world)
    state["stage"] = "harvested"
    state["harvest"] = {str(cid): int(amount) for cid, amount in shares.items()}


def _stage_label(state: dict[str, Any]) -> str:
    labels = {
        "fallow": "撂荒待播",
        "planted": "已播种",
        "harvested": "已秋收",
    }
    return labels.get(str(state.get("stage")), str(state.get("stage")))


# ===========================================================================
# 行动校验（自然动作词表：claim_field / claim_spring / sow / irrigate）
# ===========================================================================


def _validate_claim_field(
    proposal: ActionProposal, world: WorldState, actor: Any
) -> ValidationResult:
    field = world.items.get(FIELD_ITEM_ID)
    if field is None:
        return _reject(proposal, "未知灵田", ["unknown field"])
    if field.location_id != actor.location_id:
        return _reject(proposal, "你不在灵田边", ["actor is not at the field"])
    if field.owner_id == actor.id:
        return _reject(proposal, "你已经占下这块灵田", ["already claimed"])
    if field.owner_id is not None:
        return _reject(
            proposal,
            f"灵田已被 {_name(world, field.owner_id)} 占下",
            ["field already claimed"],
        )
    return ValidationResult(
        accepted=True, reason=f"{actor.name} 占下肥沃灵田", action=proposal
    )


def _validate_claim_spring(
    proposal: ActionProposal, world: WorldState, actor: Any
) -> ValidationResult:
    water = world.items.get(WATER_ITEM_ID)
    if water is None:
        return _reject(proposal, "未知水源", ["unknown water"])
    if water.location_id != actor.location_id:
        return _reject(proposal, "你不在泉渠边", ["actor is not at the water"])
    state = field_state(world)
    if not state.get("drought"):
        return _reject(
            proposal, "风调雨顺，泉渠的水还够用，不必独占", ["no drought yet"]
        )
    if water.owner_id == actor.id:
        return _reject(proposal, "泉眼已在你的掌控中", ["already claimed"])
    if water.owner_id is not None:
        return _reject(
            proposal,
            f"泉眼已被 {_name(world, water.owner_id)} 独吞",
            ["spring already claimed"],
        )
    return ValidationResult(
        accepted=True, reason=f"{actor.name} 独占泉渠", action=proposal
    )


def _validate_sow(
    proposal: ActionProposal, world: WorldState, actor: Any
) -> ValidationResult:
    field = world.items.get(FIELD_ITEM_ID)
    if field is None:
        return _reject(proposal, "未知灵田", ["unknown field"])
    if field.location_id != actor.location_id:
        return _reject(proposal, "你不在灵田边", ["actor is not at the field"])
    if field.owner_id != actor.id:
        return _reject(
            proposal, "还没有这块灵田的使用权", ["actor does not own the field"]
        )
    state = field_state(world)
    if state.get("stage") != "fallow":
        return _reject(
            proposal,
            f"灵田已经{_stage_label(state)}，不能重复播种",
            ["field is not fallow"],
        )
    seeds = proposal.amount
    if seeds is None or seeds < 1:
        return _reject(proposal, "播种需要提供种子数量 amount", ["missing seed amount"])
    seed_item = seed_item_for(world, actor.id)
    stock = seed_item.quantity if seed_item is not None else 0
    if stock < seeds:
        return _reject(
            proposal, f"灵谷种不足（现有 {stock} 粒）", ["insufficient seeds"]
        )
    return ValidationResult(
        accepted=True,
        reason=f"{actor.name} 在肥沃灵田播下 {seeds} 粒灵谷种",
        action=proposal,
    )


def _validate_irrigate(
    proposal: ActionProposal, world: WorldState, actor: Any
) -> ValidationResult:
    water = world.items.get(WATER_ITEM_ID)
    if water is None:
        return _reject(proposal, "未知水源", ["unknown water"])
    if water.location_id != actor.location_id:
        return _reject(proposal, "你不在泉渠边", ["actor is not at the water"])
    state = field_state(world)
    if state.get("stage") != "planted":
        return _reject(
            proposal, "灵田里还没有可灌溉的庄稼", ["field is not planted"]
        )
    if water.owner_id not in (None, actor.id):
        return _reject(
            proposal,
            f"泉眼已被 {_name(world, water.owner_id)} 独吞，你取不到水",
            ["spring is hoarded by someone else"],
        )
    units = proposal.amount if proposal.amount is not None else 1
    if units < 1:
        return _reject(proposal, "灌溉至少需要一份水", ["invalid water amount"])
    if units > water.quantity:
        return _reject(
            proposal, f"泉渠存水不足（现有 {water.quantity} 份）", ["insufficient water"]
        )
    return ValidationResult(
        accepted=True,
        reason=f"{actor.name} 从泉渠取水 {units} 份浇灌灵田",
        action=proposal,
    )


def _merge_overrides(payload: dict[str, Any], overrides: Any) -> dict[str, Any]:
    if isinstance(overrides, dict):
        payload = {**payload, **overrides}
    return payload


# ===========================================================================
# 题材插件
# ===========================================================================


class HomesteadPlugin(StoryPlugin):
    """落霞谷开荒：春播争田 + 旱灾抉择 + 收成分配的田园短篇。"""

    id = "homestead_demo"
    tags = ("farming", "homestead", "low_fantasy")

    def __init__(
        self,
        *,
        rules_path: str | Path | None = RULES_PATH,
        story_graph_path: str | Path | None = STORY_GRAPH_PATH,
        closeup_cards_path: str | Path | None = CLOSEUP_CARDS_PATH,
        settlement_tick: int | None = SETTLEMENT_TICK,
        closeup_probability: float | None = None,
    ) -> None:
        super().__init__(
            rules_path=rules_path,
            story_graph_path=story_graph_path,
            settlement_tick=settlement_tick,
        )
        self.closeup_cards_path = (
            Path(closeup_cards_path) if closeup_cards_path is not None else None
        )
        self._closeup_config: dict[str, Any] | None = None
        self._closeup_probability_override = closeup_probability

    # ------------------------------------------------------------------
    # 受控随机风格化：closeup 卡池（来自 closeup_cards.yaml）
    # ------------------------------------------------------------------

    def _closeup_config_data(self) -> dict[str, Any]:
        if self._closeup_config is None:
            if self.closeup_cards_path is not None and self.closeup_cards_path.exists():
                raw = yaml.safe_load(self.closeup_cards_path.read_text(encoding="utf-8"))
                self._closeup_config = raw if isinstance(raw, dict) else {}
            else:
                self._closeup_config = {}
        return self._closeup_config

    def closeup_cards(self) -> list[CloseupCard]:
        cards: list[CloseupCard] = []
        for item in self._closeup_config_data().get("cards", []) or []:
            cards.append(CloseupCard.model_validate(item))
        return cards

    def closeup_probability(self) -> float:
        if self._closeup_probability_override is not None:
            return float(self._closeup_probability_override)
        return float(self._closeup_config_data().get("probability", 0.8))

    # ------------------------------------------------------------------
    # 行动校验
    # ------------------------------------------------------------------

    def validate_action(
        self, proposal: ActionProposal, world: WorldState, actor: Any
    ) -> ValidationResult | None:
        action_type = proposal.action_type
        if action_type == "claim_field":
            return _validate_claim_field(proposal, world, actor)
        if action_type == "claim_spring":
            return _validate_claim_spring(proposal, world, actor)
        if action_type == "sow":
            return _validate_sow(proposal, world, actor)
        if action_type == "irrigate":
            return _validate_irrigate(proposal, world, actor)
        # talk / observe / leave / wait 交给引擎通用校验；未知动作交给引擎兜底拒绝。
        return None

    # ------------------------------------------------------------------
    # 行动 → 事件
    # ------------------------------------------------------------------

    def event_for_action(
        self, proposal: ActionProposal, result: ValidationResult, **kwargs: Any
    ) -> WorldEvent | None:
        action_type = proposal.action_type
        overrides = kwargs.get("payload_overrides")
        common = {
            "sequence_id": kwargs["sequence_id"],
            "world_time": kwargs["world_time"],
            "actor_id": proposal.actor_id,
            "location_id": kwargs.get("location_id") or LOCATION_ID,
            "causation_id": kwargs.get("causation_id"),
        }

        if action_type == "claim_field":
            return make_event(
                "FieldClaimed",
                target_id=FIELD_ITEM_ID,
                payload=_merge_overrides(
                    {"item_id": FIELD_ITEM_ID, "claimant": proposal.actor_id}, overrides
                ),
                importance=6,
                **common,
            )
        if action_type == "claim_spring":
            return make_event(
                "SpringClaimed",
                target_id=WATER_ITEM_ID,
                payload=_merge_overrides(
                    {"item_id": WATER_ITEM_ID, "claimant": proposal.actor_id}, overrides
                ),
                importance=7,
                **common,
            )
        if action_type == "sow":
            return make_event(
                "FieldPlanted",
                target_id=FIELD_ITEM_ID,
                payload=_merge_overrides(
                    {"item_id": FIELD_ITEM_ID, "seeds": proposal.amount}, overrides
                ),
                importance=7,
                **common,
            )
        if action_type == "irrigate":
            return make_event(
                "IrrigationDone",
                target_id=FIELD_ITEM_ID,
                payload=_merge_overrides(
                    {
                        "item_id": FIELD_ITEM_ID,
                        "water": proposal.amount if proposal.amount is not None else 1,
                    },
                    overrides,
                ),
                importance=6,
                **common,
            )
        return None

    # ------------------------------------------------------------------
    # 事件 → 状态
    # ------------------------------------------------------------------

    def apply_event(self, world: WorldState, event: WorldEvent) -> None:
        event_type = event.event_type
        payload = event.payload
        if event_type == "FieldClaimed":
            claimant = payload.get("claimant") or event.actor_id
            if claimant:
                claim_field(world, str(claimant))
        elif event_type == "SpringClaimed":
            if event.actor_id:
                claim_spring(world, event.actor_id)
        elif event_type == "FieldPlanted":
            if event.actor_id:
                sow(world, event.actor_id, int(payload.get("seeds") or 0))
        elif event_type == "DroughtStruck":
            strike_drought(world)
        elif event_type == "IrrigationDone":
            if event.actor_id:
                irrigate(world, event.actor_id, int(payload.get("water") or 1))
        elif event_type == "HarvestSettled":
            shares = {
                str(cid): int(amount)
                for cid, amount in (payload.get("shares") or {}).items()
            }
            apply_harvest(world, shares)
        # SpringOpened / CharacterWaited / DialogueSpoken / ObservationMade /
        # ActionRejected 等不改变世界客观状态。

    # ------------------------------------------------------------------
    # 可用行动
    # ------------------------------------------------------------------

    def available_actions(self, world: WorldState, character_id: str) -> list[str]:
        actor = world.characters[character_id]
        candidates = base_available_actions(world, character_id)
        state = field_state(world)

        field = world.items.get(FIELD_ITEM_ID)
        if field is not None and field.location_id == actor.location_id:
            if field.owner_id is None:
                candidates.add("claim_field")
            elif field.owner_id == actor.id and state.get("stage") == "fallow":
                seed_item = seed_item_for(world, actor.id)
                if seed_item is not None and seed_item.quantity > 0:
                    candidates.add("sow")

        water = world.items.get(WATER_ITEM_ID)
        if water is not None and water.location_id == actor.location_id:
            if state.get("drought") and water.owner_id is None:
                candidates.add("claim_spring")
            if (
                state.get("stage") == "planted"
                and water.owner_id in (None, actor.id)
                and water.quantity >= 1
            ):
                candidates.add("irrigate")
        return [action for action in _ACTION_ORDER if action in candidates]

    # ------------------------------------------------------------------
    # 生命周期：开局 / 秋收结算
    # ------------------------------------------------------------------

    def on_start(self, session: Any) -> list[WorldEvent]:
        world = session.world
        return [
            make_event(
                "SpringOpened",
                sequence_id=world.next_sequence_id,
                world_time=world.world_time,
                location_id=LOCATION_ID,
                payload={
                    "text": "落霞谷开春，春播开始，谷中只有一块肥沃灵田",
                    "public_belief": "春播已开，灵田只此一块",
                },
                importance=5,
            )
        ]

    def on_settle(self, session: Any) -> list[WorldEvent]:
        world = session.world
        state = field_state(world)
        total, shares, note = compute_harvest(world)
        event = make_event(
            "HarvestSettled",
            sequence_id=world.next_sequence_id,
            world_time=world.world_time,
            location_id=LOCATION_ID,
            causation_id=session.last_event_id,
            payload={
                "item_id": FIELD_ITEM_ID,
                "seeds": int(state.get("seeds_sown") or 0),
                "drought": bool(state.get("drought")),
                "irrigation": int(state.get("irrigation") or 0),
                "cooperation": bool(state.get("cooperation")),
                "yield": total,
                "shares": shares,
                "note": note,
                "reason": note,
                "public_belief": "秋收已定",
            },
            importance=9,
        )
        session.commit(event)
        return [event]

    # ------------------------------------------------------------------
    # Director：张力与场景目标
    # ------------------------------------------------------------------

    def tensions(
        self, world: WorldState, views: dict, events: list[WorldEvent]
    ) -> list[Tension]:
        tensions: list[Tension] = []
        field = world.items.get(FIELD_ITEM_ID)
        state = field_state(world)
        if field is not None and field.owner_id is None:
            claimants = sorted(world.characters)
            if len(claimants) >= 2:
                names = "、".join(_name(world, cid) for cid in claimants)
                tensions.append(
                    Tension(
                        kind="same_item",
                        description=f"肥沃灵田尚无归属，{names} 都在争",
                        severity=8,
                        evidence_event_ids=[e.event_id for e in events[-4:]],
                    )
                )
        if state.get("drought"):
            water = world.items.get(WATER_ITEM_ID)
            if water is not None and water.quantity <= MAX_WATER_IN_DROUGHT:
                tensions.append(
                    Tension(
                        kind="same_item",
                        description="春旱之下泉渠存水只够浇一遍田：独吞还是合作",
                        severity=9,
                        evidence_event_ids=[
                            e.event_id for e in events if e.event_type == "DroughtStruck"
                        ][-2:],
                    )
                )
        return tensions

    def scene_goal(self, chapter_no: int, tensions: list[Tension]) -> str:
        if chapter_no == 1:
            return "开春争田：一块肥沃灵田、两份种子；谁先落锄，谁就要面对天时"
        return ""

    # ------------------------------------------------------------------
    # 渲染：提示词资源/物品行、事件描述、文风、事实口径
    # ------------------------------------------------------------------

    def describe_resources(self, context: CharacterContext) -> list[str]:
        """角色决策提示词里的自身资源行：只描述种子/粮囤，不出现资金/竞价字段。"""
        persona_id = context.character.id
        seed_item = next(
            (
                item for item in context.available_items
                if item.attributes.get("kind") == "seed"
                and item.attributes.get("holder") == persona_id
            ),
            None,
        )
        grain_item = next(
            (
                item for item in context.available_items
                if item.attributes.get("kind") == "grain"
                and item.attributes.get("holder") == persona_id
            ),
            None,
        )
        lines: list[str] = []
        if seed_item is not None:
            lines.append(f"你的灵谷种：{seed_item.quantity} 粒。")
        if grain_item is not None:
            lines.append(f"你的粮囤：{grain_item.quantity} 斗。")
        return lines

    def describe_item_summary(self, item: ItemSummary) -> str:
        """角色决策提示词里的物品行：按题材语义描述，不显示标价/最高出价字段。"""
        kind = item.attributes.get("kind")
        if kind == "field":
            usage = "尚未定归属" if item.owner_id is None else "已有归属"
            return f"{item.name}（{item.description}；使用权：{usage}）"
        if kind == "water":
            status = "已被一人独吞" if item.owner_id else "仍属公用"
            return f"{item.name}（{item.description}；存量 {item.quantity} 份；{status}）"
        if kind == "seed":
            return f"{item.name}（{item.quantity} 粒）"
        if kind == "grain":
            return f"{item.name}（{item.quantity} 斗）"
        return f"{item.name}（{item.description or '无描述'}）"

    def describe_event(
        self, event: WorldEvent, world: WorldState, viewer_id: str
    ) -> str | None:
        payload = event.payload
        event_type = event.event_type
        actor_name = _name(world, event.actor_id)

        if event_type == "SpringOpened":
            return str(payload.get("text") or "落霞谷开春，春播开始")
        if event_type == "FieldClaimed":
            claimant = _name(world, payload.get("claimant") or event.actor_id)
            return f"{claimant} 占下了肥沃灵田的使用权"
        if event_type == "SpringClaimed":
            return f"{actor_name} 把泉渠的水引向自家地头，要独吞水源"
        if event_type == "FieldPlanted":
            return f"{actor_name} 在肥沃灵田播下 {payload.get('seeds')} 粒灵谷种"
        if event_type == "IrrigationDone":
            return f"{actor_name} 从泉渠取水 {payload.get('water')} 份浇灌灵田"
        if event_type == "DroughtStruck":
            return str(payload.get("text") or "春旱突至，灵田龟裂")
        if event_type == "HarvestSettled":
            total = int(payload.get("yield") or 0)
            shares = payload.get("shares") or {}
            note = str(payload.get("note") or payload.get("reason") or "秋收结算")
            parts = [f"秋收结算：{note}"]
            if total <= 0:
                parts.append("颗粒无收")
            else:
                parts.append(f"共收 {total} 斗")
                for cid in sorted(shares):
                    parts.append(f"{_name(world, cid)}得 {shares[cid]} 斗")
            return "，".join(parts)
        return None

    def style_guide(self) -> str:
        return _STYLE_GUIDE

    def narrative_facts(
        self, world: WorldState, history: list[WorldEvent], relevant: list[str]
    ) -> list[str]:
        state = field_state(world)
        facts: list[str] = []

        field = world.items.get(FIELD_ITEM_ID)
        owner = field.owner_id if field is not None else None
        owner_label = _name(world, owner) if owner else "尚未定归属"
        facts.append(f"肥沃灵田的使用权归 {owner_label}")
        facts.append(
            "灵田进度："
            f"{_stage_label(state)}；"
            f"已播种 {int(state.get('seeds_sown') or 0)} 粒；"
            f"已灌溉 {int(state.get('irrigation') or 0)} 份水；"
            f"旱灾={'是' if state.get('drought') else '否'}；"
            f"合作={'是' if state.get('cooperation') else '否'}"
        )

        water = world.items.get(WATER_ITEM_ID)
        if water is not None:
            water_owner = _name(world, water.owner_id, "公用") if water.owner_id else "公用"
            facts.append(f"泉渠存水 {water.quantity} 份，归属：{water_owner}")

        for cid in sorted(relevant):
            character = world.characters.get(cid)
            if character is None:
                continue
            parts = [character.name]
            seed_item = seed_item_for(world, cid)
            if seed_item is not None:
                parts.append(f"剩余灵谷种 {seed_item.quantity} 粒")
            grain = grain_item_for(world, cid)
            if grain is not None:
                parts.append(f"粮囤 {grain.quantity} 斗")
            facts.append("，".join(parts))

        harvest = state.get("harvest") or {}
        if harvest:
            share_text = "、".join(
                f"{_name(world, cid)}{amount} 斗" for cid, amount in sorted(harvest.items())
            )
            facts.append(f"秋收分配：{share_text}")
        return facts

    def allowed_amounts(self, world: WorldState, history: list[WorldEvent]) -> set[int]:
        numbers: set[int] = set()
        for item in world.items.values():
            numbers.add(int(item.quantity))
        state = field_state(world)
        for key in ("seeds_sown", "irrigation"):
            numbers.add(int(state.get(key) or 0))
        for event in history:
            for key in ("seeds", "water", "yield", "severity", "amount"):
                value = event.payload.get(key)
                if isinstance(value, (int, float)):
                    numbers.add(int(value))
            shares = event.payload.get("shares")
            if isinstance(shares, dict):
                for value in shares.values():
                    if isinstance(value, (int, float)):
                        numbers.add(int(value))
        return numbers

    def critic_checks(
        self, draft_text: str, context: Any, world: WorldState
    ) -> tuple[list[str], list[str]]:
        """双层确定性检查：事实类硬错误 + 时代词汇软警告。"""
        hard: list[str] = []
        soft: list[str] = []
        state = field_state(world)

        # --- 硬错误 1：虚构收成数额（仅在秋收结算落账之后才有可核对的“斗”数） ---
        if state.get("harvest"):
            allowed_numbers = set(context.allowed_amounts) | {
                int(number)
                for fact in context.facts_to_preserve
                for number in re.findall(r"\d+", fact)
            }
            for match in re.finditer(r"([零一二两三四五六七八九十百千0-9]+)\s*斗", draft_text):
                value = _cn_to_int(match.group(1))
                if value is not None and value not in allowed_numbers:
                    hard.append(f"出现了账本没有的收成数额：{match.group(0)}")

        # --- 硬错误 2：灵田归属写错 ---
        field = world.items.get(FIELD_ITEM_ID)
        if field is not None and field.owner_id in world.characters:
            owner = world.characters[field.owner_id]
            for cid in context.relevant_characters:
                character = world.characters.get(cid)
                if character is None or cid == field.owner_id:
                    continue
                for verb in ("占下", "占有", "夺得", "抢得", "拥有"):
                    if (
                        f"{character.name}{verb}这块灵田" in draft_text
                        or f"{character.name} {verb} 这块灵田" in draft_text
                        or f"{character.name}{verb}肥沃灵田" in draft_text
                        or f"{character.name} {verb} 肥沃灵田" in draft_text
                    ):
                        hard.append(
                            f"灵田归属写错：{character.name} 并未 {verb} 灵田（归 {owner.name}）"
                        )

        # --- 软警告：不属于落霞谷的时代词汇 ---
        for phrase in ("化肥", "农药", "拖拉机", "抽水机", "水泵", "塑料", "电线"):
            if phrase in draft_text:
                soft.append(f"出现不属于落霞谷的时代词汇：{phrase}")
        return hard, soft

    # ------------------------------------------------------------------
    # 报告
    # ------------------------------------------------------------------

    def run_summary(self, run: Any) -> str:
        world = run.world
        state = field_state(world)
        field = world.items.get(FIELD_ITEM_ID)
        owner = _name(world, field.owner_id, "未定") if field and field.owner_id else "未定"
        parts = [
            f"灵田归属 {owner}",
            f"旱灾={'是' if state.get('drought') else '否'}",
            f"合作={'是' if state.get('cooperation') else '否'}",
        ]
        harvest = state.get("harvest") or {}
        for cid in sorted(world.characters):
            if cid in harvest:
                parts.append(f"{_name(world, cid)}秋收 {harvest[cid]} 斗")
        parts.append(f"事件数 {len(run.events)}")
        return "；".join(parts)

    def report_columns(self, world: WorldState) -> list[str]:
        columns = ["灵田归属", "灵田进度", "泉渠存水"]
        columns += [
            f"{character.name}粮囤"
            for character in sorted(world.characters.values(), key=lambda c: c.id)
        ]
        return columns

    def report_values(self, world: WorldState) -> list[str]:
        state = field_state(world)
        field = world.items.get(FIELD_ITEM_ID)
        owner = _name(world, field.owner_id, "未定") if field and field.owner_id else "未定"
        water = world.items.get(WATER_ITEM_ID)
        values = [
            owner,
            f"{_stage_label(state)}（灌溉 {int(state.get('irrigation') or 0)} 份）",
            str(water.quantity) if water is not None else "-",
        ]
        values += [
            str(grain_item_for(world, cid).quantity)
            if grain_item_for(world, cid) is not None
            else "-"
            for cid in sorted(world.characters)
        ]
        return values
