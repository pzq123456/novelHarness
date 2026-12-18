"""落霞谷固定脚本（零 LLM）：两条分支共用同一套基础序列。

tick 0  春播争田：阿禾先占田，石伯再争被拒
tick 1  播种：阿禾播下四粒灵谷种，石伯查看灵田
tick 2  旱灾（story_graph.yaml 的 drought storylet 触发）后抉择：
        - 合作分支 fixed_script()：石伯先引水，阿禾顺势提出合力灌溉
        - 独吞分支 hoard_script()：阿禾独占泉眼，石伯按兵不动
tick 3  灌溉 / 取水被拒 → 秋收结算（plugin.on_settle @ tick 3）

``fixed_script()`` 直接给 ``run_simulation(scenario, fixed_script())`` 使用；
``scripted_decider(script)`` 把同一份脚本包装成 ``run_story`` 的离线 decider，
从而让 ``story_graph.yaml`` 的旱灾 storylet 也能参与零 LLM 试跑。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from engine.runner import ScheduledAction
from engine.schemas import ActionProposal, CharacterContext


def _proposal(
    index: str,
    actor_id: str,
    action_type: str,
    *,
    target_id: str | None = None,
    amount: int | None = None,
    rationale: str = "",
) -> ActionProposal:
    return ActionProposal(
        id=index,
        actor_id=actor_id,
        action_type=action_type,  # type: ignore[arg-type]
        target_id=target_id,
        amount=amount,
        rationale=rationale,
    )


def _base_script() -> dict[int, list[ScheduledAction]]:
    return {
        0: [
            ScheduledAction(
                _proposal("h_000", "a_he", "claim_field", rationale="先下手为强，占下灵田")
            ),
            ScheduledAction(
                _proposal("h_001", "shi_bo", "claim_field", rationale="祖上传下的田，不能让人")
            ),
        ],
        1: [
            ScheduledAction(
                _proposal(
                    "h_002",
                    "a_he",
                    "sow",
                    amount=4,
                    rationale="趁墒情好，把四粒种子都播下去",
                )
            ),
            ScheduledAction(
                _proposal("h_003", "shi_bo", "observe", target_id="fertile_field", rationale="看看她到底种了什么")
            ),
        ],
        2: [
            ScheduledAction(
                _proposal("h_004", "a_he", "talk", target_id="shi_bo", rationale="见石伯先引水，干脆说开：合力灌溉，秋后平分")
            ),
            ScheduledAction(
                _proposal("h_005", "shi_bo", "irrigate", amount=1, rationale="旱情当前，先帮着引水")
            ),
        ],
        3: [
            ScheduledAction(
                _proposal("h_006", "a_he", "irrigate", amount=1, rationale="再浇一遍，保住禾苗")
            ),
            ScheduledAction(
                _proposal("h_007", "shi_bo", "wait", rationale="等秋后结算")
            ),
        ],
    }


def fixed_script() -> dict[int, list[ScheduledAction]]:
    """合作分支：旱灾后两家合力引水，秋后平分收成。"""
    return _base_script()


def hoard_script() -> dict[int, list[ScheduledAction]]:
    """独吞分支：阿禾独占泉眼，石伯取水被拒，收成全归阿禾。"""
    script = _base_script()
    script[2] = [
        ScheduledAction(
            _proposal("h_104", "a_he", "claim_spring", rationale="水只够浇一遍田，先占住泉眼")
        ),
        ScheduledAction(
            _proposal("h_105", "shi_bo", "wait", rationale="旱情当前，且看阿禾如何动作")
        ),
    ]
    script[3] = [
        ScheduledAction(
            _proposal("h_106", "a_he", "irrigate", amount=1, rationale="独力浇田，收成全归自己")
        ),
        ScheduledAction(
            _proposal("h_107", "shi_bo", "irrigate", amount=1, rationale="我也得引水救苗")
        ),
    ]
    return script


def scripted_decider(
    script: dict[int, list[ScheduledAction]],
) -> Callable[[CharacterContext], Awaitable[ActionProposal]]:
    """把固定脚本包装成 run_story 的离线 decider（不调用任何 LLM）。"""

    async def decide(context: CharacterContext) -> ActionProposal:
        for entry in script.get(context.tick, []):
            proposal = entry.proposal
            if proposal.actor_id == context.character.id:
                return proposal.model_copy(update={"id": context.proposal_id})
        return ActionProposal(
            id=context.proposal_id,
            actor_id=context.character.id,
            action_type="wait",
            rationale="按兵不动",
        )

    return decide
