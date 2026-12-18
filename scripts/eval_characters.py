"""角色一致性评估：固定情境 × 三名角色，检查决策是否符合信息与能力边界。

需要真实模型凭据；这是人工复核辅助工具，不进 pytest（避免网络依赖）。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.character import decide
from agents.models import build_structured_model
from app.config import settings
from domain.events import make_event
from scenarios.qingyun_market.scenario import load_scenario
from simulation.context import build_character_context
from world.reducer import apply_event


def _opening_world():
    scenario = load_scenario()
    world = scenario.world.copy()
    event = make_event(
        "AuctionAnnounced",
        sequence_id=0,
        world_time=0,
        target_id="foundation_pill",
        location_id="qingyun_market",
        payload={"item_id": "foundation_pill", "starting_price": 100},
    )
    return scenario, apply_event(world, event), [event]


async def main() -> None:
    if not settings.has_model_credentials:
        raise SystemExit("未配置模型 API key")

    scenario, world, events = _opening_world()
    model = build_structured_model(settings)
    for character_id in ("lin_yuan", "su_yue", "li_tianming"):
        context = build_character_context(
            world,
            character_id,
            scenario.views,
            events,
            tick=0,
            proposal_id=f"eval_{character_id}",
        )
        proposal = await decide(context, model=model, config=settings)
        assert proposal.action_type in context.available_actions, proposal
        assert proposal.actor_id == character_id
        assert proposal.amount is None or proposal.amount <= context.character.spirit_stones
        print(f"{context.character.name}: {proposal.model_dump_json(ensure_ascii=False)}")


if __name__ == "__main__":
    asyncio.run(main())
