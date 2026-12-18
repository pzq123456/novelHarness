"""长文渲染流水线：戏剧大纲 → 确定性大纲硬校验 → 整章连贯渲染。

与旧版逐 tick 碎切 + CloseupCard 不同：

1. ``build_outline_skeleton`` 先按地点/POV 把一章事件聚合成若干条并发大场景（A/B/C 线）；
2. ``generate_outline`` 让模型补写约 400 字《本章戏剧大纲》（入场情绪 / 冲突转折 / 退场钩子）；
3. ``check_outline`` 在成本极低的大纲阶段做确定性硬校验（账本覆盖、秘密泄露、题材事实口径），
   不对就带反馈重写大纲，仍失败则退回确定性骨架；
4. ``write_longform`` 把通过校验的整章大纲 + 精简事实表一次性交给 Writer，连贯渲染 2500～4000 字；
   最后仍走确定性事实硬门与 Critic 审查，硬错误无法修复时用账本事实摘要兜底。
"""

from __future__ import annotations

import json
import re
from typing import Any

from engine.agents.models import build_model
from engine.config import Settings
from engine.config import settings as default_settings
from engine.context import describe_event
from engine.director import _apportion
from engine.events import INTERNAL_EVENT_TYPES
from engine.ledger import EventLedger
from engine.plugin import StoryPlugin
from engine.render.critic import check_deterministic_facts, review_scene
from engine.render.fallback import safe_chapter_text
from engine.render.selector import build_narrative_context, select_events
from engine.render.writer import _parse_scene_draft
from engine.rules import RuleBook
from engine.schemas import (
    Chapter,
    ChapterOutline,
    Critique,
    NarrativeContext,
    OutlineScene,
    SceneDraft,
    WorldEvent,
)
from engine.state import WorldState
from engine.story import ChapterMeta, StoryResult

DEFAULT_TOTAL_WORDS = 3000

ENVIRONMENT_RULE = (
    "环境描写铁律：禁止纯静态装饰性描写（如“金属舱壁冰冷反光”）；"
    "每一处环境细节都必须服务于危机、异常或人物抉择。"
)


def _secret_phrase(secret: str) -> str:
    if "私下相信：" in secret:
        return secret.split("私下相信：", 1)[-1]
    if "隐藏议程：" in secret:
        return secret.split("隐藏议程：", 1)[-1]
    return secret


def _chapter_events(events: list[WorldEvent]) -> list[WorldEvent]:
    return [event for event in events if event.event_type not in INTERNAL_EVENT_TYPES]


def build_outline_skeleton(
    context: NarrativeContext,
    events: list[WorldEvent],
    world: WorldState,
    *,
    total_words: int = DEFAULT_TOTAL_WORDS,
    max_scenes: int = 3,
    plugin: StoryPlugin | None = None,
) -> ChapterOutline:
    """零 LLM 的确定性场景骨架：按地点/POV 聚合整章事件，顺序跟随 locations 定义顺序。"""
    usable = _chapter_events(events)
    default_location = next(iter(world.locations), "")
    groups: dict[str, list[WorldEvent]] = {}
    for event in usable:
        location_id = event.location_id or default_location
        groups.setdefault(location_id, []).append(event)

    ordered_locations = [loc_id for loc_id in world.locations if loc_id in groups]
    ordered_locations += sorted(loc for loc in groups if loc not in world.locations)
    ordered_locations = ordered_locations[:max_scenes]
    if not ordered_locations:
        ordered_locations = [default_location]

    weights: list[float] = []
    for loc_id in ordered_locations:
        bucket = groups.get(loc_id) or []
        weights.append(float(max(1, sum(event.importance for event in bucket))))
    allocation = _apportion(total_words, weights, 500, 1800)

    scenes: list[OutlineScene] = []
    for index, loc_id in enumerate(ordered_locations, start=1):
        bucket = sorted(groups.get(loc_id) or [], key=lambda e: e.sequence_id)
        present = sorted(
            cid for cid, character in world.characters.items()
            if character.location_id == loc_id
        )
        # POV：在该地点行动次数最多的角色，其次按 id 稳定排序。
        counts: dict[str, int] = {}
        for event in bucket:
            if event.actor_id in world.characters:
                counts[event.actor_id] = counts.get(event.actor_id, 0) + 1
        if counts:
            pov = min(counts, key=lambda cid: (-counts[cid], cid))
        else:
            pov = present[0] if present else ""
        top = sorted(bucket, key=lambda e: (-e.importance, e.sequence_id))[:2]
        top = sorted(top, key=lambda e: e.sequence_id)
        beat_text = "；".join(
            describe_event(event, world, "", plugin) for event in top
        ) or context.scene_goal
        location = world.locations.get(loc_id)
        location_name = location.name if location is not None else loc_id
        scenes.append(
            OutlineScene(
                scene_no=index,
                location_id=loc_id,
                pov_character_id=pov,
                present_character_ids=present,
                purpose=f"{context.scene_goal}（{location_name}线）",
                entry_emotion="表面维持日常运转，细小异常已潜伏在流程里",
                conflict_turn=beat_text,
                exit_hook="危机尚未解决，留下必须回应的下一步压力",
                source_event_ids=[event.event_id for event in bucket],
                target_words=allocation[index - 1],
            )
        )

    return ChapterOutline(
        chapter_no=context.chapter_no,
        title="",
        synopsis=(
            f"本章围绕「{context.scene_goal}」展开，"
            f"以 {len(scenes)} 条并发地点视角推进。"
        ),
        scenes=scenes,
    )


