import json

from scenarios.qingyun_market.scenario import load_scenario
from simulation.context import build_character_context
from simulation.runner import fixed_script, run_simulation


def _contexts():
    scenario = load_scenario()
    result = run_simulation(scenario, fixed_script())
    return {
        cid: build_character_context(
            result.world, cid, result.views, result.events, tick=4, proposal_id=f"p_{cid}"
        )
        for cid in ("lin_yuan", "su_yue", "li_tianming")
    }


def test_context_hides_other_characters_hidden_state():
    contexts = _contexts()
    lin_json = json.dumps(contexts["lin_yuan"].model_dump(mode="json"), ensure_ascii=False)

    assert "190" not in lin_json          # 李天明的隐藏资金
    assert "压制竞争者" not in lin_json    # 李天明的隐藏动机
    assert "调查丹药来源" not in lin_json  # 苏月的目标
    assert "卖家身份可疑" not in lin_json  # 苏月的未公开发现
    assert "灵石不足" not in lin_json      # 他人被拒行动的细节

    assert all("spirit_stones" not in c for c in contexts["lin_yuan"].visible_characters[0].model_dump())
    assert contexts["lin_yuan"].character.spirit_stones == 20  # 自己的资金可见


def test_context_shows_owner_beliefs_and_heard_facts():
    contexts = _contexts()
    assert contexts["su_yue"].beliefs == ["卖家身份可疑"]
    assert contexts["li_tianming"].current_goals == ["争夺筑基丹", "压制竞争者"]
    assert contexts["lin_yuan"].known_facts          # 苏月对话的听众获知了该事件
    assert contexts["su_yue"].recent_experiences


def test_experiences_come_only_from_own_view():
    scenario = load_scenario()
    result = run_simulation(scenario, fixed_script())
    for cid in ("lin_yuan", "su_yue", "li_tianming"):
        context = build_character_context(
            result.world, cid, result.views, result.events, tick=4, proposal_id=f"p_{cid}"
        )
        own_ids = set(result.views[cid].experienced_event_ids)
        assert {e.event_id for e in context.recent_experiences} <= own_ids
        assert all(e.event_id.startswith("evt_") for e in context.recent_experiences)


def test_context_is_deterministic():
    scenario = load_scenario()
    result = run_simulation(scenario, fixed_script())
    first = build_character_context(
        result.world, "lin_yuan", result.views, result.events, tick=4, proposal_id="p_same"
    )
    second = build_character_context(
        result.world, "lin_yuan", result.views, result.events, tick=4, proposal_id="p_same"
    )
    assert first.model_dump_json() == second.model_dump_json()


def test_available_actions_are_derived_from_local_world():
    scenario = load_scenario()
    context = build_character_context(
        scenario.world, "lin_yuan", scenario.views, [], tick=0, proposal_id="p0"
    )
    assert set(context.available_actions) == {"bid", "buy", "talk", "observe", "leave", "wait"}
