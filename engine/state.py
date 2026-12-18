"""世界模拟内核：当前客观状态。不依赖任何 Agent 框架。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from engine.schemas import Character, CharacterView, Faction, Item, Location


class WorldState(BaseModel):
    """某一时刻的世界客观事实。CharacterView 不在此处，认知由感知层投影。"""

    world_time: int = 0
    next_sequence_id: int = 0
    characters: dict[str, Character] = Field(default_factory=dict)
    items: dict[str, Item] = Field(default_factory=dict)
    locations: dict[str, Location] = Field(default_factory=dict)
    factions: dict[str, Faction] = Field(default_factory=dict)
    # 通用世界级扩展状态（题材机制状态等）：引擎只负责随世界状态一起持久化/深拷贝/
    # 重放，不解释其语义；由插件在 apply_event 里读写。
    extras: dict[str, Any] = Field(default_factory=dict)

    def copy(self) -> WorldState:
        return self.model_copy(deep=True)


def empty_world() -> WorldState:
    return WorldState()


def empty_views(world: WorldState) -> dict[str, CharacterView]:
    return {cid: CharacterView(character_id=cid) for cid in world.characters}