def _render_events(
    events: list[WorldEvent], world: WorldState, plugin: StoryPlugin | None
) -> str:
    return "\n".join(
        f"- [{event.event_id}] [t={event.world_time}] "
        f"{describe_event(event, world, '', plugin)}"
        for event in sorted(events, key=lambda e: e.sequence_id)
    ) or "- 无"


def build_outline_prompt(
    context: NarrativeContext,
    skeleton: ChapterOutline,
    events: list[WorldEvent],
    world: WorldState,
    plugin: StoryPlugin | None,
    *,
    total_words: int = DEFAULT_TOTAL_WORDS,
) -> str:
    lines = [
        "# 任务：为本章写《本章戏剧大纲》（约 400 字）",
        f"章节：第 {context.chapter_no} 章",
        f"场景目标：{context.scene_goal}",
        "",
        "## 已发生的客观事件（不可改写、不可增删、不可改变归属与数值）",
        _render_events(events, world, plugin),
        "",
        "## 必须保持的事实",
        *(f"- {fact}" for fact in context.facts_to_preserve),
        "",
        "## 尚未公开的信息（大纲里不得直接写出这些原句）",
        *([f"- {secret}" for secret in context.secrets_to_hide] or ["- 无"]),
        "",
        "## 只读世界硬规则",
        *([f"- {rule}" for rule in context.world_rules] or ["- 无"]),
        "",
        "## 文风",
        context.style_guide or "（未指定）",
        ENVIRONMENT_RULE,
        "",
        "## 确定性场景骨架（必须保留）",
        skeleton.render_text(),
        "",
        "## 输出要求",
        "1. 只输出符合 ChapterOutline schema 的 JSON 对象，不要输出额外说明。",
        (
            "2. scenes 必须与骨架的场景数量、scene_no、location_id、pov_character_id、"
            "source_event_ids、target_words 完全一致；只填写或润色 title、synopsis 以及每场的 "
            "entry_emotion（入场情绪）、conflict_turn（冲突转折）、exit_hook（退场钩子）。"
        ),
        "3. synopsis 约 150 字；每场三个字段各 40～80 字；整体约 400 字。",
        "4. 大纲只能描写账本里已经发生的事实与合理氛围，不得编造新事件、新伤亡、新数值或提前剧透秘密。",
        f"5. 全章正文目标约 {total_words} 字，大纲要标明各场戏的篇幅侧重与衔接方式。",
        ENVIRONMENT_RULE,
    ]
    return "\n".join(lines)


