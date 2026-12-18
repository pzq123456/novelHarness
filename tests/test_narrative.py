from agents.director import build_plot_seed, detect_tensions, direct
from domain.events import make_event
from domain.schemas import NarrativeContext, SceneDraft
from narrative.critic import check_deterministic_facts
from narrative.selector import build_narrative_context, select_events
from scenarios.qingyun_market.scenario import load_scenario
from simulation.runner import fixed_script, run_simulation
from world.reducer import apply_event


def _post_auction():
    scenario = load_scenario()
    return run_simulation(scenario, fixed_script())


def test_director_detects_tensions_and_activates_distinct_characters():
    result = _post_auction()
    tensions = detect_tensions(result.world, result.views, result.events)
    assert any(t.kind == "same_item" for t in tensions)
    direction = direct(result.world, result.views, result.events, chapter_no=3, tick=5)
    assert 1 <= len(direction.actor_ids) <= 3
    assert direction.scene_goal
    assert direction.plot_seed == "appraisal"


def test_plot_seed_is_an_event_not_an_agent_action():
    scenario = load_scenario()
    world = apply_event(
        scenario.world,
        make_event(
            "AuctionSettled",
            sequence_id=0,
            world_time=2,
            payload={
                "item_id": "foundation_pill",
                "winner_id": "lin_yuan",
                "seller_id": "market_vendor",
                "price": 180,
            },
        ),
    )
    seed = build_plot_seed(
        "appraisal", world, tick=3, sequence_id=1, causation_id="evt_000000"
    )
    assert seed is not None
    assert seed.event_type == "AppraisalResult"
    assert seed.payload["public_belief"] == "验货结果：丹药来源存疑"


def test_selector_separates_public_facts_from_secrets():
    result = _post_auction()
    context = build_narrative_context(
        result.events,
        result.world,
        result.views,
        chapter_no=2,
        tick_start=0,
        tick_end=4,
        scene_goal="疑云扩散",
    )
    assert any("归属 lin_yuan" in fact for fact in context.facts_to_preserve)
    assert any("卖家身份可疑" in secret for secret in context.secrets_to_hide)

    with_reveal = result.events + [
        make_event(
            "SecretRevealed",
            sequence_id=100,
            world_time=10,
            actor_id="su_yue",
            location_id="qingyun_market",
            payload={"text": "卖家与李天明暗中往来", "public_belief": "卖家与李天明有勾连"},
        )
    ]
    later = build_narrative_context(
        with_reveal,
        result.world,
        result.views,
        chapter_no=5,
        tick_start=0,
        tick_end=10,
        scene_goal="摊牌",
    )
    assert not any("卖家与李天明有勾连" in s for s in later.secrets_to_hide)


def test_critic_detects_secret_leak_and_wrong_ownership():
    result = _post_auction()
    context = NarrativeContext(
        chapter_no=2,
        world_time_start=0,
        world_time_end=4,
        required_events=[],
        relevant_characters=["lin_yuan", "li_tianming", "su_yue"],
        facts_to_preserve=["筑基丹 归属 lin_yuan（sold）", "林渊 灵石 20"],
        secrets_to_hide=["苏月 私下相信：卖家身份可疑"],
        scene_goal="疑云扩散",
    )
    draft = SceneDraft(
        title="错漏",
        text="李天明拍得筑基丹。苏月低声说：卖家身份可疑。",
    )
    violations = check_deterministic_facts(draft.text, context, result.world)
    assert any("提前泄露" in v for v in violations)
    assert any("归属写错" in v for v in violations)


def test_select_events_respects_time_range_and_importance():
    result = _post_auction()
    selected = select_events(result.events, 0, 1, min_importance=2)
    assert all(0 <= e.world_time <= 1 for e in selected)
    assert [e.sequence_id for e in selected] == sorted(e.sequence_id for e in selected)
