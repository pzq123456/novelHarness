"""最小 Director：纯 Python 规则检测冲突机会、选择激活角色、触发剧情种子。

第一版不调用 LLM，不做自主剧情规划。
"""

from __future__ import annotations

from domain.events import make_event
from domain.schemas import Direction, Tension, WorldEvent
from world.state import WorldState

_CHAPTER_GOALS = {
    1: "拍卖会上的筑基丹争夺：谁能在有限灵石内胜出",
    2: "拍卖落槌后，丹药来源的疑云在坊市扩散",
    3: "验货结果让丹药价值与彼此信任同时动摇",
    4: "卖家失踪，三人各怀心思试探利益交换",
    5: "秘密摊牌，旧日关系在对抗中重新结算",
}


def _event_ids(events: list[WorldEvent]) -> list[str]:
    return [event.event_id for event in events]


def detect_tensions(
    world: WorldState,
    views: dict,
    events: list[WorldEvent],
    *,
    lookback: int = 10,
) -> list[Tension]:
    """四类可判定的冲突机会：同物争夺、秘密共处、利益冲突、关系变化。"""
    tensions: list[Tension] = []
    recent = events[-lookback:]
    recent_ids = _event_ids(recent)

    # 1. 同一物品被多人争夺
    for item in world.items.values():
        if item.status not in ("auction", "sold"):
            continue
        contenders = {
            character.id
            for character in world.characters.values()
            if item.name in "".join(character.goals)
            or character.id == item.highest_bidder_id
            or any(
                event.event_type == "BidPlaced"
                and event.actor_id == character.id
                and event.payload.get("item_id") == item.id
                for event in recent
            )
        }
        if len(contenders) >= 2:
            tensions.append(
                Tension(
                    kind="same_item",
                    description=f"{item.name} 被 {len(contenders)} 名修士争夺",
                    severity=8,
                    evidence_event_ids=[
                        e.event_id for e in recent
                        if e.event_type in ("BidPlaced", "AuctionSettled")
                    ][-4:],
                )
            )

    # 2. 秘密与相关人物共处
    for character_id, view in views.items():
        if not view.beliefs:
            continue
        co_present = [
            other.id for other in world.characters.values()
            if other.id != character_id
            and other.location_id == world.characters[character_id].location_id
        ]
        if co_present:
            tensions.append(
                Tension(
                    kind="secret_copresence",
                    description=f"{world.characters[character_id].name} 掌握的秘密与在场人物相关",
                    severity=6,
                    evidence_event_ids=recent_ids[-3:],
                )
            )

    # 3. 利益冲突：负关系角色同处一地
    for character in world.characters.values():
        for other_id, value in character.relationships.items():
            other = world.characters.get(other_id)
            if (
                other
                and value <= -10
                and other.location_id == character.location_id
                and character.id < other_id  # 去重
            ):
                tensions.append(
                    Tension(
                        kind="interest_conflict",
                        description=f"{character.name} 与 {other.name} 关系紧张（{value}）",
                        severity=5,
                        evidence_event_ids=recent_ids[-3:],
                    )
                )

    # 4. 关系变化：近期的对话/观察发生在有嫌隙的角色之间
    for event in recent:
        if event.event_type not in ("DialogueSpoken", "ObservationMade"):
            continue
        actor = world.characters.get(event.actor_id or "")
        target = world.characters.get(event.target_id or event.payload.get("observed_id") or "")
        if actor and target and actor.id != target.id:
            value = actor.relationships.get(target.id, 0)
            if value <= -10:
                tensions.append(
                    Tension(
                        kind="relationship_shift",
                        description=f"{actor.name} 对 {target.name} 的敌意出现新动向",
                        severity=4,
                        evidence_event_ids=[event.event_id],
                    )
                )

    # 按严重度去重排序
    unique = {(t.kind, t.description): t for t in tensions}
    return sorted(unique.values(), key=lambda t: -t.severity)


