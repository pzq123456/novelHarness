from domain.events import make_event
from scenarios.qingyun_market.scenario import load_scenario
from world.reducer import apply_event, replay_dicts, replay_events


def test_apply_event_does_not_mutate_input():
    world = load_scenario().world
    before = world.model_dump_json()
    event = make_event(
        "BidPlaced",
        sequence_id=0,
        world_time=0,
        actor_id="lin_yuan",
        target_id="foundation_pill",
        payload={"item_id": "foundation_pill", "amount": 120},
    )
    updated = apply_event(world, event)
    assert world.model_dump_json() == before
    assert updated.items["foundation_pill"].highest_bid == 120
    assert updated.next_sequence_id == 1


def test_purchase_transfers_ownership_and_stones():
    world = load_scenario().world
    buyer_before = world.characters["su_yue"].spirit_stones
    event = make_event(
        "ItemPurchased",
        sequence_id=0,
        world_time=0,
        actor_id="su_yue",
        target_id="spirit_herb",
        payload={"item_id": "spirit_herb", "price": 20, "buyer_id": "su_yue", "seller_id": "market_vendor"},
    )
    updated = apply_event(world, event)
    assert updated.items["spirit_herb"].owner_id == "su_yue"
    assert updated.items["spirit_herb"].status == "sold"
    assert updated.characters["su_yue"].spirit_stones == buyer_before - 20


def test_settlement_pays_winner_and_marks_sold():
    world = load_scenario().world
    world.items["foundation_pill"].highest_bidder_id = "lin_yuan"
    world.items["foundation_pill"].highest_bid = 180
    event = make_event(
        "AuctionSettled",
        sequence_id=0,
        world_time=0,
        payload={
            "item_id": "foundation_pill",
            "winner_id": "lin_yuan",
            "seller_id": "market_vendor",
            "price": 180,
        },
    )
    updated = apply_event(world, event)
    assert updated.characters["lin_yuan"].spirit_stones == 20
    assert updated.items["foundation_pill"].owner_id == "lin_yuan"
    assert updated.items["foundation_pill"].status == "sold"


def test_replay_events_equals_sequential_application():
    scenario = load_scenario()
    events = [
        make_event(
            "BidPlaced",
            sequence_id=0,
            world_time=0,
            actor_id="lin_yuan",
            payload={"item_id": "foundation_pill", "amount": 120},
        ),
        make_event(
            "BidPlaced",
            sequence_id=1,
            world_time=1,
            actor_id="li_tianming",
            payload={"item_id": "foundation_pill", "amount": 150},
        ),
    ]
    expected = apply_event(apply_event(scenario.world, events[0]), events[1])
    assert replay_events(scenario.world, events).model_dump_json() == expected.model_dump_json()


def test_replay_from_serialized_records():
    scenario = load_scenario()
    event = make_event(
        "CharacterMoved",
        sequence_id=0,
        world_time=0,
        actor_id="su_yue",
        payload={"from_location_id": "qingyun_market", "to_location_id": "cloud_inn"},
    )
    record = event.model_dump(mode="json")
    updated = replay_dicts(scenario.world, [record])
    assert updated.characters["su_yue"].location_id == "cloud_inn"
