"""青云坊市题材插件：把散落在引擎里的题材语义全部收拢到这里。

拍卖、灵石、筑基丹、验货、流言……这些是**青云坊市**的概念，
不是"无头叙事引擎"的概念。引擎只提供事件账本、重放、仲裁、
视角投影与章节流水线；下面每一个钩子回答的都是"在这个题材里，X 是什么意思"。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from engine.context import base_available_actions
from engine.events import make_event
from engine.plugin import StoryPlugin
from engine.schemas import (
    ActionProposal,
    Tension,
    ValidationResult,
    WorldEvent,
)
from engine.state import WorldState

PROJECT_DIR = Path(__file__).resolve().parent
RULES_PATH = PROJECT_DIR / "world_rules.yaml"
STORY_GRAPH_PATH = PROJECT_DIR / "story_graph.yaml"

SETTLE_ITEM_ID = "foundation_pill"

_ACTION_ORDER = ("bid", "buy", "talk", "observe", "leave", "wait")

_EVENT_TYPE_BY_ACTION = {"bid": "BidPlaced", "buy": "ItemPurchased"}

_STYLE_GUIDE = (
    "中文仙侠小说，第三人称限知叙事，冷峻克制的白描；"
    "用具体动作、对话和环境呈现，不写事件流水账；"
    "每章 800～1200 字，结尾留下悬念或未解决的张力。"
)

_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_UNITS = {"十": 10, "百": 100, "千": 1000}


def _cn_to_int(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    total = 0
    current = 0
    for char in text:
        if char in _DIGITS:
            current = _DIGITS[char]
        elif char in _UNITS:
            total += (current or 1) * _UNITS[char]
            current = 0
        else:
            return None
    return total + current


def _reject(
    action: ActionProposal | None, reason: str, errors: list[str]
) -> ValidationResult:
    return ValidationResult(accepted=False, reason=reason, errors=errors, action=action)


def _item_name(world: WorldState, item_id: Any) -> str:
    if item_id is None:
        return "某物"
    item = world.items.get(item_id)
    return item.name if item else "未知物品"


def _actor_name(world: WorldState, actor_id: Any) -> str | None:
    if actor_id is None:
        return None
    character = world.characters.get(actor_id)
    return character.name if character else None


# ---------------------------------------------------------------------------
# 事件工厂（题材事件）
# ---------------------------------------------------------------------------


def event_for_announcement(
    *,
    sequence_id: int,
    world_time: int,
    item_id: str,
    location_id: str,
    starting_price: int,
) -> WorldEvent:
    return make_event(
        "AuctionAnnounced",
        sequence_id=sequence_id,
        world_time=world_time,
        target_id=item_id,
        location_id=location_id,
        payload={"item_id": item_id, "starting_price": starting_price},
        importance=7,
    )


def event_for_settlement(
    *,
    sequence_id: int,
    world_time: int,
    item_id: str,
    location_id: str,
    winner_id: str,
    seller_id: str | None,
    price: int,
    causation_id: str | None = None,
) -> WorldEvent:
    return make_event(
        "AuctionSettled",
        sequence_id=sequence_id,
        world_time=world_time,
        actor_id=winner_id,
        target_id=item_id,
        location_id=location_id,
        causation_id=causation_id,
        payload={
            "item_id": item_id,
            "winner_id": winner_id,
            "seller_id": seller_id,
            "price": price,
        },
        importance=9,
    )


def event_for_settlement_failure(
    *,
    sequence_id: int,
    world_time: int,
    item_id: str,
    location_id: str,
    reason: str,
    errors: list[str],
    winner_id: str | None = None,
    bid: int | None = None,
    causation_id: str | None = None,
) -> WorldEvent:
    """结算失败也必须入账，不允许静默 return [] 卡死拍卖。"""
    return make_event(
        "SettlementFailed",
        sequence_id=sequence_id,
        world_time=world_time,
        target_id=item_id,
        location_id=location_id,
        causation_id=causation_id,
        payload={
            "item_id": item_id,
            "winner_id": winner_id,
            "bid": bid,
            "reason": reason,
            "errors": errors,
        },
        importance=8,
    )


# ---------------------------------------------------------------------------
# 题材插件
# ---------------------------------------------------------------------------


class QingyunMarketPlugin(StoryPlugin):
    """青云坊市：灵石竞价拍卖 + 信息差悬疑。"""

    id = "qingyun_market"
    tags = ("xianxia", "market", "auction")

    def __init__(
        self,
        *,
        rules_path: str | Path | None = RULES_PATH,
        story_graph_path: str | Path | None = STORY_GRAPH_PATH,
        settlement_tick: int | None = 4,
        settle_item_id: str = SETTLE_ITEM_ID,
    ) -> None:
        super().__init__(
            rules_path=rules_path,
            story_graph_path=story_graph_path,
            settlement_tick=settlement_tick,
        )
        self.settle_item_id = settle_item_id

    # ------------------------------------------------------------------
    # 行动校验：竞价与直购
    # ------------------------------------------------------------------

    def validate_action(
        self, proposal: ActionProposal, world: WorldState, actor: Any
    ) -> ValidationResult | None:
        action_type = proposal.action_type
        if action_type not in ("bid", "buy"):
            return None

        target_id = proposal.target_id
        amount = proposal.amount
        available_stones = actor.spirit_stones - actor.reserved_funds

        if not target_id:
            return _reject(proposal, f"{action_type} 需要 target_id", ["missing target_id"])

        if action_type == "bid":
            if amount is None:
                return _reject(proposal, "竞价需要提供 amount", ["missing amount for bid"])
            item = world.items.get(target_id)
            if item is None:
                return _reject(proposal, f"未知物品: {target_id}", [f"unknown item: {target_id}"])
            if item.status != "auction":
                return _reject(proposal, f"物品未在拍卖中: {item.name}", ["item is not on auction"])
            if item.location_id != actor.location_id:
                return _reject(proposal, "角色与拍卖品不在同一地点", ["actor is not at the item location"])
            if item.highest_bidder_id == actor.id:
                return _reject(proposal, "已经是当前最高出价者", ["already the highest bidder"])
            floor = item.highest_bid if item.highest_bid is not None else item.price
            if item.highest_bid is None:
                if amount < floor:  # type: ignore[operator]
                    return _reject(proposal, f"出价低于起拍价 {floor}", ["bid below starting price"])
            elif amount <= floor:  # type: ignore[operator]
                return _reject(proposal, f"出价未超过当前最高价 {floor}", ["bid does not exceed current bid"])
            if amount > available_stones:  # type: ignore[operator]
                return _reject(
                    proposal,
                    "灵石不足",
                    ["insufficient spirit stones (reserved funds excluded)"],
                )
            return ValidationResult(
                accepted=True,
                reason=f"{actor.name} 出价 {amount}",
                action=proposal,
                resolved_price=amount,
                resolved_owner_id=item.owner_id,
            )

        item = world.items.get(target_id)
        if item is None:
            return _reject(proposal, f"未知物品: {target_id}", [f"unknown item: {target_id}"])
        if item.status != "available":
            return _reject(proposal, f"物品不可直接购买 (status={item.status})", ["item is not available for purchase"])
        if item.quantity < 1:
            return _reject(proposal, "物品库存不足", ["out of stock"])
        if item.owner_id is None:
            return _reject(proposal, "物品没有卖家", ["item has no owner"])
        if item.owner_id == actor.id:
            return _reject(proposal, "不能购买自己的物品", ["cannot buy own item"])
        if item.location_id != actor.location_id:
            return _reject(proposal, "角色与物品不在同一地点", ["actor is not at the item location"])
        if amount is not None and amount != item.price:
            return _reject(proposal, f"出价与标价不符 (标价 {item.price})", ["amount does not match list price"])
        if item.price > available_stones:
            return _reject(
                proposal,
                "灵石不足",
                ["insufficient spirit stones (reserved funds excluded)"],
            )
        return ValidationResult(
            accepted=True,
            reason=f"{actor.name} 买下 {item.name}",
            action=proposal,
            resolved_price=item.price,
            resolved_owner_id=item.owner_id,
        )

    # ------------------------------------------------------------------
    # 行动 → 事件
    # ------------------------------------------------------------------

    def event_for_action(
        self, proposal: ActionProposal, result: ValidationResult, **kwargs: Any
    ) -> WorldEvent | None:
        action_type = proposal.action_type
        if action_type == "bid":
            payload: dict[str, Any] = {
                "proposal_id": proposal.id,
                "item_id": proposal.target_id,
                "amount": proposal.amount,
            }
        elif action_type == "buy":
            payload = {
                "proposal_id": proposal.id,
                "item_id": proposal.target_id,
                "price": result.resolved_price,
                "buyer_id": proposal.actor_id,
                "seller_id": result.resolved_owner_id,
            }
        else:
            return None

        overrides = kwargs.get("payload_overrides") or {}
        payload.update(overrides)
        return make_event(
            _EVENT_TYPE_BY_ACTION[action_type],
            sequence_id=kwargs["sequence_id"],
            world_time=kwargs["world_time"],
            actor_id=proposal.actor_id,
            target_id=proposal.target_id,
            location_id=kwargs.get("location_id"),
            causation_id=kwargs.get("causation_id"),
            payload=payload,
        )

    # ------------------------------------------------------------------
    # 事件 → 状态
    # ------------------------------------------------------------------

    @staticmethod
    def _pay(world: WorldState, buyer_id: str, seller_id: str | None, price: int) -> None:
        buyer = world.characters.get(buyer_id)
        if buyer is not None:
            buyer.spirit_stones -= price
        if seller_id is not None and seller_id != buyer_id:
            seller = world.characters.get(seller_id)
            if seller is not None:
                seller.spirit_stones += price

    @staticmethod
    def _release_reserved(world: WorldState, character_id: str | None, amount: int) -> None:
        if not character_id or amount <= 0:
            return
        character = world.characters.get(character_id)
        if character is not None:
            character.reserved_funds = max(0, character.reserved_funds - int(amount))

    def apply_event(self, world: WorldState, event: WorldEvent) -> None:
        payload = event.payload
        event_type = event.event_type

        if event_type == "AuctionAnnounced":
            item = world.items.get(payload["item_id"])
            if item is not None:
                # 重新拍卖前释放旧最高出价者的冻结资金，避免锁定泄漏。
                self._release_reserved(world, item.highest_bidder_id, int(item.highest_bid or 0))
                item.status = "auction"
                item.price = int(payload.get("starting_price", item.price))
                item.highest_bid = None
                item.highest_bidder_id = None
                if event.location_id is not None:
                    item.location_id = event.location_id

        elif event_type == "BidPlaced":
            item = world.items.get(payload["item_id"])
            if item is not None:
                old_bidder = item.highest_bidder_id
                old_bid = item.highest_bid
                if old_bidder and old_bid is not None:
                    self._release_reserved(world, old_bidder, int(old_bid))
                amount = int(payload["amount"])
                item.highest_bid = amount
                item.highest_bidder_id = event.actor_id
                if event.actor_id:
                    bidder = world.characters.get(event.actor_id)
                    if bidder is not None:
                        bidder.reserved_funds += amount

        elif event_type == "ItemPurchased":
            item = world.items.get(payload["item_id"])
            if item is not None:
                seller_id = item.owner_id
                self._pay(world, payload["buyer_id"], seller_id, int(payload["price"]))
                if item.quantity > 1:
                    # 多数量库存：卖出一件后剩余库存仍归原卖家且保持 available。
                    item.quantity -= 1
                else:
                    item.quantity = max(0, item.quantity - 1)
                    item.owner_id = payload["buyer_id"]
                    item.status = "sold"

        elif event_type == "AuctionSettled":
            item = world.items.get(payload["item_id"])
            if item is not None:
                seller_id = item.owner_id
                winner_id = payload["winner_id"]
                price = int(payload["price"])
                self._pay(world, winner_id, seller_id, price)
                self._release_reserved(world, winner_id, price)
                item.owner_id = winner_id
                item.status = "sold"
                item.quantity = max(0, item.quantity - 1)

        elif event_type == "SettlementFailed":
            item = world.items.get(payload.get("item_id"))
            winner_id = payload.get("winner_id")
            bid = payload.get("bid")
            if winner_id and bid is not None:
                self._release_reserved(world, str(winner_id), int(bid))
            if item is not None:
                # 退回物品：恢复为可交易状态并清空本轮最高出价。
                item.status = "available"
                item.highest_bid = None
                item.highest_bidder_id = None

        elif event_type == "AppraisalResult":
            item = world.items.get(payload["item_id"])
            if item is not None:
                suffix = f"（验货：{payload.get('verdict')}）"
                if suffix not in item.description:
                    item.description += suffix

        # DialogueSpoken / ObservationMade / CharacterWaited / ActionRejected /
        # RumorSpread / VendorMissing / SecretRevealed / ModelCallFailed /
        # CharacterMoved 只影响角色认知，不改变世界客观状态。

    # ------------------------------------------------------------------
    # 可用行动
    # ------------------------------------------------------------------

    def available_actions(self, world: WorldState, character_id: str) -> list[str]:
        character = world.characters[character_id]
        location_id = character.location_id
        candidates = base_available_actions(world, character_id)
        available_stones = character.spirit_stones - character.reserved_funds
        local_items = [i for i in world.items.values() if i.location_id == location_id]
        for item in local_items:
            if (
                item.status == "auction"
                and item.highest_bidder_id != character.id
                and available_stones >= (item.highest_bid if item.highest_bid is not None else item.price)
            ):
                candidates.add("bid")
            if (
                item.status == "available"
                and item.owner_id not in (None, character_id)
                and item.quantity > 0
                and item.price <= available_stones
            ):
                candidates.add("buy")
        return [action for action in _ACTION_ORDER if action in candidates]

    # ------------------------------------------------------------------
    # 生命周期：开局公告与结算
    # ------------------------------------------------------------------

    def on_start(self, session: Any) -> list[WorldEvent]:
        item = session.world.items.get(self.settle_item_id)
        if item is None:
            return []
        return [
            event_for_announcement(
                sequence_id=session.world.next_sequence_id,
                world_time=session.world.world_time,
                item_id=self.settle_item_id,
                location_id=item.location_id or "",
                starting_price=item.price,
            )
        ]

    def validate_settlement(self, world: WorldState, item_id: str) -> ValidationResult:
        """拍卖结算规则（由 Python / Director 触发，不来自角色行动）。"""
        item = world.items.get(item_id)
        if item is None:
            return _reject(None, f"未知物品: {item_id}", [f"unknown item: {item_id}"])
        if item.status != "auction":
            return _reject(None, "物品不在拍卖中", ["item is not on auction"])
        if item.highest_bidder_id is None or item.highest_bid is None:
            return _reject(None, "尚无有效出价", ["no valid bid"])
        winner = world.characters.get(item.highest_bidder_id)
        if winner is None:
            return _reject(None, "中标角色不存在", ["unknown winner"])
        if winner.spirit_stones < item.highest_bid:
            return _reject(None, "中标者灵石不足", ["winner cannot afford the bid"])
        return ValidationResult(
            accepted=True,
            reason=f"{winner.name} 以 {item.highest_bid} 灵石中标",
            resolved_price=item.highest_bid,
            resolved_owner_id=item.owner_id,
        )

    def on_settle(self, session: Any) -> list[WorldEvent]:
        item = session.world.items.get(self.settle_item_id)
        if item is None or item.status != "auction":
            return []
        result = self.validate_settlement(session.world, self.settle_item_id)
        common = {
            "sequence_id": session.world.next_sequence_id,
            "world_time": session.world.world_time,
            "item_id": self.settle_item_id,
            "location_id": item.location_id or "",
            "causation_id": session.last_event_id,
        }
        if not result.accepted:
            # 结算失败必须入账并退回物品，绝不静默卡死。
            event = event_for_settlement_failure(
                reason=result.reason,
                errors=list(result.errors),
                winner_id=item.highest_bidder_id,
                bid=item.highest_bid,
                **common,
            )
        else:
            event = event_for_settlement(
                winner_id=item.highest_bidder_id or "",  # type: ignore[arg-type]
                seller_id=result.resolved_owner_id,
                price=result.resolved_price or 0,
                **common,
            )
        session.commit(event)
        return [event]

    # ------------------------------------------------------------------
    # Director：张力、场景目标与剧情种子
    # ------------------------------------------------------------------

    def tensions(
        self, world: WorldState, views: dict, events: list[WorldEvent]
    ) -> list[Tension]:
        """同物争夺：同一件拍品被多名角色盯上。"""
        tensions: list[Tension] = []
        recent = events[-10:]
        for item in world.items.values():
            if item.status not in ("auction", "sold"):
                continue
            contenders = {
                character.id
                for character in world.characters.values()
                if item.name in "".join(character.goals)
                or character.id == item.highest_bidder_id
                or any(
                    event.event_type == "BidPlaced"
                    and event.actor_id == character.id
                    and event.payload.get("item_id") == item.id
                    for event in recent
                )
            }
            if len(contenders) >= 2:
                tensions.append(
                    Tension(
                        kind="same_item",
                        description=f"{item.name} 被 {len(contenders)} 名修士争夺",
                        severity=8,
                        evidence_event_ids=[
                            e.event_id for e in recent
                            if e.event_type in ("BidPlaced", "AuctionSettled")
                        ][-4:],
                    )
                )
        return tensions

    # ------------------------------------------------------------------
    # 渲染：事件描述、文风、事实口径
    # ------------------------------------------------------------------

    def describe_event(
        self, event: WorldEvent, world: WorldState, viewer_id: str
    ) -> str | None:
        payload = event.payload
        event_type = event.event_type
        actor_name = _actor_name(world, event.actor_id) or "某人"

        if event_type == "AuctionAnnounced":
            return (
                f"坊市宣布拍卖 {_item_name(world, payload.get('item_id'))}，"
                f"起拍价 {payload.get('starting_price')} 灵石"
            )
        if event_type == "BidPlaced":
            return f"{actor_name} 对 {_item_name(world, payload.get('item_id'))} 出价 {payload.get('amount')} 灵石"
        if event_type == "ItemPurchased":
            buyer = _actor_name(world, payload.get("buyer_id")) or "某位买家"
            return (
                f"{buyer} 以 {payload.get('price')} 灵石"
                f"买下 {_item_name(world, payload.get('item_id'))}"
            )
        if event_type == "AuctionSettled":
            winner = _actor_name(world, payload.get("winner_id")) or actor_name
            return (
                f"{winner} 以 {payload.get('price')} 灵石"
                f"拍得 {_item_name(world, payload.get('item_id'))}"
            )
        if event_type == "RumorSpread":
            return str(
                payload.get("text")
                or payload.get("public_belief")
                or "一则流言在坊市中传开"
            )
        if event_type == "AppraisalResult":
            verdict = payload.get("verdict") or payload.get("public_belief") or "结果不明"
            text = payload.get("text")
            suffix = f"（{text}）" if text else ""
            return (
                f"{_item_name(world, payload.get('item_id'))} 的验货结果：{verdict}{suffix}"
            )
        if event_type == "VendorMissing":
            return str(payload.get("text") or payload.get("public_belief") or "卖家失踪")
        if event_type == "SecretRevealed":
            content = payload.get("text") or payload.get("public_belief") or "某个秘密被公开"
            return f"{actor_name} 公开揭露：{content}"
        if event_type == "SettlementFailed":
            return (
                f"{_item_name(world, payload.get('item_id'))} 拍卖结算失败："
                f"{payload.get('reason') or '未知原因'}"
            )
        return None

    def style_guide(self) -> str:
        return _STYLE_GUIDE

    def narrative_facts(
        self, world: WorldState, history: list[WorldEvent], relevant: list[str]
    ) -> list[str]:
        facts: list[str] = []
        for item in world.items.values():
            if item.status in ("sold", "auction"):
                facts.append(f"{item.name} 归属 {item.owner_id or '尚未拍定'}（{item.status}）")
            transfers = [
                event for event in history
                if event.event_type in ("AuctionSettled", "ItemPurchased")
                and event.payload.get("item_id") == item.id
            ]
            if transfers:
                for transfer in transfers:
                    facts.append(
                        f"{item.name} 成交价 {transfer.payload.get('price')} 灵石，"
                        f"买家 {transfer.payload.get('winner_id') or transfer.payload.get('buyer_id')}，"
                        f"卖家 {transfer.payload.get('seller_id')}"
                    )
                facts.append(
                    f"{item.name} 的归属变化只有上述 {len(transfers)} 次，"
                    "此后没有任何转手、赊账、封存或回购事件"
                )
        bids = [
            event.payload.get("amount") for event in history
            if event.event_type == "BidPlaced" and event.payload.get("amount") is not None
        ]
        if bids:
            facts.append("出价记录：" + "、".join(str(amount) for amount in bids))
        for cid in relevant:
            character = world.characters[cid]
            facts.append(
                f"{character.name} 灵石 {character.spirit_stones}，位置 {character.location_id}"
            )
        return facts

    def allowed_amounts(self, world: WorldState, history: list[WorldEvent]) -> set[int]:
        allowed: set[int] = set()
        for event in history:
            for key in ("amount", "price", "starting_price"):
                value = event.payload.get(key)
                if isinstance(value, (int, float)):
                    allowed.add(int(value))
        allowed.update(character.spirit_stones for character in world.characters.values())
        return allowed

    def critic_checks(
        self, draft_text: str, context: Any, world: WorldState
    ) -> tuple[list[str], list[str]]:
        """金额与归属是硬错误；禁词类（赊账/封存/回购……）降为软警告。"""
        hard: list[str] = []
        soft: list[str] = []

        allowed_numbers = set(context.allowed_amounts) | {
            int(number)
            for fact in context.facts_to_preserve
            for number in re.findall(r"\d+", fact)
        }
        for match in re.finditer(r"([零一二两三四五六七八九十百千0-9]+)灵石", draft_text):
            value = _cn_to_int(match.group(1))
            if value is not None and value not in allowed_numbers:
                hard.append(f"出现了账本没有的灵石数额：{match.group(0)}")

        if any("没有任何转手" in fact for fact in context.facts_to_preserve):
            for phrase in ("赊账", "赊", "封存", "定金", "回购", "转手", "以物易物"):
                if phrase in draft_text:
                    soft.append(f"用词暗示账本中不存在的交易行为：{phrase}")

        for fact in context.facts_to_preserve:
            if " 归属 " not in fact:
                continue
            item_name, rest = fact.split(" 归属 ", 1)
            owner_id = rest.split("（", 1)[0]
            for cid in context.relevant_characters:
                character = world.characters.get(cid)
                if character is None or cid == owner_id:
                    continue
                for verb in ("拍得", "获得", "买下", "拿下"):
                    if (
                        f"{character.name}{verb}{item_name}" in draft_text
                        or f"{character.name} {verb} {item_name}" in draft_text
                    ):
                        hard.append(f"物品归属写错：{character.name} 并未 {verb} {item_name}")
        return hard, soft

    # ------------------------------------------------------------------
    # 报告
    # ------------------------------------------------------------------

    def run_summary(self, run: Any) -> str:
        world = run.world
        parts: list[str] = []
        item = world.items.get(self.settle_item_id)
        if item is not None:
            parts.append(f"{item.name} 归属 {item.owner_id}（{item.status}）")
        for character in sorted(world.characters.values(), key=lambda c: c.id):
            parts.append(f"{character.name}灵石 {character.spirit_stones}")
        parts.append(f"事件数 {len(run.events)}")
        parts.append(f"决策留痕 {len(run.traces)}")
        return "；".join(parts)

    def report_columns(self, world: WorldState) -> list[str]:
        item = world.items.get(self.settle_item_id)
        label = item.name if item is not None else "标的"
        columns = [f"{label}归属", f"{label}状态"]
        columns += [
            f"{character.name}灵石"
            for character in sorted(world.characters.values(), key=lambda c: c.id)
        ]
        return columns

    def report_values(self, world: WorldState) -> list[str]:
        item = world.items.get(self.settle_item_id)
        values = [str(item.owner_id), item.status] if item is not None else ["-", "-"]
        values += [
            str(character.spirit_stones)
            for character in sorted(world.characters.values(), key=lambda c: c.id)
        ]
        return values
