"""世界模拟内核：当前客观状态。不依赖任何 Agent 框架。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from domain.schemas import Character, CharacterView, Item, Location


class WorldState(BaseModel):
    """某一时刻的世界客观事实。CharacterView 不在此处，认知由感知层投影。"""

    world_time: int = 0
    next_sequence_id: int = 0
    characters: dict[str, Character] = Field(default_factory=dict)
    items: dict[str, Item] = Field(default_factory=dict)
    locations: dict[str, Location] = Field(default_factory=dict)

    def copy(self) -> WorldState:
        return self.model_copy(deep=True)


def empty_world() -> WorldState:
    return WorldState()


def empty_views(world: WorldState) -> dict[str, CharacterView]:
    return {cid: CharacterView(character_id=cid) for cid in world.characters}
