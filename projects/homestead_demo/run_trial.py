"""真实模型试跑：零 LLM 世界模拟 + 逐场 Writer/Critic 渲染（含受控随机油画特写）。

运行：
    uv run python projects/homestead_demo/run_trial.py
    uv run python projects/homestead_demo/run_trial.py --branch hoard --total-words 3500
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from engine.agents.models import build_model
from engine.config import settings
from engine.context import describe_event
from engine.ledger import EventLedger
from engine.render.pipeline import generate_chapter
from engine.schemas import Critique
from engine.story import run_story
from projects.homestead_demo.fixed_script import (
    fixed_script,
    hoard_script,
    scripted_decider,
)
from projects.homestead_demo.scenario import load_scenario

OUTPUT_ROOT = Path(__file__).resolve().parent.parent.parent / "output"


def _create_run_dir() -> tuple[str, Path]:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = stamp
    suffix = 1
    while (OUTPUT_ROOT / name).exists():
        name = f"{stamp}-{suffix}"
        suffix += 1
    run_dir = OUTPUT_ROOT / name
    run_dir.mkdir(parents=True)
    return name, run_dir


async def main() -> None:
    parser = argparse.ArgumentParser(description="落霞谷真实模型试跑")
    parser.add_argument("--branch", choices=["cooperation", "hoard"], default="cooperation")
    parser.add_argument("--total-words", type=int, default=3500)
    args = parser.parse_args()

    if not settings.has_model_credentials:
        raise SystemExit("未配置模型 API key（DEEPSEEK_API_KEY / NOVEL_API_KEY）")

    scenario = load_scenario()
    plugin = scenario.plugin
    script = fixed_script() if args.branch == "cooperation" else hoard_script()
    run_name, out_dir = _create_run_dir()
    run_id = f"homestead_{run_name}"
    print(f"[1/3] 零 LLM 世界模拟（{args.branch}，4 tick）…… run_id={run_id}", flush=True)

    with EventLedger(settings.db_path) as ledger:
        story = await run_story(
            scenario,
            chapters=1,
            ticks_per_chapter=4,
            ledger=ledger,
            run_id=run_id,
            decider=scripted_decider(script),
        )
        result = story.run
        print(f"      摘要：{plugin.run_summary(result)}", flush=True)

        print(f"[2/3] 真实模型逐场渲染（目标 {args.total_words} 字）……", flush=True)
        base_model = build_model(settings)
        critic_model = base_model.with_structured_output(
            Critique, method=settings.structured_output_mode
        )
        chapter = await generate_chapter(
            story,
            story.chapters[0],
            ledger=ledger,
            run_id=run_id,
            config=settings,
            writer_model=base_model,
            critic_model=critic_model,
            total_words=args.total_words,
        )

        sheet = story.chapters[0].beat_sheet
        scene_plan = [
            {
                "scene_no": scene.scene_no,
                "location": scene.location_name,
                "tick": scene.tick_start,
                "pacing": scene.pacing,
                "target_words": scene.target_words,
                "closeup_card": scene.closeup_card.id if scene.closeup_card else None,
                "source_event_ids": scene.source_event_ids,
                "locked_details": scene.locked_details,
            }
            for scene in (sheet.scenes if sheet is not None else [])
        ]
        details = [
            {"location_id": row["location_id"], "detail_text": row["detail_text"]}
            for row in ledger.scene_details(run_id)
        ]

        print(f"[3/3] 完成：《{chapter.title}》 正文 {len(chapter.text)} 字", flush=True)
        for scene in scene_plan:
            print(f"      场景 {scene['scene_no']} t={scene['tick']} {scene['pacing']} "
                  f"target={scene['target_words']} closeup={scene['closeup_card']}", flush=True)
        print(f"      账本固化细节：{details}", flush=True)
        if chapter.critique is not None:
            print(
                f"      评分 {chapter.critique.quality_score}；"
                f"事实问题 {chapter.critique.fact_violations}；"
                f"软警告 {chapter.critique.warnings}",
                flush=True,
            )

        events = [
            {
                "sequence_id": event.sequence_id,
                "world_time": event.world_time,
                "event_type": event.event_type,
                "description": describe_event(event, result.world, "", plugin),
            }
            for event in result.events
        ]
        (out_dir / "chapter.md").write_text(
            f"# {chapter.title}\n\n{chapter.text}\n", encoding="utf-8"
        )
        (out_dir / "run_meta.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "started_at": datetime.now().isoformat(timespec="seconds"),
                    "branch": args.branch,
                    "total_words_budget": args.total_words,
                    "model": settings.model_name,
                    "chapter_no": chapter.chapter_no,
                    "title": chapter.title,
                    "char_count": len(chapter.text),
                    "scene_plan": scene_plan,
                    "locked_details": details,
                    "critique": chapter.critique.model_dump() if chapter.critique else None,
                    "events": events,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"      产物：{out_dir}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
