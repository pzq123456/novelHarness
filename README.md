# novelHarness · 小说生成 Harness

**技术基线**：Python 3.12+ · LangGraph · Pydantic v2 · 纯 Python 世界模拟 · SQLite 事件账本 · LangChain Chat Models。

**核心原则**：LangGraph 是智能工作流层，不是游戏引擎。Python 主循环掌握世界时间、角色激活顺序、事件提交、资源仲裁与状态更新；LangGraph 只在需要 LLM 推理时被调用，且只负责生成 `ActionProposal`。

## 依赖方向（不可反向）

```
domain/      纯 Pydantic 数据协议，不知道 LLM / DB / 框架的存在
   ↑
world/       世界模拟内核：Validator / Reducer / Perception / Ledger
   ↑
simulation/  总调度者：Context Builder / Tick 状态机 / 仲裁 / 结算
   ↑
agents/      LangGraph Character Decision Graph
narrative/   叙事生产（里程碑 4）
```

SQLite 的 World Ledger 是世界事实的权威来源；LangGraph Checkpointer 只负责工作流恢复，两者不能互相替代。

## 里程碑

| # | 内容 | 状态 |
|---|------|------|
| 1 | 无 LLM 的世界模拟：数据协议、Validator、Reducer、Event Ledger、固定脚本五 Tick | ✅ 已完成 |
| 2 | Character Context、Character Decision Graph、LLM 驱动五 Tick、Decision Trace | ✅ 已完成（27 项测试通过） |
| 3 | Director Graph、张力检测、拍卖种子、行动碰撞 | ⬜ 未开始 |
| 4 | 高光事件选择、NarrativeContext、Writer / Critic | ⬜ 未开始 |

## 里程碑 2 实现内容

- `simulation/context.py` — 确定性 Character Context Builder（不调用 LLM）
- `domain/schemas.py` — 新增 `CharacterSummary` / `ItemSummary` / `Experience` / `CharacterContext` / `DecisionTrace`
- `agents/models.py` — LangChain 模型初始化（模型名 / Base URL / 结构化输出模式来自配置）
- `agents/state.py` — Character Graph 状态协议
- `agents/character.py` — 三步 Graph：渲染提示词 → 结构化输出 → 身份归一化与 schema 复核
- `simulation/session.py` — 固定脚本与 LLM 决策共用的状态机（提交 / 仲裁 / 结算 / 留痕）
- `simulation/runner.py` — 新增 `run_llm_simulation()`；固定脚本路径完全保留
- `world/ledger.py` — 新增 `context_snapshots` / `decision_traces` 表及读写接口
- `domain/events.py` — 新增 `ModelCallFailed` 事件

### 信息边界（由测试保证）

`build_character_context()` 只投影角色自己的视角：

- 不含其他角色的灵石、隐藏目标与信念。
- 不含未公开的个人发现（苏月的"卖家身份可疑"只在她自己的 context 里）。
- 他人被拒行动的原因对旁观者脱敏，避免泄露资源细节。
- 公开信息照常提供：拍卖起拍价、当前最高价与最高出价者、他人关系值、可见物品。

### 容错

- 模型输出不符合 schema：`with_structured_output(ActionProposal)` + `finalize` 节点二次复核。
- 模型调用失败：只写 `ModelCallFailed` 事件，**不产生行动意图、不修改世界、不断裂因果链**。
- 非法行动：照旧由 Python Validator 拒绝并写入 `ActionRejected`，**不自动重试**；模型下一 Tick 才根据新状态调整。
- 身份伪造：Graph 强制用 context 里的 `character.id` 与 `proposal_id` 覆盖模型输出。

## 运行

```bash
uv sync
uv run pytest -q
uv run ruff check .

# 里程碑 1：固定脚本
uv run python main.py

# 里程碑 2：LLM 驱动（需要 .env 中的 DEEPSEEK_API_KEY）
uv run python main.py --llm --max-ticks 5 --run-id run_llm_001

# 单次模型冒烟 / 角色一致性评估
uv run python scripts/smoke_llm.py
uv run python scripts/eval_characters.py
```

配置通过 `.env` 或 `NOVEL_` 前缀环境变量覆盖：`NOVEL_MODEL_NAME`、`NOVEL_API_BASE`、`NOVEL_API_KEY`、`NOVEL_STRUCTURED_OUTPUT_MODE`、`NOVEL_PROMPT_VERSION`。请在本地 `.env` 中配置 `DEEPSEEK_API_KEY`（该文件已加入 `.gitignore`，不会入库）；仓库不包含任何密钥。

## 工程原则

1. **所有事件可追溯**：提出者 → 校验结果 → 事件 → 状态变化；Decision Trace 额外记录上下文快照、模型名、prompt 版本与校验结论。
2. **所有模拟有随机种子**：场景 seed=42；LLM 版本用 `temperature=0.7`，两者可对比。
3. **Writer 不得创造账本事实**：物品归属、交易结果、位置与知情状态必须服从账本。
4. **先持久化事实，再更新投影**：`ledger.append` → `apply_event` → `project_event`。

## 验收记录

- 固定脚本：筑基丹由林渊以 180 灵石中标；李天明 200 灵石竞价因灵石不足被拒并入账；事件可重放。
- LLM 五 Tick（deepseek-chat，function_calling 结构化输出）：三个角色独立调用 Graph，产生 15 个决策留痕与 17 条事件；最终林渊以 200 灵石中标，李天明抬价失败、苏月持续试探对话；从 SQLite 重放事件与 Tick 4 快照完全一致。
- 单元测试覆盖：信息差、Schema 合规、身份归一化、模型故障隔离、非法行动不改世界、事件重放、Trace 持久化。

## 下一步（里程碑 3）

补 `agents/director.py`：用 Python 规则检测张力（同一物品的多个竞争者、手持秘密的角色与冲突方共处），只在复杂剧情选择时调用 LLM；再把拍卖种子与角色激活顺序交给 Director，观察有因果关系的冲突是否能自发形成。
