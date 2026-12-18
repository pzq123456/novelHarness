"""Director：零 LLM 的冲突检测、相位推进与章节分镜（Beat Sheet）。

职责：

* ``detect_tensions`` —— 通用张力（秘密共处 / 利益冲突 / 关系变化）+ 题材张力（插件钩子）。
* ``direct`` —— 选择本 Tick 激活的角色、场景目标与剧情种子；
  有 ``StoryletEngine`` 时由 Quest DAG 决定相位目标与可抽的 Storylet 卡。
* ``build_beat_sheet`` —— 把一章事件按 (时刻, 地点) 切成场景节拍，
  并把账本里已固化的地点陈设（``locked_details``）注入每个场景，供后续 Writer 遵守。
"""

from __future__ import annotations

import random

from engine.plugin import StoryPlugin
from engine.schemas import (
    ChapterBeatSheet,
    CloseupCard,
    Direction,
    PacingMode,
    SceneBeat,
    Tension,
    WorldEvent,
)
from engine.state import WorldState
from engine.storylet import StoryContext, StoryletEngine

_DEFAULT_SCENE_GOAL = "局势继续推进"


def _event_ids(events: list[WorldEvent]) -> list[str]:
    return [event.event_id for event in events]


def detect_tensions(
    world: WorldState,
    views: dict,
    events: list[WorldEvent],
    *,
    lookback: int = 10,
    plugin: StoryPlugin | None = None,
) -> list[Tension]:
    """四类可判定的冲突机会：同物争夺、秘密共处、利益冲突、关系变化。

    第一类"同物争夺"依赖题材的物品状态与事件名，交给插件；
    其余三类是所有题材共通的通用张力。
    """
    tensions: list[Tension] = []
    recent = events[-lookback:]
    recent_ids = _event_ids(recent)

    # 1. 同一标的被多人争夺（题材语义）
    if plugin is not None:
        tensions.extend(plugin.tensions(world, views, events))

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
    plugin: StoryPlugin | None = None,
    storylet_engine: StoryletEngine | None = None,
) -> Direction:
    """选择本 Tick 激活的角色、场景目标与剧情种子。"""
    tensions = detect_tensions(world, views, events, plugin=plugin)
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
    # 并发暗线调度：在贡献度排序基础上强制覆盖尽量多的不同地点，
    # 避免所有激活角色挤在同一地点"大眼瞪小眼"；同地点再按贡献度补齐。
    actor_ids: list[str] = []
    seen_locations: set[str] = set()
    for cid in ranked:
        if len(actor_ids) >= max_actors:
            break
        location_id = world.characters[cid].location_id
        if location_id not in seen_locations:
            actor_ids.append(cid)
            seen_locations.add(location_id)
    for cid in ranked:
        if len(actor_ids) >= max_actors:
            break
        if cid not in actor_ids:
            actor_ids.append(cid)

    plot_seed: str | None = None
    goal = ""
    if storylet_engine is not None:
        ctx = StoryContext(
            world=world,
            views=views,
            events=events,
            chapter_no=chapter_no,
            tick=tick,
        )
        storylet_engine.advance(ctx)
        goal = storylet_engine.current.goal
        card = storylet_engine.peek(ctx)
        if card is not None and card.event:
            plot_seed = card.id
    elif plugin is not None:
        goal = plugin.scene_goal(chapter_no, tensions)

    goal = goal or _DEFAULT_SCENE_GOAL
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


# ---------------------------------------------------------------------------
# 章节分镜（Beat Sheet）：零 LLM
# ---------------------------------------------------------------------------


def collect_locked_details(ledger, run_id: str) -> dict[str, list[str]]:
    """从账本 scene_details 表读出某个 run 的已固化地点陈设。"""
    if ledger is None or not run_id:
        return {}
    details: dict[str, list[str]] = {}
    for row in ledger.scene_details(run_id):
        details.setdefault(row["location_id"], []).append(row["detail_text"])
    return details


def _main_location(world: WorldState) -> str:
    if not world.locations:
        return ""
    counts: dict[str, int] = {loc_id: 0 for loc_id in world.locations}
    for character in world.characters.values():
        if character.location_id in counts:
            counts[character.location_id] += 1
    return max(counts, key=lambda loc_id: (counts[loc_id], loc_id))


