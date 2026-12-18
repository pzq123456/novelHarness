"""从事件账本选择有叙事价值的事实，组装 Writer 唯一可见的 NarrativeContext。"""

from __future__ import annotations

from engine.events import INTERNAL_EVENT_TYPES
from engine.plugin import StoryPlugin
from engine.schemas import NarrativeContext, WorldEvent
from engine.state import WorldState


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
        # ModelCallFailed 等系统内部事件只入账审计，不进入叙事可见事实。
        and event.event_type not in INTERNAL_EVENT_TYPES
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
    world_rules: list[str] | None = None,
    plugin: StoryPlugin | None = None,
) -> NarrativeContext:
    # 归属变化、金额白名单、已公开信息都只允许看到 <= 当前章节结束时间的事实。
    # 归属变化必须看历史账本，但不能把未来章节的事件/数额泄露给本章。
    full_history = all_events if all_events is not None else events
    history = [event for event in full_history if event.world_time <= tick_end]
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

    # 题材事实（归属、数额、资源口径……）与文风由插件给出。
    facts: list[str] = []
    allowed_amounts: set[int] = set()
    style_guide = ""
    if plugin is not None:
        facts.extend(plugin.narrative_facts(world, history, relevant))
        allowed_amounts |= plugin.allowed_amounts(world, history)
        style_guide = plugin.style_guide()
    # 关系值是所有题材共通的客观事实。
    for character in world.characters.values():
        for other_id, value in character.relationships.items():
            if abs(value) >= 10 and other_id in world.characters and character.id < other_id:
                facts.append(f"{character.name} 与 {world.characters[other_id].name} 关系值 {value}")

    # 已公开信息必须扫描截至本章末的全部历史事件，避免前章公开的信念在本章被当回秘密。
    public = _public_strings(history)
    secrets: list[str] = []
    for cid in relevant:
        view = views.get(cid)
        if view is None:
            continue
        for belief in view.beliefs:
            target = f"{world.characters[cid].name} 私下相信：{belief}"
            if belief not in public:
                secrets.append(target)
        agenda = world.characters[cid].hidden_agenda
        if agenda:
            target = f"{world.characters[cid].name} 隐藏议程：{agenda}"
            if target not in secrets:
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
        style_guide=style_guide,
        world_rules=list(world_rules or []),
    )
