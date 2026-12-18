"""只读规则层：world_rules.yaml（反常识硬约束 + 数值经济锚点）。

规则按场景 Tag 动态筛选；Harness 与 Writer Tool 都只读，不允许模型改写规则本身。
文件属于题材项目包（``projects/<topic>/world_rules.yaml``），由插件通过
``StoryPlugin.rules_path`` 提供，引擎不认识任何具体路径。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class WorldRule(BaseModel):
    id: str
    title: str = ""
    tags: list[str] = Field(default_factory=list)
    statement: str
    numeric_anchors: dict[str, Any] = Field(default_factory=dict)
    forbidden_common_sense: list[str] = Field(default_factory=list)

    def render(self) -> str:
        label = f"{self.id} {self.title}".strip()
        parts = [f"[{label}] {self.statement}"]
        if self.numeric_anchors:
            anchors = json.dumps(
                self.numeric_anchors, ensure_ascii=False, sort_keys=True
            )
            parts.append(f"数值锚点：{anchors}")
        if self.forbidden_common_sense:
            parts.append("禁止的常识惯性：" + "；".join(self.forbidden_common_sense))
        return " ".join(parts)


class WorldRulesDocument(BaseModel):
    version: int = 1
    rules: list[WorldRule] = Field(default_factory=list)


class RuleBook:
    def __init__(self, rules: Iterable[WorldRule] = (), *, version: int = 1) -> None:
        self.version = version
        self.rules = list(rules)

    @classmethod
    def load(cls, path: str | Path | None = None) -> RuleBook:
        if path is None:
            return cls()
        target = Path(path)
        if not target.exists():
            return cls()
        raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
        document = WorldRulesDocument.model_validate(raw)
        return cls(document.rules, version=document.version)

    @staticmethod
    def _matches_tag(rule: WorldRule, tag: str) -> bool:
        return tag == "*" or tag == rule.id or tag in rule.tags

    def for_tags(self, tags: Iterable[str]) -> list[WorldRule]:
        """按场景 Tag 动态激活规则；'*' 为所有场景通用规则。"""
        active = [str(tag) for tag in tags if str(tag)]
        if not active:
            return [rule for rule in self.rules if "*" in rule.tags]
        active_set = set(active)
        return [
            rule
            for rule in self.rules
            if "*" in rule.tags or active_set.intersection(rule.tags)
        ]

    def render_for_tags(self, tags: Iterable[str]) -> list[str]:
        return [rule.render() for rule in self.for_tags(tags)]

    def query(self, tag: str, active_tags: Iterable[str]) -> list[WorldRule]:
        """供 check_world_rule(tag) 工具调用：只在场景已激活规则内检索。"""
        active_rules = self.for_tags(active_tags)
        needle = (tag or "").strip()
        if not needle:
            return active_rules
        return [rule for rule in active_rules if self._matches_tag(rule, needle)]

    def dump(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "rules": [rule.model_dump(mode="json") for rule in self.rules],
        }


_CACHE: dict[str, RuleBook] = {}


def load_world_rules(path: str | Path) -> RuleBook:
    """缓存读取规则文件；测试传入临时路径时按绝对路径缓存。"""
    target = Path(path)
    key = str(target.resolve())
    if key not in _CACHE:
        _CACHE[key] = RuleBook.load(target)
    return _CACHE[key]


def clear_rule_cache() -> None:
    _CACHE.clear()
