"""零 LLM 试跑：fixed_script + story_graph（旱灾 storylet）→ 事件流 + 章节分镜摘要。

运行：
    uv run python projects/homestead_demo/demo.py
    uv run python projects/homestead_demo/demo.py hoard   # 看「独吞水源」分支
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from engine.context import describe_event
from engine.story import run_story
from projects.homestead_demo.fixed_script import (
    fixed_script,
    hoard_script,
    scripted_decider,
)
from projects.homestead_demo.scenario import load_scenario


async def run_demo(branch: str = "cooperation") -> None:
    scenario = load_scenario()
    plugin = scenario.plugin
    script = fixed_script() if branch == "cooperation" else hoard_script()
    story = await run_story(
        scenario,
        chapters=1,
        ticks_per_chapter=4,
        decider=scripted_decider(script),
        run_id=f"homestead_{branch}",
    )
    result = story.run
    print(f"=== 落霞谷开荒 · 零 LLM 试跑（分支：{branch}）===")
    print(f"摘要：{plugin.run_summary(result)}")
    print()
    print("--- 事件流 ---")
    for event in result.events:
        text = describe_event(event, result.world, "", plugin)
        print(f"[{event.sequence_id:02d}] t={event.world_time} {event.event_type:<16} {text}")
    print()
    print("--- 章节分镜 ---")
    for meta in story.chapters:
        sheet = meta.beat_sheet
        print(f"第 {meta.chapter_no} 章 · 相位 {meta.phase_id} · 目标：{meta.scene_goal}")
        if sheet is None:
            continue
        print(f"  资源：{sheet.storylets or '无待抽 storylet'}")
        for scene in sheet.scenes:
            names = "、".join(
                result.world.characters[cid].name for cid in scene.present_characters
            )
            print(
                f"  场景 {scene.scene_no}: {scene.location_name} t={scene.tick_start}"
                f" 在场[{names}] 事件{scene.source_event_ids}"
                + (f" 已固化细节{scene.locked_details}" if scene.locked_details else "")
            )


if __name__ == "__main__":
    asyncio.run(run_demo(sys.argv[1] if len(sys.argv) > 1 else "cooperation"))
