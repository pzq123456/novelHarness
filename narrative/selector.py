"""从事件账本选择有叙事价值的事实，组装 Writer 唯一可见的 NarrativeContext。"""

from __future__ import annotations

from domain.schemas import NarrativeContext, WorldEvent
from world.state import WorldState

_STYLE_GUIDE = (
    "中文仙侠小说，第三人称限知叙事，冷峻克制的白描；"
    "用具体动作、对话和环境呈现，不写事件流水账；"
    "每章 800～1200 字，结尾留下悬念或未解决的张力。"
)


def select_events(
    events: list[WorldEvent],
    tick_start: int,
    tick_end: int,
    *,
    min_importance: int = 1,
    limit: int = 16,
) -> list[WorldEvent]:
    """按重要度筛选本章事件，最终按 sequence_id 还原时间顺序。"""
    candidates = [
        event for event in events
        if tick_start <= event.world_time <= tick_end
        and event.importance >= min_importance
    ]
    selected = sorted(candidates, key=lambda e: (-e.importance, e.sequence_id))[:limit]
    return sorted(selected, key=lambda e: e.sequence_id)


def _public_strings(events: list[WorldEvent]) -> set[str]:
    public: set[str] = set()
    for event in events:
        for key in ("public_belief", "text", "verdict"):
            value = event.payload.get(key)
            if isinstance(value, str):
                public.add(value)
    return public


def build_narrative_context(
    events: list[WorldEvent],
    world: WorldState,
    views: dict,
    *,
    chapter_no: int,
    tick_start: int,
    tick_end: int,
    scene_goal: str,
    selected_events: list[WorldEvent] | None = None,
    all_events: list[WorldEvent] | None = None,
) -> NarrativeContext:
    # 归属变化必须看全程账本，不能只看本章事件。
    history = all_events if all_events is not None else events
    selected = selected_events if selected_events is not None else select_events(
        events, tick_start, tick_end
    )
    selected_ids = {event.event_id for event in selected}
    # 相关人物取自本章全部事件（含低重要度的观察/对话），避免漏掉掌握秘密的角色。
    relevant = sorted({
        actor for event in events
        for actor in ([event.actor_id] if event.actor_id else [])
    })
    relevant += sorted({
        event.target_id for event in events
        if event.target_id in world.characters and event.target_id not in relevant
    })

    facts: list[str] = []
    for item in world.items.values():
        if item.status in ("sold", "auction"):
            facts.append(f"{item.name} 归属 {item.owner_id or '尚未拍定'}（{item.status}）")
        transfers = [
            event for event in history
            if event.event_type in ("AuctionSettled", "ItemPurchased")
            and event.payload.get("item_id") == item.id
        ]
        if transfers:
            for transfer in transfers:
                facts.append(
                    f"{item.name} 成交价 {transfer.payload.get('price')} 灵石，"
                    f"买家 {transfer.payload.get('winner_id') or transfer.payload.get('buyer_id')}，"
                    f"卖家 {transfer.payload.get('seller_id')}"
                )
            facts.append(
                f"{item.name} 的归属变化只有上述 {len(transfers)} 次，"
                "此后没有任何转手、赊账、封存或回购事件"
            )
    bids = [
        event.payload.get("amount") for event in history
        if event.event_type == "BidPlaced" and event.payload.get("amount") is not None
    ]
    if bids:
        facts.append("出价记录：" + "、".join(str(amount) for amount in bids))
    for cid in relevant:
        character = world.characters[cid]
        facts.append(f"{character.name} 灵石 {character.spirit_stones}，位置 {character.location_id}")
    for character in world.characters.values():
        for other_id, value in character.relationships.items():
            if abs(value) >= 10 and other_id in world.characters and character.id < other_id:
                facts.append(f"{character.name} 与 {world.characters[other_id].name} 关系值 {value}")

    allowed_amounts: set[int] = set()
    for event in history:
        for key in ("amount", "price", "starting_price"):
            value = event.payload.get(key)
            if isinstance(value, (int, float)):
                allowed_amounts.add(int(value))
    allowed_amounts.update(character.spirit_stones for character in world.characters.values())

    public = _public_strings(events)
    secrets: list[str] = []
    for cid in relevant:
        view = views.get(cid)
        if view is None:
            continue
        for belief in view.beliefs:
            target = f"{world.characters[cid].name} 私下相信：{belief}"
            if belief not in public:
                secrets.append(target)

    return NarrativeContext(
        chapter_no=chapter_no,
        world_time_start=tick_start,
        world_time_end=tick_end,
        required_events=sorted(selected_ids),
        relevant_characters=relevant,
        facts_to_preserve=facts,
        secrets_to_hide=secrets,
        allowed_amounts=sorted(allowed_amounts),
        scene_goal=scene_goal,
        style_guide=_STYLE_GUIDE,
    )
