"""运行参数配置（pydantic-settings，支持 .env 覆盖）。

模型名称、API Base URL、结构化输出模式和 prompt 版本都从配置读取，
不写死在 Agent 代码中。
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="NOVEL_", extra="ignore")

    db_path: Path = Field(default=ROOT / "data" / "novel.db")
    max_ticks: int = Field(default=5, ge=1)
    run_id: str = "run_001"

    # LangChain Chat Model
    model_name: str = "deepseek-chat"
    api_base: str = "https://api.deepseek.com"
    api_key: str = Field(
        default="",
        validation_alias=AliasChoices("NOVEL_API_KEY", "DEEPSEEK_API_KEY"),
    )
    structured_output_mode: Literal["json_schema", "function_calling", "json_mode"] = (
        "function_calling"
    )
    prompt_version: str = "character-decision-v1"
    request_timeout: float = 60.0

    @property
    def has_model_credentials(self) -> bool:
        return bool(self.api_key)


settings = Settings()
