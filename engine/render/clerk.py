"""只读场记工具（Writer 的三个查询/固化工具）。

场记**绝不修改世界状态**：状态变化只能由角色行动产生事件、经校验后落账。
- get_entity_state(entity_id)：查询实体当前客观状态（只读）
- check_world_rule(tag)：查询当前场景已激活的只读世界规则
- lock_scene_detail(location_id, detail_text)：固化地点具象陈设，写入独立
  scene_details 表（纯叙事细节，不参与事件重放、不污染实体状态）
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from engine.rules import RuleBook
from engine.state import WorldState


class GetEntityStateArgs(BaseModel):
    entity_id: str = Field(description="要查询的实体 id（角色/物品/地点/势力）")


class CheckWorldRuleArgs(BaseModel):
    tag: str = Field(default="", description="要查询的规则标签或规则 id；留空查询全部已激活规则")


class LockSceneDetailArgs(BaseModel):
    location_id: str = Field(description="地点实体 id")
    detail_text: str = Field(description="要永久固化的具象环境细节")


def _json_text(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)


class SceneClerk:
    def __init__(
        self,
        world: WorldState,
        rulebook: RuleBook | None = None,
        *,
        ledger=None,
        run_id: str = "",
        chapter_no: int = 0,
        active_tags: Iterable[str] = (),
        tick: int = 0,
    ) -> None:
        self.world = world
        self.rulebook = rulebook or RuleBook()
        self.ledger = ledger
        self.run_id = run_id
        self.chapter_no = chapter_no
        self.active_tags = [str(tag) for tag in active_tags]
        self.tick = tick
        self.tool_log: list[dict[str, Any]] = []
        # 已固化细节：有账本时以账本为准，否则退化为内存态（离线测试）。
        self.locked_details: dict[str, list[str]] = {}
        if ledger is not None and run_id:
            for row in ledger.scene_details(run_id):
                self.locked_details.setdefault(row["location_id"], []).append(
                    row["detail_text"]
                )

    # --- logging ---

    def _record(self, tool: str, args: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        self.tool_log.append(
            {
                "tool": tool,
                "args": args,
                "result": result,
                "accepted": bool(result.get("accepted", result.get("ok", False))),
            }
        )
        return result

    # --- tools ---

    def get_entity_state(self, entity_id: str) -> dict[str, Any]:
        for entity_type, pool in (
            ("character", self.world.characters),
            ("item", self.world.items),
            ("location", self.world.locations),
            ("faction", self.world.factions),
        ):
            entity = pool.get(entity_id)
            if entity is not None:
                return self._record(
                    "get_entity_state",
                    {"entity_id": entity_id},
                    {
                        "ok": True,
                        "status": "ok",
                        "entity_id": entity_id,
                        "entity_type": entity_type,
                        "world_time": self.world.world_time,
                        "state": entity.model_dump(mode="json"),
                        "locked_details": list(self.locked_details.get(entity_id, [])),
                    },
                )
        return self._record(
            "get_entity_state",
            {"entity_id": entity_id},
            {
                "ok": False,
                "status": "not_found",
                "error": f"未知实体: {entity_id}",
            },
        )

    def check_world_rule(self, tag: str = "") -> dict[str, Any]:
        rules = self.rulebook.query(tag, self.active_tags)
        result = {
            "ok": True,
            "status": "ok",
            "tag": tag,
            "active_tags": list(self.active_tags),
            "rules": [rule.model_dump(mode="json") for rule in rules],
            "text": "\n".join(rule.render() for rule in rules),
        }
        return self._record("check_world_rule", {"tag": tag}, result)

    def lock_scene_detail(self, location_id: str, detail_text: str) -> dict[str, Any]:
        args = {"location_id": location_id, "detail_text": detail_text}
        if location_id not in self.world.locations:
            return self._record(
                "lock_scene_detail",
                args,
                {
                    "accepted": False,
                    "status": "rejected",
                    "reason": f"未知地点实体: {location_id}",
                },
            )
        detail = detail_text.strip()
        if not detail:
            return self._record(
                "lock_scene_detail",
                args,
                {
                    "accepted": False,
                    "status": "rejected",
                    "reason": "detail_text 不能为空",
                },
            )
        details = self.locked_details.setdefault(location_id, [])
        already = detail in details
        if not already:
            details.append(detail)
            if self.ledger is not None and self.run_id:
                self.ledger.add_scene_detail(
                    self.run_id, location_id, detail, self.chapter_no
                )
        return self._record(
            "lock_scene_detail",
            args,
            {
                "accepted": True,
                "status": "accepted",
                "location_id": location_id,
                "detail_text": detail,
                "already_locked": already,
            },
        )

    def execute(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(args or {})
        if name == "get_entity_state":
            return self.get_entity_state(str(payload.get("entity_id", "")))
        if name == "check_world_rule":
            return self.check_world_rule(str(payload.get("tag", "")))
        if name == "lock_scene_detail":
            return self.lock_scene_detail(
                str(payload.get("location_id", "")),
                str(payload.get("detail_text", "")),
            )
        return self._record(
            name,
            payload,
            {
                "accepted": False,
                "status": "rejected",
                "reason": f"未知场记工具: {name}",
            },
        )

    # --- LangChain structured tool adapters ---

    async def _tool_get_entity_state(self, entity_id: str) -> str:
        return _json_text(self.get_entity_state(entity_id))

    async def _tool_check_world_rule(self, tag: str = "") -> str:
        return _json_text(self.check_world_rule(tag))

    async def _tool_lock_scene_detail(self, location_id: str, detail_text: str) -> str:
        return _json_text(self.lock_scene_detail(location_id, detail_text))

    def as_langchain_tools(self) -> list[StructuredTool]:
        return [
            StructuredTool.from_function(
                coroutine=self._tool_get_entity_state,
                name="get_entity_state",
                description="查询实体（角色/物品/地点/势力）的当前客观状态与已锁定细节（只读）。",
                args_schema=GetEntityStateArgs,
            ),
            StructuredTool.from_function(
                coroutine=self._tool_check_world_rule,
                name="check_world_rule",
                description="查询当前场景已激活的世界硬约束与数值锚点，防止常识惯性穿帮。",
                args_schema=CheckWorldRuleArgs,
            ),
            StructuredTool.from_function(
                coroutine=self._tool_lock_scene_detail,
                name="lock_scene_detail",
                description="首次描写某地点的具象陈设时，把它永久固化，避免后续章节矛盾（只固化陈设，不改变世界状态）。",
                args_schema=LockSceneDetailArgs,
            ),
        ]
