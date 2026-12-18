"""Character Decision Graph：只生成行动意图，不执行行动、不写数据库。"""

from __future__ import annotations

from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from engine.agents.models import build_structured_model
from engine.agents.state import CharacterDecisionState
from engine.config import Settings
from engine.config import settings as default_settings
from engine.plugin import StoryPlugin
from engine.schemas import ActionProposal, CharacterContext

_FALLBACK_PLUGIN = StoryPlugin()


class DecisionError(RuntimeError):
    """模型调用失败或无法产出合规意图。"""


def build_prompt(
    context: CharacterContext,
    prompt_version: str,
    plugin: StoryPlugin | None = None,
) -> str:
    """由确定性上下文渲染提示词；不注入任何未授权信息。

    资源行与物品行交给插件渲染（``describe_resources`` / ``describe_item_summary``），
    这样非交易题材不会看到货币/竞价字段；无插件时退回引擎通用兜底。
    """
    renderer = plugin if plugin is not None else _FALLBACK_PLUGIN
    persona = context.character
    lines = [
        f"# 角色决策（prompt 版本：{prompt_version}）",
        f"你扮演 {persona.name}（{persona.cultivation}， tier={persona.tier}）。",
        f"性格：{'、'.join(persona.personality) or '无特殊标注'}。",
        f"你的目标：{'；'.join(context.current_goals) or '无特殊标注'}。",
        f"你当前相信：{'；'.join(context.beliefs) or '无特殊标注'}。",
    ]
    if persona.misbelief:
        lines.append(f"你的错误认知（你坚信不疑，但未必属实）：{persona.misbelief}。")
    if persona.hidden_agenda:
        lines.append(f"你的隐藏议程（其他角色不知道，可为此隐瞒、嫁祸或破坏）：{persona.hidden_agenda}。")
    if persona.pressure_point:
        lines.append(f"你的精神压力点（触及此处容易做出非理性选择）：{persona.pressure_point}。")
    lines += [
        f"世界时间：{context.world_time}（第 {context.tick} 轮）。",
        f"你所在地点：{context.location.name}（{context.location.id}）。",
        *renderer.describe_resources(context),
        "",
        "## 你能看到的人",
    ]
    lines += [
        f"- {c.name}（{c.id}，{c.cultivation}，对你的关系值 {c.relationship_to_self}）"
        for c in context.visible_characters
    ] or ["- 无"]
    if context.world_notes:
        lines += ["", "## 站内公共遥测 / 世界广播"]
        lines += [f"- {note}" for note in context.world_notes]
    lines += ["", "## 你所在地点的物品"]
    lines += [
        f"- {renderer.describe_item_summary(item)}"
        for item in context.available_items
    ] or ["- 无"]
    lines += ["", "## 你亲历的最近事件"]
    lines += [f"- [t={e.world_time}] {e.description}" for e in context.recent_experiences] or ["- 无"]
    lines += ["", "## 你听说的事情"]
    lines += [f"- {fact}" for fact in context.known_facts] or ["- 无"]
    lines += ["", "## 本轮可用行动", "、".join(context.available_actions) or "wait"]
    lines += [
        "",
        "## 输出规则（必须遵守）",
        "1. 只输出一个符合 ActionProposal schema 的对象，不要输出思维链。",
        f"2. actor_id 必须是 {persona.id}。",
        "3. action_type 必须是上面『本轮可用行动』中的一个。",
        "4. target_id 必须是上下文中出现过的 id；amount 必须是你能承担的数额。",
        (
            f"5. proposal_id 填 {context.proposal_id or '由系统生成'}；rationale 用中文，不超过 40 字，"
            "只写可审查的决策依据。"
        ),
        "6. 你不知道的信息不要猜；其他角色的资金、动机和未公开发现不在你的视野内。",
        (
            "7. 你可以为了隐藏议程或压力点做出自私、隐瞒、嫁祸、破坏公物甚至损人不利己的选择；"
            "也可以基于错误认知行动，不必做道德完人。"
        ),
    ]
    return "\n".join(lines)


def build_character_graph(
    model: Runnable | None = None,
    config: Settings = default_settings,
    *,
    plugin: StoryPlugin | None = None,
):
    """构建三步 Graph：渲染提示词 → 结构化输出 → 归一化与 schema 复核。"""
    structured_model = model if model is not None else build_structured_model(config)

    async def render_prompt(state: CharacterDecisionState) -> dict:
        return {
            "prompt": build_prompt(
                state["context"], config.prompt_version, plugin=plugin
            )
        }

    async def generate(state: CharacterDecisionState) -> dict:
        try:
            proposal = await structured_model.ainvoke(state["prompt"])
            return {"proposal": proposal, "error": None}
        except Exception as exc:  # noqa: BLE001 - 模型故障必须被隔离，不能破坏账本
            return {"proposal": None, "error": f"{type(exc).__name__}: {exc}"}

    async def finalize(state: CharacterDecisionState) -> dict:
        proposal = state["proposal"]
        if proposal is None:
            return {}
        # 防御性归一化：身份与追踪 id 由上下文决定，不由模型决定。
        context = state["context"]
        data = proposal.model_dump() if isinstance(proposal, ActionProposal) else dict(proposal)
        data["actor_id"] = context.character.id
        if context.proposal_id:
            data["id"] = context.proposal_id
        checked = ActionProposal.model_validate(data)
        if not checked.rationale:
            checked.rationale = "依据当前局势做出的选择"
        return {"proposal": checked}

    builder = StateGraph(CharacterDecisionState)
    builder.add_node("render_prompt", render_prompt)
    builder.add_node("generate", generate)
    builder.add_node("finalize", finalize)
    builder.set_entry_point("render_prompt")
    builder.add_edge("render_prompt", "generate")
    builder.add_edge("generate", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile()


async def decide(
    context: CharacterContext,
    *,
    model: Runnable | None = None,
    config: Settings = default_settings,
    plugin: StoryPlugin | None = None,
) -> ActionProposal:
    """里程碑 2 对外接口：一个角色、一次决策、一个 ActionProposal。"""
    graph = build_character_graph(model=model, config=config, plugin=plugin)
    result = await graph.ainvoke(
        {
            "context": context,
            "prompt": "",
            "proposal": None,
            "error": None,
        }
    )
    proposal = result["proposal"]
    if proposal is None:
        raise DecisionError(result["error"] or "模型未产出 ActionProposal")
    return proposal
