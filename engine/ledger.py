"""SQLite 事件账本：世界事实的权威来源。

MVP 用同步 sqlite3；当主循环改为 async 时，可在不改动上层接口的前提下
替换为 aiosqlite。LangGraph Checkpointer 是另一套机制，不在此处。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Self

from engine.events import event_from_dict
from engine.schemas import (
    Chapter,
    CharacterContext,
    CharacterView,
    Critique,
    DecisionTrace,
    NarrativeContext,
    WorldEvent,
)
from engine.state import WorldState

_SCHEMA = """
CREATE TABLE IF NOT EXISTS simulation_runs (
    run_id       TEXT PRIMARY KEY,
    scenario_id  TEXT NOT NULL,
    seed         INTEGER NOT NULL,
    max_ticks    INTEGER NOT NULL,
    status       TEXT NOT NULL,
    started_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at  TEXT
);

CREATE TABLE IF NOT EXISTS world_events (
    sequence_id  INTEGER NOT NULL,
    event_id     TEXT NOT NULL,
    run_id       TEXT NOT NULL,
    event_type   TEXT NOT NULL,
    world_time   INTEGER NOT NULL,
    actor_id     TEXT,
    target_id    TEXT,
    location_id  TEXT,
    causation_id TEXT,
    payload      TEXT NOT NULL,
    observers    TEXT NOT NULL,
    importance   INTEGER NOT NULL,
    PRIMARY KEY (run_id, sequence_id),
    UNIQUE (run_id, event_id)
);

CREATE TABLE IF NOT EXISTS world_snapshots (
    run_id     TEXT NOT NULL,
    tick       INTEGER NOT NULL,
    world_time INTEGER NOT NULL,
    state_json TEXT NOT NULL,
    PRIMARY KEY (run_id, tick)
);

CREATE TABLE IF NOT EXISTS character_views (
    run_id       TEXT NOT NULL,
    character_id TEXT NOT NULL,
    view_json    TEXT NOT NULL,
    PRIMARY KEY (run_id, character_id)
);

