"""端到端试跑：世界初始化 → Director → 角色决策 → Writer/Critic → 五章小说与报告。

运行：uv run python scripts/generate_book.py
"""

from __future__ import annotations

import asyncio
import itertools
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.models import build_model
from app.config import settings
from domain.schemas import Critique, SceneDraft
from narrative.pipeline import generate_chapter
from scenarios.qingyun_market.scenario import load_scenario
from simulation.story import run_story
from world.ledger import EventLedger
from world.reducer import replay_events

RUN_ID = "book_001"
CHAPTERS = 5
TICKS_PER_CHAPTER = 3
OUTPUT = Path(__file__).resolve().parent.parent / "output"


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def _simulation_report(story, chapters, ledger) -> str:
    lines = ["# 模拟报告 · 青云坊市（拍卖之后）", ""]
    traces = ledger.load_decision_traces(RUN_ID)
    events = story.run.events
    for chapter, meta in zip(chapters, story.chapters):
        lines += [
            f"## 第 {chapter.chapter_no} 章 · {chapter.title}",
            "",
            f"- Tick：{meta.tick_start} — {meta.tick_end}",
            f"- 场景目标：{_md_escape(meta.scene_goal)}",
            f"- 事件数：{len(meta.event_ids)}",
            "",
            "### Director 决策",
            "",
            "| Tick | 激活角色 | 张力 | 剧情机会 | 理由 |",
            "| --- | --- | --- | --- | --- |",
        ]
        for direction in meta.directions:
            lines.append(
                f"| {direction.tick} | {', '.join(direction.actor_ids)} | "
                f"{', '.join(t.description for t in direction.tensions) or '无'} | "
                f"{direction.plot_seed or '无'} | {_md_escape(direction.reason)} |"
            )
        lines += ["", "### 客观事件", "", "| seq | time | type | actor | payload |", "| --- | --- | --- | --- | --- |"]
        for event in events:
            if event.event_id not in meta.event_ids:
                continue
            payload = {k: v for k, v in event.payload.items() if k not in ("proposal_id", "errors")}
            lines.append(
                f"| {event.sequence_id} | {event.world_time} | {event.event_type} | "
                f"{event.actor_id or '-'} | {_md_escape(str(payload))[:90]} |"
            )
        lines += ["", "### 角色决策与校验", "", "| Tick | 角色 | 意图 | 校验 | 拒绝原因 |", "| --- | --- | --- | --- | --- |"]
        for trace in traces:
            if not (meta.tick_start <= trace.tick <= meta.tick_end):
                continue
            proposal = trace.proposal
            intent = f"{proposal.action_type} / {proposal.target_id or '-'}" + (
                f" / {proposal.amount}" if proposal.amount is not None else ""
            )
            lines.append(
                f"| {trace.tick} | {trace.character_id} | {intent} | "
                f"{trace.validation_result} | {_md_escape(trace.rejection_reason or '-')} |"
            )
        lines.append("")
    return "\n".join(lines)


