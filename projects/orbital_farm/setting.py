"""《轨道第 7 生态舱》题材设定加载：premise.yaml → NovellaSetting。"""

from __future__ import annotations

from pathlib import Path

import yaml

from engine.novella.schemas import NovellaSetting

PROJECT_DIR = Path(__file__).resolve().parent
PREMISE_PATH = PROJECT_DIR / "premise.yaml"


def load_setting(path: str | Path = PREMISE_PATH) -> NovellaSetting:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return NovellaSetting.model_validate(raw)
