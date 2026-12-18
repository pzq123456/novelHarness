"""命令行入口：默认跑固定脚本；--llm 跑 LangGraph 驱动的角色模拟。"""

from __future__ import annotations

import argparse
import asyncio

from rich.console import Console
from rich.table import Table

from app.config import settings
from scenarios.qingyun_market.scenario import load_scenario
from simulation.runner import fixed_script, run_llm_simulation, run_simulation
from world.ledger import EventLedger


def _print_result(result, console: Console) -> None:
    table = Table(title="事件账本")
    table.add_column("seq")
    table.add_column("time")
    table.add_column("type")
    table.add_column("actor")
    table.add_column("payload")
    for event in result.events:
        table.add_row(
            str(event.sequence_id),
            str(event.world_time),
            event.event_type,
            event.actor_id or "-",
            str({k: v for k, v in event.payload.items() if k not in ("proposal_id", "errors")})[:56],
        )
    console.print(table)

    pill = result.world.items["foundation_pill"]
    console.print(
        f"[bold]结果[/bold]: {pill.name} 归属 {pill.owner_id}（{pill.status}）；"
        f"林渊灵石 {result.world.characters['lin_yuan'].spirit_stones}；"
        f"事件数 {len(result.events)}；决策留痕 {len(result.traces)}"
    )


def _run_fixed(console: Console) -> None:
    scenario = load_scenario()
    with EventLedger(settings.db_path) as ledger:
        result = run_simulation(
            scenario,
            fixed_script(),
            max_ticks=settings.max_ticks,
            ledger=ledger,
            run_id=settings.run_id,
        )
    console.print(f"[bold]场景[/bold]: {scenario.name} (固定脚本)  seed={scenario.seed}")
    _print_result(result, console)


async def _run_llm(console: Console, max_ticks: int, run_id: str) -> None:
    scenario = load_scenario()
    with EventLedger(settings.db_path) as ledger:
        result = await run_llm_simulation(
            scenario,
            max_ticks=max_ticks,
            ledger=ledger,
            run_id=run_id,
            config=settings,
        )
    console.print(
        f"[bold]场景[/bold]: {scenario.name} (LLM / {settings.model_name}) "
        f" seed={scenario.seed}"
    )
    _print_result(result, console)


def main() -> None:
    parser = argparse.ArgumentParser(description="青云坊市模拟")
    parser.add_argument("--llm", action="store_true", help="用 LangGraph Character Graph 驱动角色")
    parser.add_argument("--max-ticks", type=int, default=settings.max_ticks)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args()

    console = Console()
    if args.llm:
        if not settings.has_model_credentials:
            raise SystemExit("未配置模型 API key（DEEPSEEK_API_KEY / NOVEL_API_KEY）")
        run_id = args.run_id or "run_llm_001"
        asyncio.run(_run_llm(console, args.max_ticks, run_id))
    else:
        _run_fixed(console)


if __name__ == "__main__":
    main()
