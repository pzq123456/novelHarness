"""落霞谷开荒场景初始化：YAML → WorldState / CharacterView + 题材插件。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from engine.scenario import LoadedScenario
from engine.schemas import Character, Faction, Item, Location
from engine.state import WorldState, empty_views
from projects.homestead_demo.plugin import HomesteadPlugin

SCENARIO_DIR = Path(__file__).parent


def _index_by_id(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {record["id"]: record for record in records}


def load_scenario(
    directory: Path = SCENARIO_DIR,
    *,
    plugin: HomesteadPlugin | None = None,
) -> LoadedScenario:
    world_data = yaml.safe_load((directory / "world.yaml").read_text(encoding="utf-8"))
    character_data = yaml.safe_load((directory / "characters.yaml").read_text(encoding="utf-8"))

    world = WorldState(
        world_time=int(world_data.get("world_time", 0)),
        next_sequence_id=0,
        locations={
            loc["id"]: Location.model_validate(loc)
            for loc in _index_by_id(world_data.get("locations", [])).values()
        },
        items={
            item["id"]: Item.model_validate(item)
            for item in _index_by_id(world_data.get("items", [])).values()
        },
        characters={
            char["id"]: Character.model_validate(char)
            for char in _index_by_id(character_data).values()
        },
        factions={
            faction["id"]: Faction.model_validate(faction)
            for faction in world_data.get("factions", [])
        },
        extras=dict(world_data.get("extras") or {}),
    )
    return LoadedScenario(
        id=world_data["id"],
        name=world_data["name"],
        seed=int(world_data.get("seed", 0)),
        world=world,
        views=empty_views(world),
        tags=[str(tag) for tag in world_data.get("tags", [])],
        plugin=plugin if plugin is not None else HomesteadPlugin(),
    )
