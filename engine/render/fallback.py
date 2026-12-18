"""事实安全兜底：当 Writer 多次仍违背账本时，只用已发生的事件成文。

这类章节可读性较弱，但绝不编造归属、交易、数额或知情状态。
"""

from __future__ import annotations

from engine.context import describe_event
from engine.plugin import StoryPlugin
from engine.schemas import NarrativeContext, WorldEvent
from engine.state import WorldState


def safe_chapter_text(
    context: NarrativeContext,
    events: list[WorldEvent],
    world: WorldState,
    plugin: StoryPlugin | None = None,
) -> str:
    by_tick: dict[int, list[WorldEvent]] = {}
    for event in events:
        by_tick.setdefault(event.world_time, []).append(event)

    lines = [f"第 {context.chapter_no} 章的场景目标：{context.scene_goal}。", ""]
    for tick in sorted(by_tick):
        lines.append(f"第 {tick} 刻：")
        for event in sorted(by_tick[tick], key=lambda e: e.sequence_id):
            description = describe_event(event, world, "", plugin=plugin)
            lines.append(f"{description}。")
        lines.append("")
    lines.append("以上皆是账本中已发生的事。")
    return "\n".join(lines)
