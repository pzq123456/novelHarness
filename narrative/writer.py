"""Writer Graph：把已发生的事实组织成场景，不创造账本事实。"""

from __future__ import annotations

from typing import Any, TypedDict

from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from agents.models import build_model
from app.config import Settings
from app.config import settings as default_settings
from domain.schemas import NarrativeContext, SceneDraft
from world.state import WorldState


class WriterState(TypedDict):
    context: NarrativeContext
    events_text: str
    feedback: str
    prompt: str
    draft: Any | None
    error: str | None


def build_writer_prompt(context: NarrativeContext, events_text: str, feedback: str = "") -> str:
    lines = [
        f"# 写作任务：第 {context.chapter_no} 章",
        f"场景目标：{context.scene_goal}",
        f"世界时间：{context.world_time_start} — {context.world_time_end}",
        f"涉及人物：{'、'.join(context.relevant_characters)}",
        "",
        "## 本章已发生的客观事件（不可改写、不可添加未列事件）",
        events_text,
        "",
        "## 必须保持的事实（写错即为事实错误）",
        *(f"- {fact}" for fact in context.facts_to_preserve),
        "",
        "## 尚未公开的信息（本章不得让读者提前知道）",
        *(f"- {secret}" for secret in context.secrets_to_hide),
        "",
        f"## 风格\n{context.style_guide}",
        "",
        "## 硬性规则",
        "1. 只能补充动作、对话、环境、心理描写；不得改变事件结果、物品归属、灵石数量、人物位置与知情状态。",
        (
            "2. 成交价、付款、余额、归属必须逐字照抄上面的『必须保持的事实』与事件；"
            "严禁编造赊账、封存、定金、回购、转手、以物易物、额外丹药或任何未列出的价格。"
        ),
        "3. 丹药一旦归属某人，本章及后续章节都不得写它易主，除非事实清单里列出了转手事件。",
        "4. 不要写成事件流水账；围绕场景目标组织冲突与转折。",
        "5. 人物说话和行动要符合各自已知信息，不要让他们说出尚未公开的事实。",
        "6. 输出 title 与 text 两个字段；title 不要自带『第X章』前缀；text 为完整章节正文。",
    ]
    if feedback:
        lines += ["", "## 上一稿的修改意见", feedback]
    return "\n".join(lines)


def build_writer_graph(model: Runnable, config: Settings = default_settings):
    async def render(state: WriterState) -> dict:
        context = state["context"]
        events_text = state["events_text"]
        return {"prompt": build_writer_prompt(context, events_text, state["feedback"])}

    async def generate(state: WriterState) -> dict:
        try:
            draft = await model.ainvoke(state["prompt"])
            return {"draft": draft, "error": None}
        except Exception as exc:  # noqa: BLE001 - 模型故障由上层记录，不破坏账本
            return {"draft": None, "error": f"{type(exc).__name__}: {exc}"}

    async def finalize(state: WriterState) -> dict:
        draft = state["draft"]
        if draft is None:
            return {}
        data = draft.model_dump() if isinstance(draft, SceneDraft) else dict(draft)
        checked = SceneDraft.model_validate(data)
        return {"draft": checked}

    builder = StateGraph(WriterState)
    builder.add_node("render", render)
    builder.add_node("generate", generate)
    builder.add_node("finalize", finalize)
    builder.set_entry_point("render")
    builder.add_edge("render", "generate")
    builder.add_edge("generate", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile()


async def write_scene(
    context: NarrativeContext,
    events: list,
    world: WorldState,
    *,
    model: Runnable | None = None,
    config: Settings = default_settings,
    feedback: str = "",
) -> SceneDraft:
    from simulation.context import describe_event

    if model is None:
        model = build_model(config).with_structured_output(
            SceneDraft, method=config.structured_output_mode
        )
    events_text = "\n".join(
        f"- [t={event.world_time}] {describe_event(event, world, event.actor_id or '')}"
        for event in events
    ) or "- 无可用事件"
    graph = build_writer_graph(model, config)
    result = await graph.ainvoke(
        {
            "context": context,
            "events_text": events_text,
            "feedback": feedback,
            "prompt": "",
            "draft": None,
            "error": None,
        }
    )
    draft = result["draft"]
    if draft is None:
        raise RuntimeError(result["error"] or "Writer 未产出场景")
    return draft
