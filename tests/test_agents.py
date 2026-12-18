import pytest

from agents.character import DecisionError, build_prompt, decide
from domain.schemas import ActionProposal
from scenarios.qingyun_market.scenario import load_scenario
from simulation.context import build_character_context
from simulation.runner import fixed_script, run_simulation


class FakeStructuredModel:
    def __init__(self, outputs):
        self.outputs = outputs
        self.prompts: list[str] = []

    async def ainvoke(self, prompt, **_kwargs):
        self.prompts.append(prompt)
        output = self.outputs[(len(self.prompts) - 1) % len(self.outputs)]
        if isinstance(output, Exception):
            raise output
        return output


def _lin_context():
    scenario = load_scenario()
    result = run_simulation(scenario, fixed_script())
    return build_character_context(
        result.world, "lin_yuan", result.views, result.events, tick=4, proposal_id="p_lin"
    )


@pytest.mark.asyncio
async def test_graph_returns_schema_valid_proposal_and_normalizes_identity():
    context = _lin_context()
    fake = FakeStructuredModel([
        ActionProposal(
            id="wrong_id",
            actor_id="wrong_actor",
            action_type="wait",
            rationale="再等等",
        )
    ])
    proposal = await decide(context, model=fake)
    assert isinstance(proposal, ActionProposal)
    assert proposal.actor_id == "lin_yuan"
    assert proposal.id == "p_lin"
    assert proposal.action_type == "wait"


@pytest.mark.asyncio
async def test_graph_accepts_dict_output_and_revalidates():
    fake = FakeStructuredModel([{"action_type": "observe", "target_id": "foundation_pill"}])
    proposal = await decide(_lin_context(), model=fake)
    assert isinstance(proposal, ActionProposal)
    assert proposal.actor_id == "lin_yuan"
    assert proposal.rationale


@pytest.mark.asyncio
async def test_model_failure_raises_without_producing_a_proposal():
    fake = FakeStructuredModel([RuntimeError("API offline")])
    with pytest.raises(DecisionError, match="API offline"):
        await decide(_lin_context(), model=fake)


def test_prompt_contains_only_authorized_information():
    context = _lin_context()
    prompt = build_prompt(context, "character-decision-v1")
    assert "林渊" in prompt
    assert "获得筑基丹" in prompt
    assert "谨慎" in prompt
    assert "本轮可用行动" in prompt
    assert "190" not in prompt
    assert "压制竞争者" not in prompt
    assert "卖家身份可疑" not in prompt
