"""Writer Graph：把已发生的事实组织成场景，不创造账本事实。

Writer 通过只读场记工具查询实体状态、查询只读世界规则、固化场景细节；
世界状态只能由角色行动产生事件来改变，Writer 无权改写。
"""

from __future__ import annotations

import json
import operator
import re
from typing import Annotated, Any, TypedDict

from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from engine.agents.models import build_model
from engine.config import Settings
from engine.config import settings as default_settings
from engine.plugin import StoryPlugin
from engine.render.clerk import SceneClerk
from engine.rules import RuleBook
from engine.schemas import CloseupCard, NarrativeContext, SceneDraft
from engine.state import WorldState


class WriterState(TypedDict):
    context: NarrativeContext
    events_text: str
    feedback: str
    prompt: str
    messages: Annotated[list[BaseMessage], operator.add]
    pending_tool_calls: list[dict[str, Any]]
    tool_rounds: int
    draft: Any | None
    error: str | None


def build_writer_prompt(
    context: NarrativeContext,
    events_text: str,
    feedback: str = "",
    *,
    include_tools: bool = True,
    target_words: int | None = None,
    prev_tail: str = "",
    closeup_card: CloseupCard | None = None,
    scene_goal: str = "",
    locked_details: list[str] | None = None,
) -> str:
    goal = scene_goal or context.scene_goal
    lines = [
        f"# 写作任务：第 {context.chapter_no} 章",
        f"场景目标：{goal}",
        f"世界时间：{context.world_time_start} — {context.world_time_end}",
        f"涉及人物：{'、'.join(context.relevant_characters)}",
    ]
    if target_words:
        lines += [
            "",
            "## 本场字数目标",
            f"本场目标字数：约 {target_words} 字（允许 ±20% 浮动，不要写成流水账）。",
        ]
    lines += [
        "",
        "## 本章已发生的客观事件（不可改写、不可添加未列事件）",
        events_text,
    ]
    if prev_tail:
        lines += [
            "",
            "## 上文结尾（必须直接顺承上文结尾的画面/语气自然接写；不要重复上文内容，不要写“与此同时”等生硬转场）",
            prev_tail,
        ]
    lines += [
        "",
        "## 必须保持的事实（写错即为事实错误）",
        *(f"- {fact}" for fact in context.facts_to_preserve),
    ]
    if locked_details:
        lines += [
            "",
            "## 已固化的地点细节（必须保持一致，不得矛盾）",
            *(f"- {detail}" for detail in locked_details),
        ]
    lines += [
        "",
        "## 尚未公开的信息（本章不得让读者提前知道）",
        *(f"- {secret}" for secret in context.secrets_to_hide),
        "",
        "## 风格",
        context.style_guide,
    ]
    if closeup_card is not None:
        lines += [
            "",
            "## 【油画特写指令】（本场允许局部自由发挥）",
            closeup_card.prompt,
            f"建议篇幅：{closeup_card.min_words}～{closeup_card.max_words} 字。",
            (
                "安全沙盒：本段严禁新增交易、改变物品归属或数值、引入新角色或提前剧透后续事件；"
                "不得改写上面的必须保持事实与已发生事件。"
            ),
        ]
    lines += [
        "",
        "## 世界硬规则（只读，违反会被场记工具拒绝）"
        if include_tools
        else "## 世界硬规则（只读硬约束）",
        *(f"- {rule}" for rule in (context.world_rules or ["（本场景未激活额外规则）"])),
        "",
        "## 硬性规则",
        "1. 只能补充动作、对话、环境、心理描写；不得改变事件结果、物品归属、资源数量、人物位置与知情状态。",
        (
            "2. 成交价、付款、余额、归属必须逐字照抄上面的『必须保持的事实』与事件；"
            "严禁编造赊账、封存、定金、回购、转手、以物易物、额外物品或任何未列出的价格。"
        ),
        "3. 物品一旦归属某人，本章及后续章节都不得写它易主，除非事实清单里列出了转手事件。",
        "4. 不要写成事件流水账；围绕场景目标组织冲突与转折。",
        "5. 人物说话和行动要符合各自已知信息，不要让他们说出尚未公开的事实。",
        (
            "6. 你没有修改世界状态的权限：资源消耗、交易、建造、损毁、收获等状态变化"
            "只能由角色在世界模拟中行动产生，正文里不得出现账本中不存在的状态变化。"
        ),
    ]
    if include_tools:
        lines += [
            "",
            "## 场记工具（只读）",
            "你可调用三个工具：get_entity_state、check_world_rule、lock_scene_detail。",
            "1. 需要确认实体当前状态、库存或已锁定细节时调用 get_entity_state。",
            "2. 不确定场景硬约束或数值锚点时调用 check_world_rule 查询当前已激活规则。",
            "3. 首次描写地点具象陈设时调用 lock_scene_detail 固化细节，后续章节不得矛盾。",
            (
                "4. 完成所有需要的工具调用后，不要再调用工具，只输出符合 SceneDraft 的 JSON："
                '{"title": "章节标题", "text": "完整章节正文"}，不要输出额外说明。'
            ),
        ]
    lines += [
        "输出 title 与 text 两个字段；title 不要自带『第X章』前缀；text 为完整章节正文。",
    ]
    if feedback:
        lines += ["", "## 上一稿的修改意见", feedback]
    return "\n".join(lines)


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return str(content)


