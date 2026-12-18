import pytest

from domain.schemas import ActionProposal
from scenarios.qingyun_market.scenario import load_scenario
from simulation.runner import run_llm_simulation
from world.ledger import EventLedger
from world.reducer import replay_events


def _decider(context):
    async def decide():
        cid = context.character.id
        if cid == "lin_yuan":
            amount = 120 + 60 * context.tick
            return ActionProposal(
                id=context.proposal_id,
                actor_id=cid,
                action_type="bid",
                target_id="foundation_pill",
                amount=amount,
                rationale="谨慎加价",
            )
        if cid == "li_tianming":
            if context.tick == 1:
                raise RuntimeError("API timeout")
            return ActionProposal(
                id=context.proposal_id,
                actor_id=cid,
                action_type="bid",
                target_id="foundation_pill",
                amount=150,
                rationale="抬价压制",
            )
        return ActionProposal(
            id=context.proposal_id,
            actor_id=cid,
            action_type="bid",
            target_id="foundation_pill",
            amount=300,
            rationale="超出预算的试探",
        )
    return decide()


@pytest.mark.asyncio
async def test_llm_run_preserves_ledger_invariants_and_traces(tmp_path):
    scenario = load_scenario()
    with EventLedger(tmp_path / "llm.db") as ledger:
        result = await run_llm_simulation(
            scenario,
            decider=_decider,
            ledger=ledger,
            run_id="run_llm_test",
        )
        stored = ledger.events("run_llm_test")

        # 账本可完整重放，且与最后一个 Tick 的快照一致。
        snapshot = ledger.load_snapshot("run_llm_test", 4)
        assert snapshot is not None
        assert replay_events(scenario.world, stored).model_dump_json() == snapshot.model_dump_json()

        # 失败与非法行动都入账，但不改变世界。
        failures = [e for e in stored if e.event_type == "ModelCallFailed"]
        assert len(failures) == 1
        assert failures[0].actor_id == "li_tianming"
        assert not any(
            e.event_type == "BidPlaced" and e.actor_id == "su_yue" for e in stored
        )
        assert result.world.items["foundation_pill"].owner_id == "lin_yuan"
        assert result.world.characters["lin_yuan"].spirit_stones == 20

        # 决策留痕可复查：每个行动都有 context snapshot 与校验结果。
        traces = ledger.load_decision_traces("run_llm_test")
        assert len(traces) == len(result.traces) == 14  # 15 次决策 - 1 次模型失败
        assert all(t.validation_result in ("accepted", "rejected") for t in traces)
        sample = traces[0]
        restored = ledger.load_context_snapshot(sample.context_snapshot_id)
        assert restored is not None
        assert restored.character.id == sample.character_id
        assert restored.proposal_id == sample.proposal_id


class _FakeGraph:
    def __init__(self):
        self.prompts: list[str] = []

    async def ainvoke(self, prompt, **_kwargs):
        self.prompts.append(prompt)
        return ActionProposal(actor_id="model_guess", action_type="wait", rationale="观望")


@pytest.mark.asyncio
async def test_each_character_calls_the_graph_independently(tmp_path):
    scenario = load_scenario()
    fake = _FakeGraph()
    result = await run_llm_simulation(
        scenario,
        model=fake,
        max_ticks=2,
        decider=None,
        run_id="run_fake_graph",
    )
    # 2 ticks × 3 characters，每个角色拿到自己的上下文。
    assert len(fake.prompts) == 6
    for name in ("林渊", "苏月", "李天明"):
        assert sum(f"你扮演 {name}" in prompt for prompt in fake.prompts) == 2
    assert len(result.traces) == 6
