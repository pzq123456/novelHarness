from domain.events import make_event
from scenarios.qingyun_market.scenario import load_scenario
from world.perception import project_event
from world.reducer import apply_event


def test_witnesses_experience_event_and_audience_only_knows_it():
    scenario = load_scenario()
    world = scenario.world
    views = scenario.views

    observation = make_event(
        "ObservationMade",
        sequence_id=0,
        world_time=0,
        actor_id="su_yue",
        target_id="foundation_pill",
        location_id="qingyun_market",
        payload={"observed_id": "foundation_pill", "belief": "卖家身份可疑"},
    )
    world = apply_event(world, observation)
    views = project_event(observation, world, views)

    assert observation.event_id in views["su_yue"].experienced_event_ids
    assert observation.event_id in views["lin_yuan"].experienced_event_ids
    assert "卖家身份可疑" in views["su_yue"].beliefs
    assert "卖家身份可疑" not in views["lin_yuan"].beliefs

    dialogue = make_event(
        "DialogueSpoken",
        sequence_id=1,
        world_time=0,
        actor_id="su_yue",
        target_id="li_tianming",
        location_id="qingyun_market",
        payload={"audience": ["lin_yuan"], "text": "你可知卖家底细？"},
    )
    views = project_event(dialogue, world, views)
    assert dialogue.event_id in views["lin_yuan"].known_event_ids