def direct(
    world: WorldState,
    views: dict,
    events: list[WorldEvent],
    *,
    chapter_no: int,
    tick: int,
    max_actors: int = 3,
) -> Direction:
    """选择本 Tick 激活的角色、场景目标与剧情种子。"""
    tensions = detect_tensions(world, views, events)
    involvement: dict[str, int] = {}
    for tension in tensions:
        for eid in tension.evidence_event_ids:
            for event in events:
                if event.event_id == eid and event.actor_id:
                    involvement[event.actor_id] = involvement.get(event.actor_id, 0) + 1
    # 关系紧张 / 秘密共处的直接当事人
    for tension in tensions:
        if tension.kind == "secret_copresence":
            for cid, view in views.items():
                if view.beliefs:
                    involvement[cid] = involvement.get(cid, 0) + 2
        if tension.kind == "interest_conflict":
            for character in world.characters.values():
                if any(v <= -10 for v in character.relationships.values()):
                    involvement[character.id] = involvement.get(character.id, 0) + 2

    ranked = sorted(world.characters, key=lambda cid: (-involvement.get(cid, 0), cid))
    actor_ids = ranked[:max_actors]

    plot_seed: str | None = None
    event_types = {e.event_type for e in events}
    if chapter_no == 2:
        plot_seed = "rumor"
    elif chapter_no == 3 and world.items["foundation_pill"].status == "sold":
        plot_seed = "appraisal"
    elif chapter_no == 4 and "AppraisalResult" in event_types:
        plot_seed = "vendor_missing"
    elif chapter_no == 5 and "VendorMissing" in event_types:
        plot_seed = "secret_revealed"

    goal = _CHAPTER_GOALS.get(chapter_no, "局势继续推进")
    if tensions:
        goal += f"；当前张力：{tensions[0].description}"
    reason = (
        f"检测到 {len(tensions)} 项张力；激活 {', '.join(actor_ids)}；"
        + (f"触发剧情机会 {plot_seed}" if plot_seed else "本轮不注入新事件")
    )
    return Direction(
        chapter_no=chapter_no,
        tick=tick,
        actor_ids=actor_ids,
        tensions=tensions,
        scene_goal=goal,
        plot_seed=plot_seed,
        reason=reason,
    )


def build_plot_seed(
    seed: str,
    world: WorldState,
    *,
    tick: int,
    sequence_id: int,
    causation_id: str | None = None,
) -> WorldEvent | None:
    """把剧情机会转成客观事件；Writer 只能写已发生的种子，不得自行编造。"""
    item = world.items["foundation_pill"]
    location_id = item.location_id or next(iter(world.locations))
    common = {
        "sequence_id": sequence_id,
        "world_time": tick,
        "location_id": location_id,
        "causation_id": causation_id,
    }
    if seed == "rumor":
        return make_event(
            "RumorSpread",
            actor_id=None,
            payload={
                "text": "坊市里悄悄传开：那枚筑基丹的来路并不干净",
                "public_belief": "筑基丹来路存疑",
            },
            importance=6,
            **common,
        )
    if seed == "appraisal":
        return make_event(
            "AppraisalResult",
            payload={
                "item_id": item.id,
                "verdict": "来源存疑，药力不稳",
                "public_belief": "验货结果：丹药来源存疑",
            },
            importance=8,
            **common,
        )
    if seed == "vendor_missing":
        return make_event(
            "VendorMissing",
            payload={
                "text": "拍卖卖家一夜之间不见踪影",
                "public_belief": "卖家失踪",
            },
            importance=7,
            **common,
        )
    if seed == "secret_revealed":
        return make_event(
            "SecretRevealed",
            actor_id="su_yue",
            payload={
                "text": "苏月当众说出：卖家与李天明暗中往来",
                "public_belief": "卖家与李天明有勾连",
            },
            importance=9,
            **common,
        )
    return None
