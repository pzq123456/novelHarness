import pytest

from domain.schemas import ActionProposal
from scenarios.qingyun_market.scenario import load_scenario
from world.reducer import apply_event
from world.validator import arbitrate_actions, validate_action, validate_settlement


@pytest.fixture
def world():
    return load_scenario().world


def proposal(actor, action_type, *, target=None, amount=None):
    return ActionProposal(
        id="t", actor_id=actor, action_type=action_type, target_id=target, amount=amount
    )


def test_valid_bid_is_accepted(world):
    result = validate_action(proposal("lin_yuan", "bid", target="foundation_pill", amount=120), world)
    assert result.accepted
    assert result.resolved_price == 120


def test_bid_below_starting_price_is_rejected(world):
    result = validate_action(proposal("lin_yuan", "bid", target="foundation_pill", amount=90), world)
    assert not result.accepted
    assert "起拍价" in result.reason


def test_bid_with_insufficient_stones_is_rejected(world):
    world.items["foundation_pill"].highest_bid = 150
    world.items["foundation_pill"].highest_bidder_id = "li_tianming"
    result = validate_action(proposal("lin_yuan", "bid", target="foundation_pill", amount=220), world)
    assert not result.accepted
    assert "灵石不足" in result.reason


def test_sequential_bids_resolve_collision(world):
    from domain.events import event_for_action

    first = validate_action(proposal("lin_yuan", "bid", target="foundation_pill", amount=120), world)
    assert first.accepted
    world = apply_event(
        world,
        event_for_action(
            proposal("lin_yuan", "bid", target="foundation_pill", amount=120),
            first,
            sequence_id=world.next_sequence_id,
            world_time=world.world_time,
        ),
    )

    second = validate_action(proposal("li_tianming", "bid", target="foundation_pill", amount=150), world)
    assert second.accepted
    world = apply_event(
        world,
        event_for_action(
            proposal("li_tianming", "bid", target="foundation_pill", amount=150),
            second,
            sequence_id=world.next_sequence_id,
            world_time=world.world_time,
        ),
    )

    third = validate_action(proposal("lin_yuan", "bid", target="foundation_pill", amount=180), world)
    assert third.accepted

    world = apply_event(
        world,
        event_for_action(
            proposal("lin_yuan", "bid", target="foundation_pill", amount=180),
            third,
            sequence_id=world.next_sequence_id,
            world_time=world.world_time,
        ),
    )
    fourth = validate_action(proposal("li_tianming", "bid", target="foundation_pill", amount=200), world)
    assert not fourth.accepted
    assert "灵石不足" in fourth.reason


def test_buy_rules(world):
    ok = validate_action(proposal("su_yue", "buy", target="spirit_herb", amount=20), world)
    assert ok.accepted
    assert ok.resolved_price == 20

    wrong_price = validate_action(proposal("su_yue", "buy", target="spirit_herb", amount=19), world)
    assert not wrong_price.accepted

    own_item = validate_action(proposal("market_vendor", "buy", target="spirit_herb"), world)
    assert not own_item.accepted  # 卖家不是角色，也会被 unknown actor 拦下

    auction_item = validate_action(proposal("lin_yuan", "buy", target="foundation_pill"), world)
    assert not auction_item.accepted


def test_observe_talk_leave_wait(world):
    assert validate_action(proposal("su_yue", "observe", target="foundation_pill"), world).accepted
    assert validate_action(proposal("su_yue", "talk", target="lin_yuan"), world).accepted
    assert validate_action(proposal("su_yue", "leave", target="cloud_inn"), world).accepted
    assert validate_action(proposal("su_yue", "wait"), world).accepted
    assert not validate_action(proposal("su_yue", "observe", target="cloud_inn"), world).accepted


def test_arbitrate_actions_respects_order(world):
    proposals = [
        proposal("lin_yuan", "wait"),
        proposal("li_tianming", "wait"),
        proposal("su_yue", "wait"),
    ]
    ordered = arbitrate_actions(proposals, ["su_yue", "lin_yuan"])
    assert [p.actor_id for p in ordered] == ["su_yue", "lin_yuan", "li_tianming"]


def test_validate_settlement(world):
    world.items["foundation_pill"].highest_bid = 120
    world.items["foundation_pill"].highest_bidder_id = "lin_yuan"
    result = validate_settlement(world, "foundation_pill")
    assert result.accepted
    assert result.resolved_price == 120
