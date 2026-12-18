"""单次真实模型冒烟测试：只让林渊决策一次，验证配置与结构化输出。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.character import decide
from agents.models import build_structured_model
from app.config import settings
from scenarios.qingyun_market.scenario import load_scenario
from simulation.context import build_character_context


async def main() -> None:
    if not settings.has_model_credentials:
        raise SystemExit("未配置模型 API key（DEEPSEEK_API_KEY / NOVEL_API_KEY）")

    scenario = load_scenario()
    context = build_character_context(
        scenario.world,
        "lin_yuan",
        scenario.views,
        [],
        tick=0,
        proposal_id="smoke_001",
    )
    proposal = await decide(
        context,
        model=build_structured_model(settings),
        config=settings,
    )
    print(proposal.model_dump_json(ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
