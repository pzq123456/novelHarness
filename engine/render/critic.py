"""Critic Graph：事实一致性（确定性检查）+ 人物一致性与章节质量（LLM）。"""

from __future__ import annotations

from typing import Any, TypedDict

from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from engine.agents.models import build_model
from engine.config import Settings
from engine.config import settings as default_settings
from engine.plugin import StoryPlugin
from engine.schemas import Critique, NarrativeContext, SceneDraft
from engine.state import WorldState


class CriticState(TypedDict):
    context: NarrativeContext
    world: WorldState
    draft_text: str
    deterministic_violations: list[str]
    soft_warnings: list[str]
    plugin: Any | None
    prompt: str
    critique: Any | None
    error: str | None


def check_deterministic_facts(
    draft_text: str,
    context: NarrativeContext,
    world: WorldState,
    plugin: StoryPlugin | None = None,
    *,
    require_character: bool = True,
) -> tuple[list[str], list[str]]:
    """不依赖模型的硬检查，返回 (硬错误, 软警告)。

    引擎只负责所有题材共通的部分：秘密泄露、章节相关人物缺失。
    金额、归属、禁词这类题材口径由 ``StoryPlugin.critic_checks`` 给出，
    其中金额 / 归属 / 泄密必须保持硬错误（兜底改写的唯一依据），
    只有禁词类（赊账 / 封存 / 回购……）可以降为软警告。
    """
    hard: list[str] = []
    soft: list[str] = []

    if plugin is not None:
        plugin_hard, plugin_soft = plugin.critic_checks(draft_text, context, world)
        hard.extend(plugin_hard)
        soft.extend(plugin_soft)

    for secret in context.secrets_to_hide:
        if "私下相信：" in secret:
            phrase = secret.split("私下相信：", 1)[-1]
        elif "隐藏议程：" in secret:
            phrase = secret.split("隐藏议程：", 1)[-1]
        else:
            phrase = secret
        if phrase and phrase in draft_text:
            hard.append(f"本章提前泄露了尚未公开的信息：{phrase}")

    if require_character and context.relevant_characters and not any(
        world.characters[cid].name in draft_text
        for cid in context.relevant_characters
        if cid in world.characters
    ):
        hard.append("章节正文没有出现任何本章相关人物")
    return hard, soft


def _build_prompt(
    context: NarrativeContext,
    draft_text: str,
    deterministic_violations: list[str],
    soft_warnings: list[str],
) -> str:
    lines = [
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
    ]
    if soft_warnings:
        lines += ["", "软性提醒（不强制改写，可在 feedback 中建议润色）：", *(f"- {w}" for w in soft_warnings)]
    return "\n".join(lines)


def build_critic_graph(model: Runnable):
    async def check(state: CriticState) -> dict:
        hard, soft = check_deterministic_facts(
            state["draft_text"], state["context"], state["world"], state.get("plugin")
        )
        return {"deterministic_violations": hard, "soft_warnings": soft}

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
        # 软警告不触发重写，只留痕供润色参考。
        for warning in state["soft_warnings"]:
            if warning not in merged.warnings:
                merged.warnings.append(warning)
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
    plugin: StoryPlugin | None = None,
    relax_character_presence: bool = False,
) -> Critique:
    if model is None:
        model = build_model(config).with_structured_output(
            Critique, method=config.structured_output_mode
        )
    violations, warnings = check_deterministic_facts(
        draft.text,
        context,
        world,
        plugin,
        require_character=not relax_character_presence,
    )
    graph = build_critic_graph(model)
    result = await graph.ainvoke(
        {
            "context": context,
            "world": world,
            "draft_text": draft.text,
            "deterministic_violations": violations,
            "soft_warnings": warnings,
            "plugin": plugin,
            "prompt": _build_prompt(context, draft.text, violations, warnings),
            "critique": None,
            "error": None,
        }
    )
    critique = result["critique"]
    if critique is None:
        raise RuntimeError(result["error"] or "Critic 未产出审查结果")
    return critique
