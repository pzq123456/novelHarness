"""Critic Graph：事实一致性（确定性检查）+ 人物一致性与章节质量（LLM）。"""

from __future__ import annotations

import re
from typing import Any, TypedDict

from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from agents.models import build_model
from app.config import Settings
from app.config import settings as default_settings
from domain.schemas import Critique, NarrativeContext, SceneDraft
from world.state import WorldState


class CriticState(TypedDict):
    context: NarrativeContext
    world: WorldState
    draft_text: str
    deterministic_violations: list[str]
    prompt: str
    critique: Any | None
    error: str | None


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


def check_deterministic_facts(
    draft_text: str, context: NarrativeContext, world: WorldState
) -> list[str]:
    """不依赖模型的硬检查：秘密泄露、归属写错、凭空交易与虚构数额。"""
    violations: list[str] = []

    allowed_numbers = set(context.allowed_amounts) | {
        int(number)
        for fact in context.facts_to_preserve
        for number in re.findall(r"\d+", fact)
    }
    for match in re.finditer(r"([零一二两三四五六七八九十百千0-9]+)灵石", draft_text):
        value = _cn_to_int(match.group(1))
        if value is not None and value not in allowed_numbers:
            violations.append(f"出现了账本没有的灵石数额：{match.group(0)}")

    if any("没有任何转手" in fact for fact in context.facts_to_preserve):
        for phrase in ("赊账", "赊", "封存", "定金", "回购", "转手", "以物易物"):
            if phrase in draft_text:
                violations.append(f"编造了账本中不存在的交易行为：{phrase}")
    for secret in context.secrets_to_hide:
        phrase = secret.split("私下相信：", 1)[-1]
        if phrase and phrase in draft_text:
            violations.append(f"本章提前泄露了尚未公开的信息：{phrase}")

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
                    violations.append(f"物品归属写错：{character.name} 并未 {verb} {item_name}")

    if context.relevant_characters and not any(
        world.characters[cid].name in draft_text
        for cid in context.relevant_characters
        if cid in world.characters
    ):
        violations.append("章节正文没有出现任何本章相关人物")
    return violations


def _build_prompt(
    context: NarrativeContext,
    draft_text: str,
    deterministic_violations: list[str],
) -> str:
    return "\n".join([
        "# 审查任务",
        f"第 {context.chapter_no} 章初稿：",
        draft_text,
        "",
        f"场景目标：{context.scene_goal}",
        "必须保持的事实：",
        *(f"- {f}" for f in context.facts_to_preserve),
        "尚未公开的信息：",
        *(f"- {s}" for s in (context.secrets_to_hide or ["无"])),
        "",
        f"确定性检查已发现的问题：{deterministic_violations or '无'}",
        "",
        (
            "请检查：1) 是否违背账本事实或提前泄露秘密；2) 人物反应是否符合其已知信息与目标；"
            "3) 节奏、对抗与结尾钩子是否有继续阅读的动力。quality_score 为 1～10 整数。"
        ),
        "如存在事实错误或明显问题，revision_needed 设为 true 并给出具体 feedback。",
    ])


def build_critic_graph(model: Runnable):
    async def check(state: CriticState) -> dict:
        return {
            "deterministic_violations": check_deterministic_facts(
                state["draft_text"], state["context"], state["world"]
            )
        }

    async def review(state: CriticState) -> dict:
        try:
            critique = await model.ainvoke(state["prompt"])
            return {"critique": critique, "error": None}
        except Exception as exc:  # noqa: BLE001 - 模型故障由上层记录
            return {"critique": None, "error": f"{type(exc).__name__}: {exc}"}

    async def merge(state: CriticState) -> dict:
        critique = state["critique"]
        if critique is None:
            return {}
        data = critique.model_dump() if isinstance(critique, Critique) else dict(critique)
        merged = Critique.model_validate(data)
        for violation in state["deterministic_violations"]:
            if violation not in merged.fact_violations:
                merged.fact_violations.append(violation)
        if merged.fact_violations:
            merged.revision_needed = True
        return {"critique": merged}

    builder = StateGraph(CriticState)
    builder.add_node("check", check)
    builder.add_node("review", review)
    builder.add_node("merge", merge)
    builder.set_entry_point("check")
    builder.add_edge("check", "review")
    builder.add_edge("review", "merge")
    builder.add_edge("merge", END)
    return builder.compile()


async def review_scene(
    context: NarrativeContext,
    draft: SceneDraft,
    world: WorldState,
    *,
    model: Runnable | None = None,
    config: Settings = default_settings,
) -> Critique:
    if model is None:
        model = build_model(config).with_structured_output(
            Critique, method=config.structured_output_mode
        )
    violations = check_deterministic_facts(draft.text, context, world)
    graph = build_critic_graph(model)
    result = await graph.ainvoke(
        {
            "context": context,
            "world": world,
            "draft_text": draft.text,
            "deterministic_violations": violations,
            "prompt": _build_prompt(context, draft.text, violations),
            "critique": None,
            "error": None,
        }
    )
    critique = result["critique"]
    if critique is None:
        raise RuntimeError(result["error"] or "Critic 未产出审查结果")
    return critique
