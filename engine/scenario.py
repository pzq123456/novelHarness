"""场景容器：世界初始状态 + 视角 + 标签 + 题材插件。

引擎只依赖这个通用容器，不依赖任何具体题材的加载逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.plugin import StoryPlugin
from engine.schemas import CharacterView
from engine.state import WorldState


@dataclass
class LoadedScenario:
    id: str
    name: str
    seed: int
    world: WorldState
    views: dict[str, CharacterView]
    tags: list[str] = field(default_factory=list)
    plugin: StoryPlugin = field(default_factory=StoryPlugin)
