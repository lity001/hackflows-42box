#!/usr/bin/env python3
"""MindBox v1 backend stored in the existing cabinet SQLite database.

All success responses contain ``ok: true``; validation, missing-record and
state-conflict failures use 400/404/409 with ``ok: false`` and an error string.

Memory/search notes:
- Blank ``query`` (and no non-blank ``terms``) lists current inventory only.
- Otherwise every non-blank query/term token is matched as a case-insensitive
  exact substring against the real item fields (name and editable metadata);
  matching any token in any field includes the item (OR semantics, so ambiguous
  queries return every matching location).  ``box`` limits the cabinet, while
  ``mode`` is validated only because home/maker share one database.
- Current inventory and historical archive rows are searched.  Current rows use
  inventory quantity/time; archive-only rows return their last recorded quantity
  (0 after the item was fully taken out) and last location.
- Results are sorted by (box, name) and capped at SEARCH_RESULT_LIMIT (50);
  ``truncated`` is true when more matches existed.

Study tasks keep absolute server epoch times and normalized exact item names.
Standard answers are never included in API task payloads.
A reward is ``sent`` when its UART command has been fully written. This confirms
serial transmission only; the physical door state must be checked visually.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Callable, Iterator


SEARCH_RESULT_LIMIT = 50
HISTORY_DEFAULT_LIMIT = 20
HISTORY_MAX_LIMIT = 100
STUDY_LIST_LIMIT = 20
SQLITE_MAX_INT = (1 << 63) - 1

METADATA_FIELDS = (
    "category",
    "home_tags",
    "maker_tags",
    "appearance",
    "usage",
    "note",
    "model",
    "spec",
    "project",
)
MAX_NAME_LENGTH = 120
MAX_TEXT_LENGTH = 2000


class MindBoxError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _bad(message: str) -> None:
    raise MindBoxError(400, message)


def _not_found(message: str) -> None:
    raise MindBoxError(404, message)


def _conflict(message: str) -> None:
    raise MindBoxError(409, message)


def ensure_schema(connection: sqlite3.Connection) -> None:
    """Create MindBox tables in the cabinet's existing SQLite database."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS mindbox_archive (
            box INTEGER NOT NULL,
            name TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 0,
            time TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            home_tags TEXT NOT NULL DEFAULT '',
            maker_tags TEXT NOT NULL DEFAULT '',
            appearance TEXT NOT NULL DEFAULT '',
            usage TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            spec TEXT NOT NULL DEFAULT '',
            project TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (box, name)
        )
        """
    )
    archive_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(mindbox_archive)")
    }
    if "home_tags" not in archive_columns:
        connection.execute(
            "ALTER TABLE mindbox_archive ADD COLUMN home_tags TEXT NOT NULL DEFAULT ''"
        )
        if "tags" in archive_columns:
            connection.execute(
                "UPDATE mindbox_archive SET home_tags = tags WHERE tags <> ''"
            )
    if "maker_tags" not in archive_columns:
        connection.execute(
            "ALTER TABLE mindbox_archive ADD COLUMN maker_tags TEXT NOT NULL DEFAULT ''"
        )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS mindbox_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            box INTEGER NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            remaining INTEGER NOT NULL,
            time TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_mindbox_history_box_name
        ON mindbox_history (box, name, id)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS mindbox_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            item_name TEXT NOT NULL,
            goal TEXT NOT NULL DEFAULT '',
            duration_seconds INTEGER NOT NULL,
            status TEXT NOT NULL,
            pass_count INTEGER NOT NULL,
            reward_box INTEGER,
            box INTEGER,
            cards_json TEXT NOT NULL,
            started_at REAL,
            deadline_at REAL,
            ended_at REAL,
            correct_count INTEGER,
            reward_event_id INTEGER,
            created_at REAL NOT NULL,
            submitted_at REAL
        )
        """
    )


def _connect_db() -> sqlite3.Connection:
    import cabinet_bridge

    return cabinet_bridge.connect_db()


@contextmanager
def _read_db() -> Iterator[sqlite3.Connection]:
    connection = _connect_db()
    try:
        connection.commit()
        connection.execute("BEGIN")
        yield connection
    finally:
        try:
            if connection.in_transaction:
                connection.rollback()
        finally:
            connection.close()