def _first_json_object(text: str) -> dict[str, Any] | None:
    """从混有说明文字/多个 JSON 的响应里提取第一个合法 SceneDraft 对象。"""
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            candidate, _end = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and ("title" in candidate or "text" in candidate):
            return candidate
    return None


def _loads_scene_dict(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        data = _first_json_object(cleaned)
        if data is None:
            raise
    if not isinstance(data, dict):
        raise TypeError("SceneDraft 输出必须是 JSON 对象")
    return data


def _parse_scene_draft(response: Any) -> SceneDraft:
    if isinstance(response, SceneDraft):
        return response
    if isinstance(response, dict):
        if "title" in response and "text" in response:
            return SceneDraft.model_validate(response)
        raise ValueError("模型输出 dict 缺少 title/text")
    content = getattr(response, "content", response)
    text = _message_text(content)
    try:
        data = _loads_scene_dict(text)
        return SceneDraft.model_validate(data)
    except (json.JSONDecodeError, ValueError, TypeError):
        prose = text.strip()
        # 模型偶尔直接输出正文而不是 SceneDraft JSON：按纯文本正文兜底接收。
        if len(prose) >= 20:
            return SceneDraft(title="", text=prose)
        raise


_TEXT_TOOL_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)


def _normalize_tool_calls(raw_calls: Any) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for index, call in enumerate(raw_calls or []):
        if isinstance(call, dict):
            name = call.get("name", "")
            args = call.get("args", {})
            call_id = call.get("id") or f"call_{index}"
        else:
            name = getattr(call, "name", "")
            args = getattr(call, "args", {})
            call_id = getattr(call, "id", None) or f"call_{index}"
        normalized.append({"name": str(name), "args": args or {}, "id": str(call_id)})
    return normalized