def _coerce_outline(response: Any) -> ChapterOutline:
    if isinstance(response, ChapterOutline):
        return response
    if isinstance(response, dict):
        return ChapterOutline.model_validate(response)
    content = getattr(response, "content", response)
    if isinstance(content, list):
        content = "\n".join(
            block if isinstance(block, str) else str(block.get("text", block))
            for block in content
        )
    text = str(content).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        data = None
        for index, char in enumerate(text):
            if char != "{":
                continue
            try:
                candidate, _ = decoder.raw_decode(text[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict) and "scenes" in candidate:
                data = candidate
                break
        if data is None:
            raise ValueError("大纲输出不是合法 ChapterOutline JSON")
    return ChapterOutline.model_validate(data)


def _normalize_outline(raw: ChapterOutline, skeleton: ChapterOutline) -> ChapterOutline:
    """骨架结构由确定性代码锁定，模型只负责补写戏剧性字段。"""
    by_no = {scene.scene_no: scene for scene in raw.scenes}
    by_loc = {scene.location_id: scene for scene in raw.scenes}
    scenes: list[OutlineScene] = []
    for base in skeleton.scenes:
        model_scene = by_no.get(base.scene_no) or by_loc.get(base.location_id)
        update: dict[str, Any] = {}
        if model_scene is not None:
            for key in ("entry_emotion", "conflict_turn", "exit_hook"):
                value = getattr(model_scene, key)
                if value:
                    update[key] = value
        scenes.append(base.model_copy(update=update))
    return ChapterOutline(
        chapter_no=skeleton.chapter_no,
        title=raw.title or skeleton.title,
        synopsis=raw.synopsis or skeleton.synopsis,
        scenes=scenes,
    )


def check_outline(
    outline: ChapterOutline,
    context: NarrativeContext,
    world: WorldState,
    plugin: StoryPlugin | None,
    *,
    chapter_event_ids: set[str],
) -> tuple[list[str], list[str]]:
    """确定性大纲硬校验：在写入正文之前先拦住篡改事实、泄露秘密与无效场景。"""
    hard: list[str] = []
    soft: list[str] = []

    if not outline.scenes:
        hard.append("大纲没有任何场景")

    referenced: set[str] = set()
    for scene in outline.scenes:
        if scene.location_id not in world.locations:
            hard.append(f"大纲出现未知地点：{scene.location_id}")
        if scene.pov_character_id and scene.pov_character_id not in world.characters:
            hard.append(f"大纲 POV 角色不存在：{scene.pov_character_id}")
        for event_id in scene.source_event_ids:
            if event_id not in chapter_event_ids:
                hard.append(f"大纲引用了不属于本章的事件：{event_id}")
            referenced.add(event_id)

    missing = [eid for eid in context.required_events if eid not in referenced]
    if missing:
        hard.append(f"大纲漏掉了本章关键事件：{', '.join(missing)}")

    text = outline.render_text()
    for secret in context.secrets_to_hide:
        phrase = _secret_phrase(secret)
        if phrase and phrase in text:
            hard.append(f"大纲提前泄露了尚未公开的信息：{phrase}")

    if plugin is not None:
        plugin_hard, plugin_soft = plugin.critic_checks(text, context, world)
        hard.extend(plugin_hard)
        soft.extend(plugin_soft)
    return hard, soft


async def generate_outline(
    context: NarrativeContext,
    skeleton: ChapterOutline,
    events: list[WorldEvent],
    world: WorldState,
    *,
    outline_model: Any,
    plugin: StoryPlugin | None,
    max_attempts: int = 2,
    total_words: int = DEFAULT_TOTAL_WORDS,
) -> tuple[ChapterOutline, list[str]]:
    """生成并校验大纲；校验不通过时带反馈重试，仍失败则退回确定性骨架。"""
    feedback = ""
    last_violations: list[str] = []
    chapter_event_ids = {event.event_id for event in events}
    for _attempt in range(max_attempts):
        prompt = build_outline_prompt(
            context, skeleton, events, world, plugin, total_words=total_words
        )
        if feedback:
            prompt += (
                "\n\n## 上次大纲未通过确定性硬校验，必须据此修正：\n" + feedback
            )
        try:
            response = await outline_model.ainvoke(prompt)
            raw = _coerce_outline(response)
            outline = _normalize_outline(raw, skeleton)
        except Exception as exc:  # noqa: BLE001 - 模型故障退回确定性骨架
            last_violations = [f"大纲模型输出异常：{type(exc).__name__}: {exc}"]
            feedback = "；".join(last_violations)
            continue
        hard, soft = check_outline(
            outline, context, world, plugin, chapter_event_ids=chapter_event_ids
        )
        if not hard:
            return outline, [f"大纲软提醒：{item}" for item in soft]
        last_violations = hard + soft
        feedback = "；".join(hard)
    return skeleton, [f"大纲校验未通过，已退回确定性骨架：{item}" for item in last_violations]


def build_longform_writer_prompt(
    context: NarrativeContext,
    outline: ChapterOutline,
    events: list[WorldEvent],
    world: WorldState,
    plugin: StoryPlugin | None,
    *,
    target_words: int = DEFAULT_TOTAL_WORDS,
    feedback: str = "",
) -> str:
    lines = [
        f"# 写作任务：第 {context.chapter_no} 章（整章连贯渲染）",
        f"场景目标：{context.scene_goal}",
        f"世界时间：{context.world_time_start} — {context.world_time_end}",
        f"本章目标字数：约 {target_words} 字（允许 ±20% 浮动，写成完整连贯的一章，不是事件流水账）。",
        "",
        "## 已通过事实校验的《本章戏剧大纲》（必须遵循场景顺序、视角与转折）",
        outline.render_text(),
        "",
        "## 本章已发生的客观事件（不可改写、不可添加未列事件）",
        _render_events(events, world, plugin),
        "",
        "## 必须保持的事实（写错即为事实错误）",
        *([f"- {fact}" for fact in context.facts_to_preserve] or ["- 无"]),
        "",
        "## 尚未公开的信息（本章不得直接写出这些原句或以旁白提前揭晓）",
        *([f"- {secret}" for secret in context.secrets_to_hide] or ["- 无"]),
        "",
        "## 可出现的数值（百分比/数量/金额只能来自此清单）",
        "、".join(str(value) for value in context.allowed_amounts) or "无",
        "",
        "## 风格",
        context.style_guide or "（未指定）",
        ENVIRONMENT_RULE,
        "",
        "## 世界硬规则（只读）",
        *([f"- {rule}" for rule in context.world_rules] or ["- 本场景未激活额外规则"]),
        "",
        "## 硬性规则",
        "1. 只能补充动作、对话、环境、心理描写；不得改变事件结果、物品归属、资源数量、人物位置与知情状态。",
        "2. 多线并发场景之间用自然转场衔接，整章一气呵成；不要按 tick 机械分段或重复交代同一信息。",
        "3. 人物说话和行动必须符合各自已知信息与隐藏动机，不得让角色说出尚未公开的秘密。",
        "4. 环境细节必须服务于危机、异常或人物抉择，禁止纯静态装饰性描写。",
        "5. 不得编造账本中不存在的交易、伤亡、设备损坏、数值变化或新角色。",
        (
            "输出符合 SceneDraft 的 JSON："
            '{"title": "章节标题（不要带第X章前缀）", "text": "完整章节正文"}，不要输出额外说明。'
        ),
    ]
    if feedback:
        lines += ["", "## 上一稿的硬错误修正要求（必须逐条改写）", feedback]
    return "\n".join(lines)


async def write_longform(prompt: str, writer_model: Any) -> SceneDraft:
    response = await writer_model.ainvoke(prompt)
    return _parse_scene_draft(response)


async def generate_chapter_longform(
    story: StoryResult,
    meta: ChapterMeta,
    *,
    ledger: EventLedger | None = None,
    run_id: str = "story_001",
    config: Settings = default_settings,
    writer_model: Any = None,
    critic_model: Any = None,
    outline_model: Any = None,
    max_revisions: int = 2,
    rulebook: RuleBook | None = None,
    plugin: StoryPlugin | None = None,
    total_words: int = DEFAULT_TOTAL_WORDS,
) -> Chapter:
    """三段式长文流水线：大纲 → 确定性大纲硬校验 → 整章连贯渲染。"""
    base_model = None

    def get_base_model():
        nonlocal base_model
        if base_model is None:
            base_model = build_model(config)
        return base_model

    writer = writer_model if writer_model is not None else get_base_model()
    critic = (
        critic_model
        if critic_model is not None
        else get_base_model().with_structured_output(
            Critique, method=config.structured_output_mode
        )
    )
    outline_llm = (
        outline_model
        if outline_model is not None
        else get_base_model().with_structured_output(
            ChapterOutline, method=config.structured_output_mode
        )
    )

    events = [
        event for event in story.run.events if event.event_id in set(meta.event_ids)
    ]
    world: WorldState | None = None
    views: dict | None = None
    if ledger is not None:
        world = ledger.load_snapshot(run_id, meta.tick_end)
        views = ledger.load_view_snapshots(run_id, meta.tick_end)
    world = world or story.run.world
    views = views or story.run.views

    tags = list(getattr(story.run, "scenario_tags", []) or [])
    plugin = plugin if plugin is not None else story.run.plugin
    rules = rulebook or plugin.rulebook
    world_rules = rules.render_for_tags(tags)

    selected = select_events(events, meta.tick_start, meta.tick_end, limit=32)
    context = build_narrative_context(
        events,
        world,
        views,
        chapter_no=meta.chapter_no,
        tick_start=meta.tick_start,
        tick_end=meta.tick_end,
        scene_goal=meta.scene_goal,
        selected_events=selected,
        all_events=story.run.events,
        world_rules=world_rules,
        plugin=plugin,
    )

    skeleton = build_outline_skeleton(
        context, events, world, total_words=total_words, plugin=plugin
    )
    outline, outline_notes = await generate_outline(
        context,
        skeleton,
        events,
        world,
        outline_model=outline_llm,
        plugin=plugin,
        total_words=total_words,
    )

    draft: SceneDraft | None = None
    hard: list[str] = []
    feedback = ""
    for _attempt in range(max_revisions + 1):
        prompt = build_longform_writer_prompt(
            context,
            outline,
            events,
            world,
            plugin,
            target_words=total_words,
            feedback=feedback,
        )
        try:
            draft = await write_longform(prompt, writer)
        except Exception as exc:  # noqa: BLE001 - Writer 失败由硬门兜底
            draft = None
            hard = [f"Writer 输出解析失败：{type(exc).__name__}: {exc}"]
            feedback = "；".join(hard)
            continue
        hard, _soft = check_deterministic_facts(draft.text, context, world, plugin)
        if not hard:
            break
        allowed = sorted(context.allowed_amounts)
        feedback = (
            "必须整句删除并重写以下事实错误："
            + "；".join(hard)
            + f"\n允许出现的数值仅限 {allowed}；任何其它数字（含中文数字）都必须删掉。"
            + "\n只重写整章正文，不要解释。"
        )

    if draft is None or hard:
        fallback_title = (draft.title if draft is not None else "") or outline.title
        draft = SceneDraft(
            title=fallback_title or f"第{meta.chapter_no}章 记事",
            text=safe_chapter_text(
                context, selected or events, world, plugin=plugin
            ),
        )

    critique = await review_scene(
        context,
        draft,
        world,
        model=critic,
        config=config,
        plugin=plugin,
    )
    for note in outline_notes:
        if note not in critique.warnings:
            critique.warnings.append(note)

    title = re.sub(r"^第\s*\d+\s*章\s*", "", (draft.title or outline.title or "")).strip()
    title = title or f"第{meta.chapter_no}章"
    text = draft.text.strip()
    chapter = Chapter(
        chapter_no=meta.chapter_no,
        title=title,
        tick_start=meta.tick_start,
        tick_end=meta.tick_end,
        event_ids=[event.event_id for event in selected],
        scene_goal=meta.scene_goal,
        draft_text=text,
        text=text,
        critique=critique,
        outline=outline,
    )
    if ledger is not None:
        ledger.save_scene(run_id, chapter, context)
    return chapter