@contextmanager
def _write_db() -> Iterator[sqlite3.Connection]:
    connection = _connect_db()
    try:
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def _positive_int(
    value: Any,
    field: str,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _bad(f"{field} must be an integer")
    if value <= 0:
        _bad(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        _bad(f"{field} must be at most {maximum}")
    return value


def _box_value(value: Any, field: str = "box") -> int:
    return _positive_int(value, field, 4)


def _task_id_value(value: Any, field: str = "task_id") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _bad(f"{field} must be an integer")
    if value <= 0:
        _bad(f"{field} must be a positive integer")
    if value > SQLITE_MAX_INT:
        _bad(f"{field} is out of range")
    return value


def _optional_box(value: Any, field: str = "box") -> int | None:
    if value is None:
        return None
    return _box_value(value, field)


def _text_value(
    value: Any,
    field: str,
    maximum: int = MAX_TEXT_LENGTH,
    trim: bool = True,
) -> str:
    if not isinstance(value, str):
        _bad(f"{field} must be a string")
    text = value.strip() if trim else value
    if not text.strip():
        _bad(f"{field} must be a non-empty string")
    if len(text) > maximum:
        _bad(f"{field} must be at most {maximum} characters")
    return text


def _name_value(value: Any, field: str = "name") -> str:
    return _text_value(value, field, MAX_NAME_LENGTH)


def _normalize_answer(value: str) -> str:
    return "".join(value.split()).casefold()


def _now_text(now: float | None = None) -> str:
    moment = (
        datetime.now().astimezone()
        if now is None
        else datetime.fromtimestamp(now).astimezone()
    )
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _item(
    box: int,
    name: str,
    quantity: int,
    time_value: str,
    archive_row: sqlite3.Row | None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "box": box,
        "name": name,
        "quantity": quantity,
        "time": time_value,
    }
    for field in METADATA_FIELDS:
        item[field] = archive_row[field] if archive_row is not None else ""
    item["tags"] = item["home_tags"]
    return item


def _expire_tasks(
    connection: sqlite3.Connection,
    now: float,
    task_id: int | None = None,
) -> None:
    if task_id is None:
        connection.execute(
            "UPDATE mindbox_tasks SET status = 'quiz' "
            "WHERE status = 'running' AND deadline_at IS NOT NULL "
            "AND deadline_at <= ?",
            (now,),
        )
    else:
        connection.execute(
            "UPDATE mindbox_tasks SET status = 'quiz' "
            "WHERE id = ? AND status = 'running' AND deadline_at IS NOT NULL "
            "AND deadline_at <= ?",
            (task_id, now),
        )


def apply_inventory_event(
    connection: sqlite3.Connection,
    box: int,
    name: str,
    status: str,
    quantity: int,
    remaining: int,
    event_time: str,
    open_door: bool,
    observed: bool,
) -> None:
    """Archive, record history and advance study hooks in the caller's tx."""
    name = name.strip()
    connection.execute(
        """
        INSERT INTO mindbox_archive (box, name, quantity, time)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(box, name) DO UPDATE SET
            quantity = excluded.quantity,
            time = excluded.time
        """,
        (box, name, remaining, event_time),
    )
    connection.execute(
        "INSERT INTO mindbox_history "
        "(box, name, status, quantity, remaining, time) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (box, name, status, quantity, remaining, event_time),
    )

    # Study timing uses the server's current time, never payload["time"].
    now = time.time()
    _expire_tasks(connection, now)
    if status == "in" and not open_door and observed:
        waiting = connection.execute(
            "SELECT id, item_name, duration_seconds FROM mindbox_tasks "
            "WHERE status = 'waiting' ORDER BY id LIMIT 1"
        ).fetchone()
        if waiting is not None and waiting["item_name"] == name:
            connection.execute(
                "UPDATE mindbox_tasks SET status = 'running', box = ?, "
                "started_at = ?, deadline_at = ?, ended_at = NULL "
                "WHERE id = ? AND status = 'waiting'",
                (
                    box,
                    now,
                    now + waiting["duration_seconds"],
                    waiting["id"],
                ),
            )
    elif status == "out":
        running = connection.execute(
            "SELECT id, box, item_name, deadline_at FROM mindbox_tasks "
            "WHERE status = 'running'"
        ).fetchall()
        for task in running:
            if (
                task["box"] == box
                and task["item_name"] == name
                and task["deadline_at"] is not None
                and now < task["deadline_at"]
            ):
                connection.execute(
                    "UPDATE mindbox_tasks SET status = 'interrupted', "
                    "ended_at = ? WHERE id = ? AND status = 'running'",
                    (now, task["id"]),
                )


def _search_tokens(payload: dict[str, Any]) -> list[str]:
    query = payload.get("query")
    if query is None:
        query = ""
    if not isinstance(query, str):
        _bad("query must be a string")
    terms = payload.get("terms")
    if terms is None:
        terms = []
    if not isinstance(terms, list):
        _bad("terms must be a list of strings")
    tokens: list[str] = []
    if query.strip():
        tokens.append(query.strip())
    for term in terms:
        if not isinstance(term, str):
            _bad("terms must contain strings")
        if term.strip():
            tokens.append(term.strip())
    return tokens


def memory_search(payload: dict[str, Any]) -> dict[str, Any]:
    tokens = _search_tokens(payload)
    box = _optional_box(payload.get("box"))
    mode = payload.get("mode")
    if mode is not None and (
        not isinstance(mode, str) or mode not in ("home", "maker")
    ):
        _bad("mode must be 'home' or 'maker'")

    where = ""
    params: tuple[Any, ...] = ()
    if box is not None:
        where = " WHERE box = ?"
        params = (box,)
    with _read_db() as connection:
        inventory_rows = connection.execute(
            "SELECT box, name, quantity, time FROM inventory" + where,
            params,
        ).fetchall()
        archive_rows = connection.execute(
            "SELECT box, name, quantity, time, category, home_tags, maker_tags, "
            "appearance, usage, "
            "note, model, spec, project FROM mindbox_archive" + where,
            params,
        ).fetchall()

    archives = {
        (row["box"], row["name"]): row for row in archive_rows
    }
    if not tokens:
        items = [
            _item(
                row["box"],
                row["name"],
                row["quantity"],
                row["time"],
                archives.get((row["box"], row["name"])),
            )
            for row in inventory_rows
        ]
    else:
        by_key: dict[tuple[int, str], dict[str, Any]] = {}
        for row in inventory_rows:
            key = (row["box"], row["name"])
            by_key[key] = _item(
                row["box"],
                row["name"],
                row["quantity"],
                row["time"],
                archives.get(key),
            )
        for key, row in archives.items():
            if key not in by_key:
                by_key[key] = _item(
                    row["box"],
                    row["name"],
                    row["quantity"],
                    row["time"],
                    row,
                )
        folded_tokens = [token.casefold() for token in tokens]
        items = []
        for item in by_key.values():
            tag_field = "home_tags" if mode != "maker" else "maker_tags"
            fields = [item["name"]] + [
                item[field] for field in METADATA_FIELDS
                if field not in ("home_tags", "maker_tags", tag_field)
            ]
            fields.append(item[tag_field])
            haystacks = [field.casefold() for field in fields if field]
            if any(
                token in haystack
                for token in folded_tokens
                for haystack in haystacks
            ):
                items.append(item)

    items.sort(key=lambda item: (item["box"], item["name"]))
    truncated = len(items) > SEARCH_RESULT_LIMIT
    return {
        "items": items[:SEARCH_RESULT_LIMIT],
        "truncated": truncated,
    }


def memory_save(payload: dict[str, Any]) -> dict[str, Any]:
    box = _box_value(payload.get("box"))
    name = _name_value(payload.get("name"))
    fields = payload.get("fields")
    if not isinstance(fields, dict):
        _bad("fields must be an object")
    changes: dict[str, str] = {}
    for key, value in fields.items():
        if key == "tags":
            key = "home_tags"
        if key not in METADATA_FIELDS:
            _bad(f"unknown editable field: {key}")
        if not isinstance(value, str):
            _bad(f"fields.{key} must be a string")
        if len(value) > MAX_TEXT_LENGTH:
            _bad(f"fields.{key} must be at most {MAX_TEXT_LENGTH} characters")
        changes[key] = value

    with _write_db() as connection:
        inventory_row = connection.execute(
            "SELECT quantity, time FROM inventory WHERE box = ? AND name = ?",
            (box, name),
        ).fetchone()
        archive_row = connection.execute(
            "SELECT * FROM mindbox_archive WHERE box = ? AND name = ?",
            (box, name),
        ).fetchone()
        if inventory_row is None and archive_row is None:
            _not_found("Item was not found in inventory or history")
        if changes:
            if archive_row is None:
                connection.execute(
                    "INSERT INTO mindbox_archive "
                    "(box, name, quantity, time) VALUES (?, ?, ?, ?)",
                    (
                        box,
                        name,
                        inventory_row["quantity"],
                        inventory_row["time"],
                    ),
                )
            assignments = ", ".join(f"{key} = ?" for key in changes)
            connection.execute(
                f"UPDATE mindbox_archive SET {assignments} "
                "WHERE box = ? AND name = ?",
                tuple(changes.values()) + (box, name),
            )
            archive_row = connection.execute(
                "SELECT * FROM mindbox_archive WHERE box = ? AND name = ?",
                (box, name),
            ).fetchone()
        if inventory_row is not None:
            quantity = inventory_row["quantity"]
            time_value = inventory_row["time"]
        else:
            quantity = archive_row["quantity"]
            time_value = archive_row["time"]
        result_item = _item(box, name, quantity, time_value, archive_row)
    return {"item": result_item}


def memory_history(payload: dict[str, Any]) -> dict[str, Any]:
    box = _optional_box(payload.get("box"))
    name_value = payload.get("name")
    name: str | None = None
    if name_value is not None:
        name = _name_value(name_value, "name")
    limit_value = payload.get("limit")
    if limit_value is None:
        limit = HISTORY_DEFAULT_LIMIT
    else:
        limit = min(
            _positive_int(limit_value, "limit"),
            HISTORY_MAX_LIMIT,
        )

    conditions: list[str] = []
    params: list[Any] = []
    if box is not None:
        conditions.append("box = ?")
        params.append(box)
    if name is not None:
        conditions.append("name = ?")
        params.append(name)
    sql = (
        "SELECT box, name, status, quantity, remaining, time "
        "FROM mindbox_history"
    )
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with _read_db() as connection:
        rows = connection.execute(sql, tuple(params)).fetchall()
    events = [
        {
            "box": row["box"],
            "name": row["name"],
            "status": row["status"],
            "quantity": row["quantity"],
            "remaining": row["remaining"],
            "time": row["time"],
        }
        for row in rows
    ]
    return {"events": events}


def _parse_cards(raw_cards: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_cards, list) or not 1 <= len(raw_cards) <= 8:
        _bad("cards must be a list containing 1 to 8 questions")
    cards: list[dict[str, Any]] = []
    for index, card in enumerate(raw_cards):
        if not isinstance(card, dict):
            _bad(f"cards[{index}] must be an object")
        question = card.get("question")
        if not isinstance(question, str) or not question.strip():
            _bad(f"cards[{index}].question must be a non-empty string")
        if len(question) > MAX_TEXT_LENGTH:
            _bad(
                f"cards[{index}].question must be at most "
                f"{MAX_TEXT_LENGTH} characters"
            )
        answer = card.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            _bad(f"cards[{index}].answer must be a non-empty string")
        if len(answer) > MAX_TEXT_LENGTH:
            _bad(
                f"cards[{index}].answer must be at most "
                f"{MAX_TEXT_LENGTH} characters"
            )
        alternatives: list[str] = []
        for part in answer.split("|"):
            normalized = _normalize_answer(part)
            if normalized and normalized not in alternatives:
                alternatives.append(normalized)
        if not alternatives:
            _bad(f"cards[{index}].answer must contain a non-empty answer")
        cards.append({"question": question, "answers": alternatives})
    return cards


def _task_cards(row: sqlite3.Row) -> list[dict[str, Any]]:
    try:
        cards = json.loads(row["cards_json"])
    except (TypeError, json.JSONDecodeError):
        return []
    return cards if isinstance(cards, list) else []


def _get_task(
    connection: sqlite3.Connection,
    task_id: int,
) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM mindbox_tasks WHERE id = ?",
        (task_id,),
    ).fetchone()
    if row is None:
        _not_found("Study task was not found")
    return row


def _reward_status(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
) -> str | None:
    if row["status"] != "passed" or row["reward_box"] is None:
        return None
    event_id = row["reward_event_id"]
    if event_id is None:
        return "available"
    event = connection.execute(
        "SELECT delivered_at, failed_at "
        "FROM serial_outbox WHERE id = ?",
        (event_id,),
    ).fetchone()
    if event is None:
        return "pending"
    if event["delivered_at"] is not None:
        return "sent"
    if event["failed_at"] is not None:
        return "failed"
    return "pending"


def _serialize_task(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    now: float,
) -> dict[str, Any]:
    status = row["status"]
    duration = row["duration_seconds"]
    started_at = row["started_at"]
    ended_at = row["ended_at"]
    if status == "waiting":
        elapsed = 0
        remaining = duration
    elif status == "running":
        elapsed = (
            0 if started_at is None else int(now - started_at)
        )
        elapsed = max(0, min(duration, elapsed))
        remaining = duration - elapsed
    elif status in ("quiz", "passed", "failed"):
        elapsed = duration
        remaining = 0
    else:
        if started_at is not None and ended_at is not None:
            elapsed = max(
                0,
                min(duration, int(ended_at - started_at)),
            )
        else:
            elapsed = 0
        remaining = duration - elapsed

    task: dict[str, Any] = {
        "id": row["id"],
        "title": row["title"],
        "item_name": row["item_name"],
        "goal": row["goal"],
        "duration_seconds": duration,
        "status": status,
        "pass_count": row["pass_count"],
        "reward_box": row["reward_box"],
        "box": row["box"],
        "remaining_seconds": remaining,
        "elapsed_seconds": elapsed,
    }
    if status == "quiz":
        task["questions"] = [
            card.get("question", "")
            for card in _task_cards(row)
        ]
    task["correct_count"] = row["correct_count"]
    task["reward_status"] = _reward_status(connection, row)
    return task


def study_create(payload: dict[str, Any]) -> dict[str, Any]:
    title = _text_value(payload.get("title"), "title")
    item_name = _name_value(payload.get("item_name"), "item_name")
    goal_value = payload.get("goal")
    if goal_value is None:
        goal = ""
    else:
        if not isinstance(goal_value, str):
            _bad("goal must be a string")
        if len(goal_value) > MAX_TEXT_LENGTH:
            _bad(f"goal must be at most {MAX_TEXT_LENGTH} characters")
        goal = goal_value.strip()
    duration_seconds = _positive_int(
        payload.get("duration_seconds"),
        "duration_seconds",
        10800,
    )
    cards = _parse_cards(payload.get("cards"))
    pass_count = _positive_int(
        payload.get("pass_count"),
        "pass_count",
        len(cards),
    )
    reward_box_value = payload.get("reward_box")
    reward_box = (
        None
        if reward_box_value is None
        else _box_value(reward_box_value, "reward_box")
    )
    cards_json = json.dumps(cards, ensure_ascii=False)
    now = time.time()
    with _write_db() as connection:
        _expire_tasks(connection, now)
        active = connection.execute(
            "SELECT id FROM mindbox_tasks "
            "WHERE status IN ('waiting', 'running', 'quiz') LIMIT 1"
        ).fetchone()
        if active is not None:
            _conflict("Another study task is still active")
        cursor = connection.execute(
            "INSERT INTO mindbox_tasks "
            "(title, item_name, goal, duration_seconds, status, pass_count, "
            "reward_box, cards_json, created_at) "
            "VALUES (?, ?, ?, ?, 'waiting', ?, ?, ?, ?)",
            (
                title,
                item_name,
                goal,
                duration_seconds,
                pass_count,
                reward_box,
                cards_json,
                now,
            ),
        )
        task_id = int(cursor.lastrowid)
        row = _get_task(connection, task_id)
        task = _serialize_task(connection, row, now)
    return {"task": task}


def study_list(payload: dict[str, Any]) -> dict[str, Any]:
    task_id_value = payload.get("task_id")
    task_id = (
        None
        if task_id_value is None
        else _task_id_value(task_id_value)
    )
    now = time.time()
    with _write_db() as connection:
        _expire_tasks(connection, now, task_id)
        if task_id is not None:
            row = _get_task(connection, task_id)
            tasks = [_serialize_task(connection, row, now)]
        else:
            rows = connection.execute(
                "SELECT * FROM mindbox_tasks ORDER BY id DESC"
            ).fetchall()
            tasks = [
                _serialize_task(connection, row, now)
                for row in rows
            ]

            def priority(task: dict[str, Any]) -> bool:
                return task["status"] in (
                    "waiting",
                    "running",
                    "quiz",
                ) or task["reward_status"] in (
                    "available",
                    "pending",
                )

            tasks.sort(
                key=lambda task: (
                    0 if priority(task) else 1,
                    -task["id"],
                )
            )
            tasks = tasks[:STUDY_LIST_LIMIT]
    return {"tasks": tasks}


def study_submit(payload: dict[str, Any]) -> dict[str, Any]:
    task_id = _task_id_value(payload.get("task_id"))
    raw_answers = payload.get("answers")
    if not isinstance(raw_answers, list):
        _bad("answers must be a list of strings")
    if any(not isinstance(answer, str) for answer in raw_answers):
        _bad("answers must contain strings")
    now = time.time()
    with _write_db() as connection:
        _get_task(connection, task_id)
        _expire_tasks(connection, now, task_id)
        row = _get_task(connection, task_id)
        if row["status"] != "quiz":
            _conflict("Task is not awaiting answers")
        cards = _task_cards(row)
        if len(raw_answers) != len(cards):
            _bad(f"answers must contain {len(cards)} entries")
        correct = 0
        for answer, card in zip(raw_answers, cards):
            normalized = _normalize_answer(answer)
            alternatives = card.get("answers", [])
            if normalized and normalized in alternatives:
                correct += 1
        status = "passed" if correct >= row["pass_count"] else "failed"
        connection.execute(
            "UPDATE mindbox_tasks SET status = ?, correct_count = ?, "
            "submitted_at = ?, ended_at = ? WHERE id = ?",
            (status, correct, now, now, task_id),
        )
        row = _get_task(connection, task_id)
        task = _serialize_task(connection, row, now)
    return {"task": task}


def study_reward(payload: dict[str, Any]) -> dict[str, Any]:
    task_id = _task_id_value(payload.get("task_id"))
    now = time.time()
    with _write_db() as connection:
        _get_task(connection, task_id)
        _expire_tasks(connection, now, task_id)
        row = _get_task(connection, task_id)
        if row["status"] != "passed":
            _conflict("Only passed tasks can claim a reward")
        reward_box = row["reward_box"]
        if reward_box is None:
            _conflict("Task has no reward box")
        event_id = row["reward_event_id"]
        if event_id is None:
            event_payload = json.dumps(
                {"action": "open_door", "box": reward_box},
                ensure_ascii=False,
            )
            cursor = connection.execute(
                "INSERT INTO serial_outbox (payload, created_at) "
                "VALUES (?, ?)",
                (event_payload, _now_text(now)),
            )
            event_id = int(cursor.lastrowid)
            connection.execute(
                "UPDATE mindbox_tasks SET reward_event_id = ? WHERE id = ?",
                (event_id, task_id),
            )
            row = _get_task(connection, task_id)
        task = _serialize_task(connection, row, now)
    return {
        "task": task,
        "serial_event_ids": [int(event_id)],
    }


def study_cancel(payload: dict[str, Any]) -> dict[str, Any]:
    task_id = _task_id_value(payload.get("task_id"))
    now = time.time()
    with _write_db() as connection:
        _get_task(connection, task_id)
        _expire_tasks(connection, now, task_id)
        row = _get_task(connection, task_id)
        if row["status"] not in ("waiting", "running", "quiz"):
            _conflict(
                "Only waiting, running, or quiz tasks can be cancelled"
            )
        connection.execute(
            "UPDATE mindbox_tasks SET status = 'cancelled', ended_at = ? "
            "WHERE id = ?",
            (now, task_id),
        )
        row = _get_task(connection, task_id)
        task = _serialize_task(connection, row, now)
    return {"task": task}


ENDPOINTS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "/mindbox/memory/search": memory_search,
    "/mindbox/memory/save": memory_save,
    "/mindbox/memory/history": memory_history,
    "/mindbox/study/create": study_create,
    "/mindbox/study/list": study_list,
    "/mindbox/study/submit": study_submit,
    "/mindbox/study/reward": study_reward,
    "/mindbox/study/cancel": study_cancel,
}


def handle_request(
    path: str,
    payload: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    handler = ENDPOINTS.get(path)
    if handler is None:
        return 404, {"ok": False, "error": "Not found"}
    try:
        result = handler(payload)
    except MindBoxError as exc:
        return exc.status, {"ok": False, "error": str(exc)}
    return 200, {"ok": True, **result}