def _extract_text_tool_calls(content: str) -> list[dict[str, Any]]:
    """兜底识别模型以文本形式吐出的 <tool_call>...</tool_call> 工具调用。"""
    calls: list[dict[str, Any]] = []
    for index, match in enumerate(_TEXT_TOOL_CALL.finditer(content or "")):
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict) or not data.get("name"):
            continue
        args = data.get("arguments", data.get("args", {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        calls.append(
            {
                "name": str(data["name"]),
                "args": args if isinstance(args, dict) else {},
                "id": f"text_call_{index}",
                "_text_fallback": True,
            }
        )
    return calls


def build_writer_graph(
    model: Runnable,
    config: Settings = default_settings,
    *,
    clerk: SceneClerk | None = None,
    tool_mode: bool = False,
    max_tool_rounds: int = 8,
    target_words: int | None = None,
    prev_tail: str = "",
    closeup_card: CloseupCard | None = None,
    scene_goal: str = "",
    locked_details: list[str] | None = None,
):
    async def render(state: WriterState) -> dict:
        prompt = build_writer_prompt(
            state["context"],
            state["events_text"],
            state["feedback"],
            include_tools=tool_mode,
            target_words=target_words,
            prev_tail=prev_tail,
            closeup_card=closeup_card,
            scene_goal=scene_goal,
            locked_details=locked_details,
        )
        messages = [SystemMessage(content=prompt)] if tool_mode else []
        return {"prompt": prompt, "messages": messages}

    async def agent(state: WriterState) -> dict:
        try:
            if tool_mode:
                response = await model.ainvoke(state["messages"])
            else:
                response = await model.ainvoke(state["prompt"])
        except Exception as exc:  # noqa: BLE001 - 模型故障由上层记录，不破坏账本
            return {"draft": None, "error": f"{type(exc).__name__}: {exc}"}

        tool_calls = _normalize_tool_calls(getattr(response, "tool_calls", None))
        if not tool_calls:
            tool_calls = _extract_text_tool_calls(
                _message_text(getattr(response, "content", ""))
            )
        if tool_calls:
            if not tool_mode:
                return {"draft": None, "error": "Writer 模型不支持工具调用但返回了 tool_calls"}
            if state["tool_rounds"] >= max_tool_rounds:
                return {
                    "messages": [response],
                    "pending_tool_calls": [],
                    "draft": None,
                    "error": f"Writer 工具调用轮次超限（>{max_tool_rounds}）",
                }
            return {
                "messages": [response],
                "pending_tool_calls": tool_calls,
                "tool_rounds": state["tool_rounds"] + 1,
                "draft": None,
                "error": None,
            }

        try:
            draft = _parse_scene_draft(response)
        except Exception as exc:  # noqa: BLE001 - 输出格式错误由 Writer 错误通道返回
            return {
                "messages": [response] if tool_mode else [],
                "pending_tool_calls": [],
                "draft": None,
                "error": f"Writer 输出无法解析为 SceneDraft: {type(exc).__name__}: {exc}",
            }
        return {
            "messages": [response] if tool_mode else [],
            "pending_tool_calls": [],
            "draft": draft,
            "error": None,
        }

    async def run_tools(state: WriterState) -> dict:
        assert clerk is not None
        tool_messages: list[BaseMessage] = []
        text_lines: list[str] = []
        text_fallback = any(
            call.get("_text_fallback") for call in state["pending_tool_calls"]
        )
        for call in state["pending_tool_calls"]:
            try:
                result = clerk.execute(call["name"], call["args"])
            except Exception as exc:  # noqa: BLE001 - 工具异常必须反馈给 Writer 而不是崩溃
                result = {
                    "accepted": False,
                    "status": "rejected",
                    "reason": f"场记工具异常: {type(exc).__name__}: {exc}",
                }
            if text_fallback:
                text_lines.append(
                    f"- {call['name']} {json.dumps(call.get('args', {}), ensure_ascii=False, default=str)}"
                    f" -> {json.dumps(result, ensure_ascii=False, default=str)}"
                )
            else:
                tool_messages.append(
                    ToolMessage(
                        content=json.dumps(result, ensure_ascii=False, default=str),
                        tool_call_id=call["id"],
                        name=call["name"],
                    )
                )
        if text_fallback:
            return {
                "messages": [
                    HumanMessage(content="场记工具返回：\n" + "\n".join(text_lines))
                ],
                "pending_tool_calls": [],
            }
        return {"messages": tool_messages, "pending_tool_calls": []}

    async def finalize(state: WriterState) -> dict:
        draft = state["draft"]
        if draft is None:
            return {}
        if isinstance(draft, SceneDraft):
            return {"draft": draft.model_copy(deep=True)}
        return {"draft": SceneDraft.model_validate(draft)}

    def route_after_agent(state: WriterState) -> str:
        if state.get("error"):
            return "finalize"
        if state.get("pending_tool_calls"):
            return "run_tools"
        return "finalize"

    builder = StateGraph(WriterState)
    builder.add_node("render", render)
    builder.add_node("agent", agent)
    builder.add_node("run_tools", run_tools)
    builder.add_node("finalize", finalize)
    builder.set_entry_point("render")
    builder.add_edge("render", "agent")
    builder.add_conditional_edges(
        "agent",
        route_after_agent,
        {"run_tools": "run_tools", "finalize": "finalize"},
    )
    builder.add_edge("run_tools", "agent")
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
    clerk: SceneClerk | None = None,
    rulebook: RuleBook | None = None,
    ledger=None,
    run_id: str = "",
    chapter_no: int = 0,
    active_tags: list[str] | tuple[str, ...] = (),
    tick: int = 0,
    max_tool_rounds: int = 8,
    plugin: StoryPlugin | None = None,
    target_words: int | None = None,
    prev_tail: str = "",
    closeup_card: CloseupCard | None = None,
    scene_goal: str = "",
    locked_details: list[str] | None = None,
) -> SceneDraft:
    from engine.context import describe_event

    if model is None:
        model = build_model(config)
    if clerk is None:
        clerk = SceneClerk(
            world,
            rulebook or (plugin.rulebook if plugin is not None else RuleBook()),
            ledger=ledger,
            run_id=run_id,
            chapter_no=chapter_no,
            active_tags=active_tags,
            tick=tick,
        )

    tools = clerk.as_langchain_tools()
    tool_mode = callable(getattr(model, "bind_tools", None))
    bound_model: Runnable = model
    if tool_mode:
        try:
            bound_model = model.bind_tools(tools)
        except (AttributeError, NotImplementedError):
            tool_mode = False

    events_text = "\n".join(
        # viewer_id 留空：Writer/读者只能看到客观事件，不能看到角色私有 rationale。
        f"- [t={event.world_time}] {describe_event(event, world, '', plugin=plugin)}"
        for event in events
    ) or "- 无可用事件"
    graph = build_writer_graph(
        bound_model,
        config,
        clerk=clerk,
        tool_mode=tool_mode,
        max_tool_rounds=max_tool_rounds,
        target_words=target_words,
        prev_tail=prev_tail,
        closeup_card=closeup_card,
        scene_goal=scene_goal,
        locked_details=locked_details,
    )
    result = await graph.ainvoke(
        {
            "context": context,
            "events_text": events_text,
            "feedback": feedback,
            "prompt": "",
            "messages": [],
            "pending_tool_calls": [],
            "tool_rounds": 0,
            "draft": None,
            "error": None,
        }
    )
    draft = result["draft"]
    if draft is None:
        raise RuntimeError(result["error"] or "Writer 未产出场景")
    return draft
