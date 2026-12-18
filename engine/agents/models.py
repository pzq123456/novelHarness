"""LangChain 模型初始化。模型名称 / Base URL / 结构化输出模式全部来自配置。"""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI

from engine.config import Settings
from engine.config import settings as default_settings
from engine.schemas import ActionProposal


def build_model(config: Settings = default_settings) -> BaseChatModel:
    return ChatOpenAI(
        model=config.model_name,
        api_key=config.api_key,
        base_url=config.api_base,
        temperature=0.7,
        timeout=config.request_timeout,
    )


def build_structured_model(
    config: Settings = default_settings,
) -> Runnable[dict, ActionProposal]:
    """用 Pydantic 模型作为输出 schema，保证输出始终符合 ActionProposal。"""
    return build_model(config).with_structured_output(
        ActionProposal,
        method=config.structured_output_mode,
    )
