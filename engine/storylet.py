"""零 LLM 的 Quest DAG + Storylet 卡池。

设计要点：

* **Quest DAG**：`StoryGraph` 由若干 `QuestNode` 组成，节点用 `chapter_no` 对齐章节，
  `next` 声明允许的推进边，`requires` 声明前置节点，`advance_when` 声明进入条件。
* **相位推进只走前驱的 `next` 边**：`StoryletEngine.advance()` 只在当前节点的
  `next` 里找后继，并且校验 `requires` 与 `advance_when`；绝不"扫描全图、谁的条件
  满足就跳到谁"（那会跳过前驱、打乱章节顺序，是旧实现的 bug）。
* **Storylet 卡池**：每个相位挂若干卡牌，卡牌用声明式 `when` 条件筛选；
  抽卡选择由 `(seed, 相位, 章节)` 决定，完全确定、可重放，不依赖调用顺序。
* **卡牌事件模板**：`event` 字段描述"抽到这张牌时落账什么客观事件"，
  可用 `$focus_item` / `$focus_location` 引用图的焦点对象，从而把题材文案留在
  项目包的 YAML 里，引擎只做通用求值。
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from engine.events import make_event
from engine.state import WorldState


class StoryContext:
    """条件求值与抽卡所需的只读世界快照。"""

    __slots__ = ("chapter_no", "events", "tick", "views", "world")

    def __init__(
        self,
        *,
        world: WorldState,
        views: dict,
        events: list,
        chapter_no: int,
        tick: int,
    ) -> None:
        self.world = world
        self.views = views
        self.events = events
        self.chapter_no = chapter_no
        self.tick = tick

    @property
    def event_types(self) -> set[str]:
        return {event.event_type for event in self.events}


class StoryletCard(BaseModel):
    id: str
    goal: str = ""
    weight: int = 1
    when: dict[str, Any] = Field(default_factory=dict)
    # {"type": ..., "importance": .., "actor_id": .., "payload": {..}}；None 表示纯目标牌。
    event: dict[str, Any] | None = None
    tags: list[str] = Field(default_factory=list)


class QuestNode(BaseModel):
    id: str
    chapter_no: int
    title: str = ""
    goal: str = ""
    requires: list[str] = Field(default_factory=list)
    next: list[str] = Field(default_factory=list)
    # 进入本节点的条件；空 dict 表示"前一节点完成后即可进入"。
    advance_when: dict[str, Any] = Field(default_factory=dict)
    storylets: list[str] = Field(default_factory=list)


class StoryGraph(BaseModel):
    id: str
    start: str
    focus_item_id: str | None = None
    nodes: list[QuestNode] = Field(default_factory=list)
    storylets: list[StoryletCard] = Field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> StoryGraph:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        graph = cls.model_validate(raw)
        graph.validate_graph()
        return graph

    # --- 查询 ---

    def node(self, node_id: str) -> QuestNode:
        for node in self.nodes:
            if node.id == node_id:
                return node
        raise KeyError(f"未知相位: {node_id}")

    def has_node(self, node_id: str) -> bool:
        return any(node.id == node_id for node in self.nodes)

    def card(self, card_id: str) -> StoryletCard:
        for card in self.storylets:
            if card.id == card_id:
                return card
        raise KeyError(f"未知 storylet: {card_id}")

    def node_for_chapter(self, chapter_no: int) -> QuestNode | None:
        for node in self.nodes:
            if node.chapter_no == chapter_no:
                return node
        return None

    # --- 校验 ---

    def validate_graph(self) -> None:
        if not self.has_node(self.start):
            raise ValueError(f"起点相位不存在: {self.start}")
        ids = [node.id for node in self.nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("相位 id 重复")
        card_ids = [card.id for card in self.storylets]
        if len(card_ids) != len(set(card_ids)):
            raise ValueError("storylet id 重复")
        for node in self.nodes:
            for uid in [*node.requires, *node.next, *node.storylets]:
                if uid in ids:
                    continue
                if uid in card_ids:
                    continue
                raise ValueError(f"节点 {node.id} 引用了不存在的 id: {uid}")
        self.topological_order()

    def topological_order(self) -> list[str]:
        """按 next（前向边）与 requires（前置边）做拓扑排序；存在环则抛错。"""
        successors: dict[str, set[str]] = {node.id: set(node.next) for node in self.nodes}
        for node in self.nodes:
            for required in node.requires:
                successors[required].add(node.id)

        order: list[str] = []
        visited: dict[str, int] = {}

        def visit(node_id: str) -> None:
            state = visited.get(node_id, 0)
            if state == 1:
                raise ValueError(f"职责图存在环: {node_id}")
            if state == 2:
                return
            visited[node_id] = 1
            for successor in sorted(successors[node_id]):
                visit(successor)
            visited[node_id] = 2
            order.append(node_id)

        for node in self.nodes:
            visit(node.id)
        return list(reversed(order))


def evaluate_condition(condition: dict[str, Any] | None, ctx: StoryContext) -> bool:
    """声明式条件求值：只支持少量通用谓词，遇到未知键直接报错。"""
    if not condition:
        return True
    for key, expected in condition.items():
        if key == "event_types_all":
            if not set(expected) <= ctx.event_types:
                return False
        elif key == "event_types_any":
            if not set(expected) & ctx.event_types:
                return False
        elif key == "item_status":
            for item_id, status in expected.items():
                item = ctx.world.items.get(item_id)
                if item is None or item.status != status:
                    return False
        elif key == "min_chapter":
            if ctx.chapter_no < int(expected):
                return False
        elif key == "max_chapter":
            if ctx.chapter_no > int(expected):
                return False
        elif key == "min_tick":
            if ctx.tick < int(expected):
                return False
        else:
            raise ValueError(f"未知的条件键: {key}")
    return True


def _resolve(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        return variables.get(value, value)
    if isinstance(value, list):
        return [_resolve(item, variables) for item in value]
    if isinstance(value, dict):
        return {key: _resolve(item, variables) for key, item in value.items()}
    return value


class StoryletEngine:
    """确定性的 Quest DAG 推进器 + Storylet 抽卡器（零 LLM）。"""

    def __init__(self, graph: StoryGraph, *, seed: int = 0) -> None:
        self.graph = graph
        graph.validate_graph()
        self.seed = seed
        self.current_id = graph.start
        self.completed: list[str] = []
        self.used_storylets: list[str] = []

    # --- 状态 ---

    @property
    def current(self) -> QuestNode:
        return self.graph.node(self.current_id)

    def peek(self, ctx: StoryContext) -> StoryletCard | None:
        """当前相位下可抽的卡（不消费）。"""
        return self._pick(ctx)

    def draw(self, ctx: StoryContext) -> StoryletCard | None:
        """抽一张卡并标记已消费；没有可用卡时返回 None。"""
        card = self._pick(ctx)
        if card is not None:
            self.used_storylets.append(card.id)
        return card

    def available_storylets(self, ctx: StoryContext) -> list[StoryletCard]:
        node = self.current
        cards = []
        for card_id in node.storylets:
            card = self.graph.card(card_id)
            if card.id in self.used_storylets:
                continue
            if evaluate_condition(card.when, ctx):
                cards.append(card)
        return sorted(cards, key=lambda card: card.id)

    def _pick(self, ctx: StoryContext) -> StoryletCard | None:
        cards = self.available_storylets(ctx)
        if not cards:
            return None
        total = sum(max(1, card.weight) for card in cards)
        rng = random.Random(f"{self.seed}:{self.current_id}:{ctx.chapter_no}")
        roll = rng.randrange(total)
        for card in cards:
            roll -= max(1, card.weight)
            if roll < 0:
                return card
        return cards[-1]

    # --- Quest DAG 推进 ---

    def advance(self, ctx: StoryContext) -> str:
        """推进相位：只沿当前节点的 next 边前进，且校验前置与进入条件。

        与旧实现的关键区别：不会"扫描全图、谁的条件满足就跳到谁"。
        每次只走一条合法后继边；可连续推进（章节跨度 > 1 时），但每条边都要过条件。
        """
        for _ in range(len(self.graph.nodes)):
            node = self.current
            if node.chapter_no >= ctx.chapter_no:
                break
            moved = False
            for next_id in node.next:
                nxt = self.graph.node(next_id)
                if nxt.chapter_no > ctx.chapter_no:
                    continue
                completed = set(self.completed) | {node.id}
                if not set(nxt.requires) <= completed:
                    continue
                if not evaluate_condition(nxt.advance_when, ctx):
                    continue
                self._complete(node.id)
                self.current_id = next_id
                moved = True
                break
            if not moved:
                break
        return self.current_id

    def _complete(self, node_id: str) -> None:
        if node_id not in self.completed:
            self.completed.append(node_id)

    # --- 卡牌 → 客观事件 ---

    def _variables(self, ctx: StoryContext) -> dict[str, Any]:
        focus_id = self.graph.focus_item_id
        focus_item = ctx.world.items.get(focus_id) if focus_id else None
        location = None
        if focus_item is not None and focus_item.location_id:
            location = focus_item.location_id
        elif ctx.world.locations:
            location = next(iter(ctx.world.locations))
        return {
            "$focus_item": focus_id,
            "$focus_location": location,
            "$chapter": ctx.chapter_no,
            "$tick": ctx.tick,
        }

    def build_event(
        self,
        card: StoryletCard,
        ctx: StoryContext,
        *,
        sequence_id: int,
        causation_id: str | None = None,
    ) -> Any | None:
        """把卡牌的事件模板解析成 WorldEvent；模板里没有 event 则返回 None。"""
        spec = card.event
        if not spec:
            return None
        variables = self._variables(ctx)
        payload = _resolve(spec.get("payload", {}), variables)
        location_id = _resolve(spec.get("location_id", "$focus_location"), variables)
        target_id = _resolve(spec.get("target_id"), variables)
        actor_id = _resolve(spec.get("actor_id"), variables)
        return make_event(
            str(spec["type"]),
            sequence_id=sequence_id,
            world_time=ctx.tick,
            actor_id=actor_id,
            target_id=target_id,
            location_id=location_id if isinstance(location_id, str) else None,
            causation_id=causation_id,
            payload=payload,
            importance=int(spec.get("importance", 5)),
        )