def _open_threads(
    world: WorldState, views: dict, events: list[WorldEvent], tick_end: int
) -> list[str]:
    """截至本章末仍未公开的私下信念。"""
    public: set[str] = set()
    for event in events:
        if event.world_time > tick_end:
            continue
        for key in ("public_belief", "text", "verdict"):
            value = event.payload.get(key)
            if isinstance(value, str):
                public.add(value)
    threads: list[str] = []
    for cid in sorted(views):
        view = views[cid]
        character = world.characters.get(cid)
        name = character.name if character is not None else cid
        for belief in view.beliefs:
            if belief not in public:
                threads.append(f"{name} 私下相信：{belief}")
    return threads


def build_beat_sheet(
    world: WorldState,
    views: dict,
    events: list[WorldEvent],
    *,
    chapter_no: int,
    tick_start: int,
    tick_end: int,
    goal: str,
    phase_id: str = "",
    locked_details: dict[str, list[str]] | None = None,
    plugin: StoryPlugin | None = None,
    storylet_engine: StoryletEngine | None = None,
    max_scenes: int = 4,
) -> ChapterBeatSheet:
    """把一章事件按 (时刻, 地点) 切成场景节拍（零 LLM，确定可复现）。"""
    locked = {loc: list(items) for loc, items in (locked_details or {}).items()}
    events_by_id = {event.event_id: event for event in events}
    tensions = detect_tensions(world, views, events, plugin=plugin)
    top_tension = tensions[0].description if tensions else ""

    in_range = [e for e in events if tick_start <= e.world_time <= tick_end]
    buckets: dict[tuple[int, str], list[WorldEvent]] = {}
    for event in in_range:
        location_id = event.location_id or _main_location(world)
        buckets.setdefault((event.world_time, location_id), []).append(event)

    ordered = sorted(buckets.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    if len(ordered) > max_scenes:
        def importance(item):
            (tick, loc), bucket = item
            return (-sum(e.importance for e in bucket), tick, loc)

        ordered = sorted(sorted(ordered, key=importance)[:max_scenes], key=lambda kv: (kv[0][0], kv[0][1]))

    scenes: list[SceneBeat] = []
    for scene_no, ((tick, location_id), bucket) in enumerate(ordered, start=1):
        location = world.locations.get(location_id)
        present: set[str] = {
            cid for cid, character in world.characters.items()
            if character.location_id == location_id
        }
        for event in bucket:
            for cid in (event.actor_id, event.target_id, *event.observers):
                if cid in world.characters:
                    present.add(cid)
        beat = SceneBeat(
            scene_no=scene_no,
            location_id=location_id,
            location_name=location.name if location is not None else location_id,
            tick_start=tick,
            tick_end=tick,
            present_characters=sorted(present),
            goal=goal,
            tension=top_tension,
            source_event_ids=[
                e.event_id for e in sorted(bucket, key=lambda e: e.sequence_id)
            ],
            locked_details=list(locked.get(location_id, [])),
        )
        beat.pacing = _infer_pacing(beat, events_by_id)
        scenes.append(beat)

    if not scenes:
        location_id = _main_location(world)
        location = world.locations.get(location_id)
        beat = SceneBeat(
            scene_no=1,
            location_id=location_id,
            location_name=location.name if location is not None else location_id,
            tick_start=tick_start,
            tick_end=tick_end,
            present_characters=sorted(
                cid for cid, character in world.characters.items()
                if character.location_id == location_id
            ),
            goal=goal,
            tension=top_tension,
            source_event_ids=[],
            locked_details=list(locked.get(location_id, [])),
        )
        beat.pacing = _infer_pacing(beat, events_by_id)
        scenes.append(beat)

    storylet_ids: list[str] = []
    if storylet_engine is not None:
        ctx = StoryContext(
            world=world,
            views=views,
            events=events,
            chapter_no=chapter_no,
            tick=tick_end,
        )
        storylet_ids = [card.id for card in storylet_engine.available_storylets(ctx)]

    chapter_locked = {
        scene.location_id: list(scene.locked_details)
        for scene in scenes
        if scene.locked_details
    }
    return ChapterBeatSheet(
        chapter_no=chapter_no,
        phase_id=phase_id,
        goal=goal,
        scenes=scenes,
        locked_details=chapter_locked,
        open_threads=_open_threads(world, views, events, tick_end),
        storylets=storylet_ids,
    )


# ---------------------------------------------------------------------------
# 篇幅预算 + 受控随机特写挂载（纯程序、固定 seed 确定可复现）
# ---------------------------------------------------------------------------

_PACING_WEIGHTS: dict[str, float] = {
    "montage": 0.4,
    "standard": 1.0,
    "slow_burn": 1.8,
    "closeup": 1.0,
}
_MIN_SCENE_WORDS = 200
_MAX_SCENE_WORDS = 1400


def _infer_pacing(beat: SceneBeat, events_by_id: dict[str, WorldEvent]) -> PacingMode:
    """按本场事件最高重要度推导节奏：>=7 慢描，<=3 蒙太奇，其余常规。"""
    importances = [
        events_by_id[eid].importance
        for eid in beat.source_event_ids
        if eid in events_by_id
    ]
    if not importances:
        return "montage"
    max_import = max(importances)
    if max_import >= 7:
        return "slow_burn"
    if max_import <= 3:
        return "montage"
    return "standard"


def _mid_words(card: CloseupCard) -> int:
    return max(1, (card.min_words + card.max_words) // 2)


def _apportion(total: int, weights: list[float], lo: int, hi: int) -> list[int]:
    """按权重把总字数切成整数份额，并保证在上下界内尽量贴近总量。"""
    count = len(weights)
    if count == 0:
        return []
    total = max(lo * count, min(hi * count, total))
    weight_sum = sum(weights) or 1.0
    raw = [total * weight / weight_sum for weight in weights]
    alloc = [min(hi, max(lo, round(value))) for value in raw]
    attempts = 0
    while sum(alloc) != total and attempts < max(1000, total * (count + 2)):
        attempts += 1
        diff = total - sum(alloc)
        if diff > 0:
            candidates = [i for i in range(count) if alloc[i] < hi]
            if not candidates:
                break
            idx = max(candidates, key=lambda i: (weights[i], -(alloc[i] - raw[i])))
            alloc[idx] += 1
        else:
            candidates = [i for i in range(count) if alloc[i] > lo]
            if not candidates:
                break
            idx = max(candidates, key=lambda i: (alloc[i] - raw[i], weights[i]))
            alloc[idx] -= 1
    return alloc


def allocate_word_budget(
    beat_sheet: ChapterBeatSheet,
    *,
    total_words: int = 3500,
    seed: int = 0,
    closeup_cards: list[CloseupCard] | None = None,
    probability: float = 0.8,
) -> ChapterBeatSheet:
    """给分镜分配字数预算，并按固定 seed 决定是否/在哪挂载一张 closeup 卡。

    100% 确定性：同一个 ``(seed, chapter_no)`` 得到完全一致的预算与特写挂载。
    """
    rng = random.Random(f"{seed}:{beat_sheet.chapter_no}")
    for scene in beat_sheet.scenes:
        scene.closeup_card = None

    reserved = 0
    pool = list(closeup_cards or [])
    if pool and beat_sheet.scenes and rng.random() < probability:
        # 优先避开 slow_burn（高危结算/高潮场），不冲淡核心节奏。
        safe_scenes = [s for s in beat_sheet.scenes if s.pacing != "slow_burn"]
        candidates = safe_scenes or list(beat_sheet.scenes)
        target = rng.choice(candidates)
        card = rng.choice(pool)
        target.closeup_card = card
        reserved = _mid_words(card)

    if not beat_sheet.scenes:
        return beat_sheet

    remaining = max(total_words - reserved, 0)
    weights = [_PACING_WEIGHTS.get(scene.pacing, 1.0) for scene in beat_sheet.scenes]
    allocation = _apportion(remaining, weights, _MIN_SCENE_WORDS, _MAX_SCENE_WORDS)
    for scene, words in zip(beat_sheet.scenes, allocation):
        scene.target_words = words
    if reserved:
        for scene in beat_sheet.scenes:
            if scene.closeup_card is not None:
                scene.target_words += reserved
                break
    return beat_sheet
