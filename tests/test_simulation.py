from scenarios.qingyun_market.scenario import load_scenario
from simulation.runner import fixed_script, run_simulation
from world.ledger import EventLedger
from world.reducer import replay_events


def test_fixed_script_produces_traceable_auction_chain():
    scenario = load_scenario()
    result = run_simulation(scenario, fixed_script())

    assert len(result.events) == 11  # 公告 + 10 个行动/结算事件
    assert result.world.items["foundation_pill"].owner_id == "lin_yuan"
    assert result.world.items["foundation_pill"].status == "sold"
    assert result.world.characters["lin_yuan"].spirit_stones == 20
    assert result.world.characters["li_tianming"].spirit_stones == 190

    rejected = [e for e in result.events if e.event_type == "ActionRejected"]
    assert len(rejected) == 1
    assert rejected[0].actor_id == "li_tianming"

    settled = [e for e in result.events if e.event_type == "AuctionSettled"]
    assert len(settled) == 1
    assert settled[0].payload["winner_id"] == "lin_yuan"

    # 事件链因果可追溯：除首个公告外，每个事件都指向前一个事件。
    assert result.events[0].causation_id is None
    for previous, current in zip(result.events, result.events[1:]):
        assert current.causation_id == previous.event_id

    # 同一事件序列重放得到相同世界状态。
    replayed = replay_events(scenario.world, result.events)
    assert replayed.model_dump_json() == result.world.model_dump_json()


def test_ledger_persists_events_snapshots_and_views(tmp_path):
    scenario = load_scenario()
    db = tmp_path / "novel.db"
    with EventLedger(db) as ledger:
        result = run_simulation(scenario, fixed_script(), ledger=ledger, run_id="run_test")
        stored = ledger.events("run_test")
        assert [e.event_id for e in stored] == [e.event_id for e in result.events]

        snapshot = ledger.load_snapshot("run_test", 4)
        assert snapshot is not None
        assert replay_events(scenario.world, stored).model_dump_json() == snapshot.model_dump_json()

        views = ledger.load_views("run_test")
        assert views["su_yue"].experienced_event_ids
        assert views["su_yue"].beliefs == ["卖家身份可疑"]