CREATE TABLE IF NOT EXISTS scenes (
    scene_id   TEXT PRIMARY KEY,
    run_id     TEXT NOT NULL,
    chapter    INTEGER NOT NULL,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS context_snapshots (
    snapshot_id  TEXT PRIMARY KEY,
    run_id       TEXT NOT NULL,
    context_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS view_snapshots (
    run_id       TEXT NOT NULL,
    tick         INTEGER NOT NULL,
    character_id TEXT NOT NULL,
    view_json    TEXT NOT NULL,
    PRIMARY KEY (run_id, tick, character_id)
);

CREATE TABLE IF NOT EXISTS decision_traces (
    proposal_id         TEXT NOT NULL,
    run_id              TEXT NOT NULL,
    character_id        TEXT NOT NULL,
    context_snapshot_id TEXT NOT NULL,
    model_name          TEXT NOT NULL,
    prompt_version      TEXT NOT NULL,
    proposal_json       TEXT NOT NULL,
    validation_result   TEXT,
    rejection_reason    TEXT,
    tick                INTEGER NOT NULL,
    world_time          INTEGER NOT NULL,
    PRIMARY KEY (run_id, proposal_id)
);

CREATE TABLE IF NOT EXISTS scene_details (
    run_id       TEXT NOT NULL,
    location_id  TEXT NOT NULL,
    detail_text  TEXT NOT NULL,
    chapter      INTEGER NOT NULL,
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, location_id, detail_text)
);
"""


class EventLedger:
    def __init__(self, db_path: str | Path) -> None:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self._ensure_scene_columns()
        self.conn.commit()

    def _ensure_scene_columns(self) -> None:
        existing = {row[1] for row in self.conn.execute("PRAGMA table_info(scenes)")}
        columns = {
            "title": "TEXT",
            "scene_goal": "TEXT",
            "context_json": "TEXT",
            "draft_text": "TEXT",
            "critique_json": "TEXT",
            "event_ids": "TEXT",
            "tick_start": "INTEGER",
            "tick_end": "INTEGER",
        }
        for name, declaration in columns.items():
            if name not in existing:
                self.conn.execute(f"ALTER TABLE scenes ADD COLUMN {name} {declaration}")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # --- simulation runs ---

    def create_run(self, run_id: str, scenario_id: str, seed: int, max_ticks: int) -> None:
        # 重跑同一 run_id 时先清理旧投影，保证可重复执行。
        for table in (
            "world_events", "world_snapshots", "character_views", "view_snapshots",
            "scenes", "context_snapshots", "decision_traces", "scene_details",
        ):
            self.conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
        self.conn.execute(
            "INSERT OR REPLACE INTO simulation_runs (run_id, scenario_id, seed, max_ticks, status) "
            "VALUES (?, ?, ?, ?, 'running')",
            (run_id, scenario_id, seed, max_ticks),
        )
        self.conn.commit()

    def finish_run(self, run_id: str) -> None:
        self.conn.execute(
            "UPDATE simulation_runs SET status = 'finished', finished_at = CURRENT_TIMESTAMP "
            "WHERE run_id = ?",
            (run_id,),
        )
        self.conn.commit()

    # --- events ---

    def append(self, run_id: str, event: WorldEvent) -> None:
        payload = json.dumps(event.model_dump(mode="json")["payload"], ensure_ascii=False)
        observers = json.dumps(event.observers, ensure_ascii=False)
        self.conn.execute(
            "INSERT INTO world_events (sequence_id, event_id, run_id, event_type, world_time, "
            "actor_id, target_id, location_id, causation_id, payload, observers, importance) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.sequence_id,
                event.event_id,
                run_id,
                event.event_type,
                event.world_time,
                event.actor_id,
                event.target_id,
                event.location_id,
                event.causation_id,
                payload,
                observers,
                event.importance,
            ),
        )
        self.conn.commit()

    def events(self, run_id: str) -> list[WorldEvent]:
        rows = self.conn.execute(
            "SELECT * FROM world_events WHERE run_id = ? ORDER BY sequence_id",
            (run_id,),
        ).fetchall()
        return [self._row_to_event(row) for row in rows]

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> WorldEvent:
        record: dict[str, Any] = dict(row)
        record["payload"] = json.loads(record["payload"])
        record["observers"] = json.loads(record["observers"])
        return event_from_dict(record)

    # --- snapshots and views ---

    def save_snapshot(self, run_id: str, tick: int, world: WorldState) -> None:
        state_json = json.dumps(world.model_dump(mode="json"), ensure_ascii=False)
        self.conn.execute(
            "INSERT OR REPLACE INTO world_snapshots (run_id, tick, world_time, state_json) "
            "VALUES (?, ?, ?, ?)",
            (run_id, tick, world.world_time, state_json),
        )
        self.conn.commit()

    def load_snapshot(self, run_id: str, tick: int) -> WorldState | None:
        row = self.conn.execute(
            "SELECT state_json FROM world_snapshots WHERE run_id = ? AND tick = ?",
            (run_id, tick),
        ).fetchone()
        if row is None:
            return None
        return WorldState.model_validate(json.loads(row["state_json"]))

    def save_views(self, run_id: str, views: dict[str, CharacterView]) -> None:
        for cid, view in views.items():
            view_json = json.dumps(view.model_dump(mode="json"), ensure_ascii=False)
            self.conn.execute(
                "INSERT OR REPLACE INTO character_views (run_id, character_id, view_json) "
                "VALUES (?, ?, ?)",
                (run_id, cid, view_json),
            )
        self.conn.commit()

    def load_views(self, run_id: str) -> dict[str, CharacterView]:
        rows = self.conn.execute(
            "SELECT character_id, view_json FROM character_views WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        return {
            row["character_id"]: CharacterView.model_validate(json.loads(row["view_json"]))
            for row in rows
        }

    def save_view_snapshot(self, run_id: str, tick: int, views: dict[str, CharacterView]) -> None:
        for cid, view in views.items():
            self.conn.execute(
                "INSERT OR REPLACE INTO view_snapshots (run_id, tick, character_id, view_json) "
                "VALUES (?, ?, ?, ?)",
                (
                    run_id,
                    tick,
                    cid,
                    json.dumps(view.model_dump(mode="json"), ensure_ascii=False),
                ),
            )
        self.conn.commit()

    def load_view_snapshots(self, run_id: str, tick: int) -> dict[str, CharacterView]:
        rows = self.conn.execute(
            "SELECT character_id, view_json FROM view_snapshots WHERE run_id = ? AND tick = ?",
            (run_id, tick),
        ).fetchall()
        return {
            row["character_id"]: CharacterView.model_validate(json.loads(row["view_json"]))
            for row in rows
        }

    # --- decision traces (context snapshot + model output + validation) ---

    def save_context_snapshot(
        self, run_id: str, snapshot_id: str, context: CharacterContext
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO context_snapshots (snapshot_id, run_id, context_json) "
            "VALUES (?, ?, ?)",
            (
                snapshot_id,
                run_id,
                json.dumps(context.model_dump(mode="json"), ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def load_context_snapshot(self, snapshot_id: str) -> CharacterContext | None:
        row = self.conn.execute(
            "SELECT context_json FROM context_snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        if row is None:
            return None
        return CharacterContext.model_validate(json.loads(row["context_json"]))

    def save_decision_trace(self, run_id: str, trace: DecisionTrace) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO decision_traces ("
            "proposal_id, run_id, character_id, context_snapshot_id, model_name, "
            "prompt_version, proposal_json, validation_result, rejection_reason, tick, world_time"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trace.proposal_id,
                run_id,
                trace.character_id,
                trace.context_snapshot_id,
                trace.model_name,
                trace.prompt_version,
                json.dumps(trace.proposal.model_dump(mode="json"), ensure_ascii=False),
                trace.validation_result,
                trace.rejection_reason,
                trace.tick,
                trace.world_time,
            ),
        )
        self.conn.commit()

    def load_decision_traces(self, run_id: str) -> list[DecisionTrace]:
        rows = self.conn.execute(
            "SELECT * FROM decision_traces WHERE run_id = ? ORDER BY tick, proposal_id",
            (run_id,),
        ).fetchall()
        return [
            DecisionTrace.model_validate(
                {
                    **dict(row),
                    "proposal": json.loads(row["proposal_json"]),
                }
            )
            for row in rows
        ]

    # --- generated scenes / chapters ---

    def save_scene(self, run_id: str, chapter: Chapter, context: NarrativeContext | None = None) -> None:
        """保存初稿、终稿、NarrativeContext 快照与审查结果，便于审计 Writer 输入。"""
        context_json = (
            json.dumps(context.model_dump(mode="json"), ensure_ascii=False)
            if context is not None
            else None
        )
        self.conn.execute(
            "INSERT OR REPLACE INTO scenes ("
            "scene_id, run_id, chapter, title, text, scene_goal, context_json, "
            "draft_text, critique_json, event_ids, tick_start, tick_end"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"{run_id}_ch{chapter.chapter_no:03d}",
                run_id,
                chapter.chapter_no,
                chapter.title,
                chapter.text,
                chapter.scene_goal,
                context_json,
                chapter.draft_text,
                json.dumps(chapter.critique.model_dump(mode="json"), ensure_ascii=False)
                if chapter.critique else None,
                json.dumps(chapter.event_ids, ensure_ascii=False),
                chapter.tick_start,
                chapter.tick_end,
            ),
        )
        self.conn.commit()

    def load_scene_context(self, run_id: str, chapter_no: int) -> NarrativeContext | None:
        row = self.conn.execute(
            "SELECT context_json FROM scenes WHERE run_id = ? AND chapter = ?",
            (run_id, chapter_no),
        ).fetchone()
        if row is None or not row["context_json"]:
            return None
        return NarrativeContext.model_validate(json.loads(row["context_json"]))

    def load_scenes(self, run_id: str) -> list[Chapter]:
        rows = self.conn.execute(
            "SELECT * FROM scenes WHERE run_id = ? ORDER BY chapter", (run_id,)
        ).fetchall()
        chapters: list[Chapter] = []
        for row in rows:
            critique = (
                Critique.model_validate(json.loads(row["critique_json"]))
                if row["critique_json"] else None
            )
            chapters.append(
                Chapter(
                    chapter_no=row["chapter"],
                    title=row["title"] or "",
                    tick_start=row["tick_start"] or 0,
                    tick_end=row["tick_end"] or 0,
                    event_ids=json.loads(row["event_ids"] or "[]"),
                    scene_goal=row["scene_goal"] or "",
                    draft_text=row["draft_text"] or "",
                    text=row["text"] or "",
                    critique=critique,
                )
            )
        return chapters

    # --- scene details（纯叙事细节：不参与事件重放，也不污染实体状态） ---

    def add_scene_detail(
        self, run_id: str, location_id: str, detail_text: str, chapter: int
    ) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO scene_details (run_id, location_id, detail_text, chapter) "
            "VALUES (?, ?, ?, ?)",
            (run_id, location_id, detail_text, chapter),
        )
        self.conn.commit()

    def scene_details(
        self, run_id: str, location_id: str | None = None
    ) -> list[dict[str, Any]]:
        clauses = ["run_id = ?"]
        params: list[Any] = [run_id]
        if location_id is not None:
            clauses.append("location_id = ?")
            params.append(location_id)
        rows = self.conn.execute(
            f"SELECT location_id, detail_text, chapter FROM scene_details "
            f"WHERE {' AND '.join(clauses)} ORDER BY chapter, detail_text",
            params,
        ).fetchall()
        return [dict(row) for row in rows]

