"""事件感知与认知投影：把客观事件映射为角色个人视角。

这是"世界真相"与"角色所知"之间的唯一桥梁。信息传播（传闻）在 MVP 中
只做最小实现：对话的听众会"获知"事件，而非"亲历"事件。
"""

from __future__ import annotations

from engine.events import INTERNAL_EVENT_TYPES
from engine.schemas import CharacterView, WorldEvent
from engine.state import WorldState


def project_event(
    event: WorldEvent,
    world: WorldState,
    views: dict[str, CharacterView],
) -> dict[str, CharacterView]:
    """返回更新后的 views（不修改输入）。"""
    next_views = {cid: view.model_copy(deep=True) for cid, view in views.items()}

    # 模型调用失败等系统内部事件只入账审计，不进入任何角色认知。
    if event.event_type in INTERNAL_EVENT_TYPES:
        return next_views

    witnesses: set[str] = set(event.observers)
    if event.actor_id:
        witnesses.add(event.actor_id)
    if event.target_id and event.target_id in world.characters:
        witnesses.add(event.target_id)
    # 私密事件（如带 audience 的私聊）不向同地点全员广播，避免"私聊被全员目击"。
    if not event.is_private and event.location_id:
        witnesses.update(
            cid for cid, character in world.characters.items()
            if character.location_id == event.location_id
        )

    for cid in witnesses:
        view = next_views.setdefault(cid, CharacterView(character_id=cid))
        if event.event_id not in view.experienced_event_ids:
            view.experienced_event_ids.append(event.event_id)

    audience = event.payload.get("audience", [])
    if event.event_type == "DialogueSpoken":
        for cid in audience:
            view = next_views.setdefault(cid, CharacterView(character_id=cid))
            if event.event_id not in view.known_event_ids:
                view.known_event_ids.append(event.event_id)

    # 行动者对事件的解释形成信念；旁观者只是目击，不自动采纳该解释。
    belief = event.payload.get("belief")
    if belief and event.actor_id:
        view = next_views.setdefault(event.actor_id, CharacterView(character_id=event.actor_id))
        if belief not in view.beliefs:
            view.beliefs.append(belief)

    # 公开传播的情报被所有目击者获知（传闻、验货结果、秘密揭露）。
    public_belief = event.payload.get("public_belief")
    if public_belief:
        for cid in witnesses:
            view = next_views.setdefault(cid, CharacterView(character_id=cid))
            if public_belief not in view.beliefs:
                view.beliefs.append(public_belief)

    return next_views