def _continuity_report(story, chapters, ledger) -> str:
    scenario_world = load_scenario().world
    events = story.run.events
    stored = ledger.events(RUN_ID)
    snapshot = ledger.load_snapshot(RUN_ID, TICKS_PER_CHAPTER * CHAPTERS - 1)
    replay_ok = (
        snapshot is not None
        and replay_events(scenario_world, stored).model_dump_json() == snapshot.model_dump_json()
    )

    lines = [
        "# 连续性报告",
        "",
        "## 自动检查",
        "",
        f"- 账本事件数：{len(events)}（SQLite 读回 {len(stored)}）",
        f"- sequence_id 单调且唯一：{all(a.sequence_id < b.sequence_id for a, b in itertools.pairwise(events))}",
        f"- 事件可按账本完整重放并与末章快照一致：{replay_ok}",
        f"- 决策留痕数：{len(ledger.load_decision_traces(RUN_ID))}",
        "",
        "## 每章世界状态（Tick 结束时）",
        "",
        "| 章 | 筑基丹归属 | 筑基丹状态 | 林渊灵石 | 李天明灵石 | 苏月灵石 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for meta in story.chapters:
        world = ledger.load_snapshot(RUN_ID, meta.tick_end)
        if world is None:
            continue
        pill = world.items["foundation_pill"]
        stones = [
            world.characters[cid].spirit_stones
            for cid in ("lin_yuan", "li_tianming", "su_yue")
        ]
        lines.append(
            f"| {meta.chapter_no} | {pill.owner_id} | {pill.status} | "
            f"{stones[0]} | {stones[1]} | {stones[2]} |"
        )

    lines += [
        "",
        "## 秘密公开时间线",
        "",
    ]
    for event in events:
        public = event.payload.get("public_belief")
        if not public:
            continue
        chapter = next(
            (m.chapter_no for m in story.chapters if event.event_id in m.event_ids), 0
        )
        lines.append(f"- 第 {chapter} 章 · {event.event_type}：{event.payload.get('text') or public}")
    return "\n".join(lines)


def _narrative_review(chapters) -> str:
    lines = ["# 叙事审查报告", ""]
    for chapter in chapters:
        critique = chapter.critique or Critique()
        revised = "是" if chapter.draft_text != chapter.text else "否"
        lines += [
            f"## 第 {chapter.chapter_no} 章 · {chapter.title}",
            "",
            f"- 质量评分：{critique.quality_score}/10（重写：{revised}）",
            f"- 人物一致性：{critique.character_consistency or '未评价'}",
            f"- 结尾钩子：{critique.hook_comment or '未评价'}",
            f"- 事实问题：{'; '.join(critique.fact_violations) or '无'}",
            f"- 连续性问题：{'; '.join(critique.continuity_issues) or '无'}",
            f"- 修改意见：{critique.feedback or '无'}",
            "",
        ]
    return "\n".join(lines)


def _retrospective(story, chapters) -> str:
    traces = story.run.traces
    rejected = [t for t in traces if t.validation_result == "rejected"]
    failures = [e for e in story.run.events if e.event_type == "ModelCallFailed"]
    revisions = sum(1 for c in chapters if c.draft_text != c.text)
    violations = sum(len(c.critique.fact_violations) for c in chapters if c.critique)
    return "\n".join([
        "# 第一轮试跑复盘",
        "",
        "## 自动统计",
        "",
        f"- 章节数：{len(chapters)}；Tick 数：{len(story.run.ticks)}",
        f"- 角色决策：{len(traces)}；非法行动：{len(rejected)}；模型失败：{len(failures)}",
        f"- 章节重写：{revisions}；审查发现的事实问题：{violations}",
        "",
        "## 观察维度（人工填写）",
        "",
        "| 维度 | 观察结论 |",
        "| --- | --- |",
        "| 人物差异 | 待填写 |",
        "| 因果关系 | 待填写 |",
        "| 信息差 | 待填写 |",
        "| 戏剧张力 | 待填写 |",
        "| 章节结构 | 待填写 |",
        "| 连续性 | 待填写 |",
        "| 可读性 | 待填写 |",
        "",
        "## 问题归属",
        "",
        "- 世界模拟层：待填写",
        "- 角色决策层：待填写",
        "- 叙事生成层：待填写",
        "",
    ])


async def main() -> None:
    if not settings.has_model_credentials:
        raise SystemExit("未配置模型 API key")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    scenario = load_scenario()
    base_model = build_model(settings)

    with EventLedger(settings.db_path) as ledger:
        print("1/3 模拟五章世界事件……")
        story = await run_story(
            scenario,
            chapters=CHAPTERS,
            ticks_per_chapter=TICKS_PER_CHAPTER,
            ledger=ledger,
            run_id=RUN_ID,
            config=settings,
        )
        print(f"    事件 {len(story.run.events)}，决策留痕 {len(story.run.traces)}")

        print("2/3 生成并审查章节……")
        writer = base_model.with_structured_output(
            SceneDraft, method=settings.structured_output_mode
        )
        critic = base_model.with_structured_output(
            Critique, method=settings.structured_output_mode
        )
        chapters = []
        for meta in story.chapters:
            chapter = await generate_chapter(
                story,
                meta,
                ledger=ledger,
                run_id=RUN_ID,
                config=settings,
                writer_model=writer,
                critic_model=critic,
            )
            chapters.append(chapter)
            print(
                f"    第 {chapter.chapter_no} 章《{chapter.title}》 "
                f"{len(chapter.text)} 字，评分 {chapter.critique.quality_score if chapter.critique else '?'}，"
                f"事实问题 {len(chapter.critique.fact_violations) if chapter.critique else '?'}"
            )

        print("3/3 写出报告……")
        for chapter in chapters:
            _write(
                OUTPUT / f"chapter_{chapter.chapter_no:03d}.md",
                f"# 第 {chapter.chapter_no} 章 {chapter.title}\n\n{chapter.text}\n",
            )
        _write(OUTPUT / "simulation_report.md", _simulation_report(story, chapters, ledger))
        _write(OUTPUT / "continuity_report.md", _continuity_report(story, chapters, ledger))
        _write(OUTPUT / "narrative_review.md", _narrative_review(chapters))
        _write(OUTPUT / "retrospective.md", _retrospective(story, chapters))
    print(f"完成：{OUTPUT}")


if __name__ == "__main__":
    asyncio.run(main())
