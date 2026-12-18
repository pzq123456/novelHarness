"""题材插件协议：引擎只提供机制，题材语义全部由插件解释。

分工边界：

* **引擎**负责机制 —— 事件账本、`ledger.append → apply_event → project_event`
  的提交顺序、`replay_events` 可重放、信息差投影、顺序仲裁 `arbitrate_actions`、
  事实硬门与兜底、章节生产流水线。
* **插件**负责语义 —— 某个题材里"竞价是否合法"、一个事件该用什么自然语言描述、
  状态如何转移、文风与事实口径、何时结算、剧情种子长什么样。

所有钩子都有默认实现（返回 ``None`` / 空），因此引擎可以对任意插件安全调用，
不认识的题材语义一律退回引擎的通用行为。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.complications import ComplicationDeck
from engine.rules import RuleBook
from engine.schemas import (
    ActionProposal,
    CharacterContext,
    CloseupCard,
    ItemSummary,
    Tension,
    ValidationResult,
    WorldEvent,
)
from engine.state import WorldState
from engine.storylet import StoryGraph

if TYPE_CHECKING:
    from engine.session import SimulationSession


class StoryPlugin:
    """题材插件基类。子类只需覆写自己关心的钩子。"""

    id: str = "generic"
    tags: tuple[str, ...] = ()
    # "scene" = 旧版逐 tick/逐场渲染；"longform" = 大纲硬校验 + 整章连贯渲染。
    render_mode: str = "scene"

    def __init__(
        self,
        *,
        rules_path: str | Path | None = None,
        story_graph_path: str | Path | None = None,
        complications_path: str | Path | None = None,
        settlement_tick: int | None = None,
    ) -> None:
        self.rules_path = Path(rules_path) if rules_path is not None else None
        self.story_graph_path = (
            Path(story_graph_path) if story_graph_path is not None else None
        )
        self.complications_path = (
            Path(complications_path) if complications_path is not None else None
        )
        # 该题材在第几个 Tick 结算；None 表示本题材没有自动结算。
        self.settlement_tick = settlement_tick
        self._rulebook: RuleBook | None = None
        self._story_graph: StoryGraph | None = None
        self._complications_deck: ComplicationDeck | None = None

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------

    @property
    def rulebook(self) -> RuleBook:
        """题材的只读规则集（world_rules.yaml）。引擎不认识文件在哪。"""
        if self._rulebook is None:
            self._rulebook = RuleBook.load(self.rules_path)
        return self._rulebook

    @property
    def story_graph(self) -> StoryGraph | None:
        """题材的零 LLM 任务图 + Storylet 卡池（story_graph.yaml）。"""
        if self._story_graph is None and self.story_graph_path is not None:
            self._story_graph = StoryGraph.load(self.story_graph_path)
        return self._story_graph

    @property
    def complications_deck(self) -> ComplicationDeck | None:
        """题材的延迟并发症池（complications.yaml）；未配置时返回 None。"""
        if (
            self._complications_deck is None
            and self.complications_path is not None
            and self.complications_path.exists()
        ):
            self._complications_deck = ComplicationDeck.load(self.complications_path)
        return self._complications_deck

    # ------------------------------------------------------------------
    # 世界模拟钩子
    # ------------------------------------------------------------------

    def validate_action(
        self, proposal: ActionProposal, world: WorldState, actor: Any
    ) -> ValidationResult | None:
        """题材特有的行动合法性；返回 None 表示交给引擎通用校验。"""
        return None

    def event_for_action(
        self, proposal: ActionProposal, result: ValidationResult, **kwargs: Any
    ) -> WorldEvent | None:
        """题材特有的"已接受行动 → 客观事件"映射；返回 None 走引擎通用映射。"""
        return None

    def apply_event(self, world: WorldState, event: WorldEvent) -> None:
        """把题材事件投影到世界状态（原地修改传入的 next_world）。

        引擎在调用后仍会处理通用事件（如 CharacterMoved）并推进 world_time /
        next_sequence_id，因此插件只负责自己认识的事件类型。
        """
        return

    def available_actions(self, world: WorldState, character_id: str) -> list[str] | None:
        """题材扩展的可用行动清单（含顺序）；返回 None 走引擎通用清单。"""
        return None

    def on_start(self, session: SimulationSession) -> list[WorldEvent]:
        """开局注入的客观事件（按 ledger → apply → project 顺序提交）。"""
        return []

    def on_settle(self, session: SimulationSession) -> list[WorldEvent]:
        """结算钩子：由 session.settle(tick) 按 settlement_tick 触发。"""
        return []

    def on_tick(self, session: SimulationSession) -> list[WorldEvent]:
        """每个 Tick 开始时的自动事件（如维生系统自然消耗）。

        返回尚未提交的事件列表，由 ``SimulationSession.begin_tick`` 负责 commit，
        从而保证账本 → 状态 → 视角的顺序不被绕过。
        """
        return []

    # ------------------------------------------------------------------
    # Director 钩子
    # ------------------------------------------------------------------

    def tensions(
        self, world: WorldState, views: dict, events: list[WorldEvent]
    ) -> list[Tension]:
        """题材特有的冲突机会检测（引擎另外检测通用张力）。"""
        return []

    def scene_goal(self, chapter_no: int, tensions: list[Tension]) -> str:
        """本章场景目标；返回空串表示引擎使用通用默认值。

        有 ``story_graph`` 的题材由任务图节点给出目标，这里的钩子只是无图时的兜底。
        """
        return ""

    # ------------------------------------------------------------------
    # 渲染钩子
    # ------------------------------------------------------------------

    def closeup_cards(self) -> list[CloseupCard]:
        """受控随机风格化卡池（“油画特写”等）；默认不启用，不影响旧项目。"""
        return []

    def closeup_probability(self) -> float:
        """每章挂载一次 closeup 卡的概率（0~1）。"""
        return 0.8

    def describe_world_state(self, world: Any) -> list[str]:
        """站内公共遥测 / 全局广播（所有角色可见的环境与系统状态）。"""
        return []

    def describe_resources(self, context: CharacterContext) -> list[str]:
        """角色决策提示词里的「自身资源」行（可多行）。

        默认兜底沿用引擎的通用余额字段；非交易题材可覆写为自然语言资源描述
        （例如种子/粮囤/灵田进度），避免把货币字段硬塞进别的题材。
        """
        return [f"你的可用资金：{context.character.spirit_stones}。"]

    def describe_item_summary(self, item: ItemSummary) -> str:
        """角色决策提示词里单个可见物品的一行描述（不含前导 "- "）。

        默认兜底沿用交易口径；非交易题材可覆写为自然语言描述。
        """
        return (
            f"{item.name}（{item.id}，状态 {item.status}，标价 {item.price}，"
            f"当前最高价 {item.highest_bid}，最高出价者 {item.highest_bidder_id or '无'}）"
        )

    def describe_event(
        self, event: WorldEvent, world: WorldState, viewer_id: str
    ) -> str | None:
        """题材事件的自然语言描述；返回 None 走引擎通用描述。"""
        return None

    def style_guide(self) -> str:
        """Writer 的文风指引。"""
        return ""

    def narrative_facts(
        self,
        world: WorldState,
        history: list[WorldEvent],
        relevant: list[str],
    ) -> list[str]:
        """必须逐字保持的题材事实（归属、数额、资源……）。"""
        return []

    def allowed_amounts(
        self, world: WorldState, history: list[WorldEvent]
    ) -> set[int]:
        """正文中允许出现的数额白名单。"""
        return set()

    def critic_checks(
        self, draft_text: str, context: Any, world: WorldState
    ) -> tuple[list[str], list[str]]:
        """确定性审查：返回 (硬错误, 软警告)。

        金额、归属、泄密这类"事实错误"必须是硬错误（fallback 的唯一依据）；
        只有禁词类（赊账/封存/回购……）可以降为软警告。
        """
        return [], []

    # ------------------------------------------------------------------
    # 报告钩子
    # ------------------------------------------------------------------

    def run_summary(self, run: Any) -> str:
        """CLI 一行摘要。"""
        return ""

    def report_columns(self, world: WorldState) -> list[str]:
        """连续性报告里本题材关注的列名。"""
        return []

    def report_values(self, world: WorldState) -> list[str]:
        """与 report_columns 对齐的一行取值。"""
        return []
