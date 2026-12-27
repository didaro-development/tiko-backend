"""Delta sync router for offline-first clients.

Every row written here belongs to the authenticated user. Workspace, side,
section and goal references are checked against the caller's own rows so that a
push can never attach data to another account or workspace. Deletes arrive as
soft-delete tombstones (``deleted_at``) and win when they are newer.
"""
from __future__ import annotations

import json as _json

from fastapi import APIRouter, Query

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser
from ..schemas import SyncPushRequest

router = APIRouter(prefix="/api/sync", tags=["sync"])

_MAX_PULL = 5000


def _text(value, limit: int = 200) -> str:
    return str(value or "").strip()[:limit]


def _int_or_none(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _owned(conn, table: str, row_id, uid: str) -> str | None:
    if not row_id:
        return None
    row = conn.execute(
        f"SELECT id FROM {table} WHERE id = ? AND user_id = ?", (row_id, uid)
    ).fetchone()
    return row["id"] if row else None


def _owned_workspace(conn, row_id, uid: str) -> str | None:
    if not row_id:
        return None
    row = conn.execute(
        """SELECT w.id FROM workspaces w
           JOIN workspace_members m ON m.workspace_id = w.id
           WHERE w.id = ? AND m.user_id = ?""",
        (row_id, uid),
    ).fetchone()
    return row["id"] if row else None


def _free(conn, table: str, row_id: str, uid: str) -> bool:
    """True when the id does not exist yet or already belongs to this user."""
    row = conn.execute(f"SELECT user_id FROM {table} WHERE id = ?", (row_id,)).fetchone()
    return row is None or row["user_id"] == uid


def _ts(value, fallback: int) -> int:
    parsed = _int_or_none(value)
    return parsed if parsed is not None and parsed > 0 else fallback


@router.get("/pull")
def sync_pull(user: CurrentUser, since: int = Query(default=0, ge=0)):
    uid = user["id"]
    server_time = now_ms()
    with connect() as conn:
        def rows(table: str) -> list[dict]:
            return [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM {table} WHERE user_id = ? AND updated_at > ? "
                    f"ORDER BY updated_at LIMIT ?",
                    (uid, since, _MAX_PULL),
                ).fetchall()
            ]

        return {
            "server_time": server_time,
            "since": since,
            "tasks": [_client_task(r) for r in rows("tasks")],
            "life_sides": [_client_life_side(r) for r in rows("life_sides")],
            "sections": [_client_section(r) for r in rows("sections")],
            "goals": [_client_goal(r) for r in rows("goals")],
            "habits": [_client_habit(r) for r in rows("habits")],
            "habit_logs": [_client_habit_log(r) for r in rows("habit_logs")],
            "routines": [_client_routine(r) for r in rows("routines")],
        }


@router.post("/push")
def sync_push(payload: SyncPushRequest, user: CurrentUser):
    now = now_ms()
    uid = user["id"]
    applied = {
        "tasks": 0, "life_sides": 0, "sections": 0, "goals": 0,
        "habits": 0, "habit_logs": 0, "routines": 0,
    }
    with connect() as conn:
        # ---- life sides ----
        for s in payload.life_sides:
            sid = _text(s.get("id"), 64) or new_id()
            if not _free(conn, "life_sides", sid, uid):
                continue
            deleted_at = _int_or_none(s.get("deleted_at"))
            if deleted_at:
                if _tombstone(conn, "life_sides", sid, uid, deleted_at, now):
                    applied["life_sides"] += 1
                continue
            name = _text(s.get("name"), 80)
            if not name:
                continue
            focus = s.get("focus_status")
            if focus not in ("active", "maintenance", "paused"):
                focus = "active"
            conn.execute(
                """INSERT INTO life_sides
                       (id, user_id, name, color, icon, focus_status, goal_contribution, sort_order, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       name = excluded.name, color = excluded.color, icon = excluded.icon,
                       focus_status = excluded.focus_status,
                       goal_contribution = excluded.goal_contribution,
                       sort_order = excluded.sort_order,
                       updated_at = MAX(life_sides.updated_at, excluded.updated_at)""",
                (
                    sid, uid, name, _text(s.get("color"), 20) or "#C9822B",
                    _text(s.get("icon"), 40) or "layers", focus,
                    _text(s.get("goal_contribution"), 300),
                    _int_or_none(s.get("sort_order")) or 0, _ts(s.get("created_at"), now), now,
                ),
            )
            applied["life_sides"] += 1

        # ---- sections (folders inside a life side) ----
        for sec in payload.sections:
            sid = _text(sec.get("id"), 64) or new_id()
            if not _free(conn, "sections", sid, uid):
                continue
            deleted_at = _int_or_none(sec.get("deleted_at"))
            if deleted_at:
                if _tombstone(conn, "sections", sid, uid, deleted_at, now):
                    applied["sections"] += 1
                continue
            name = _text(sec.get("name"), 80)
            if not name:
                continue
            side_id = _owned(conn, "life_sides", sec.get("life_side_id"), uid)
            if not side_id:
                continue
            conn.execute(
                """INSERT INTO sections
                       (id, user_id, life_side_id, name, icon, color, sort_order,
                        is_collapsed, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       life_side_id = excluded.life_side_id, name = excluded.name,
                       icon = excluded.icon, color = excluded.color,
                       sort_order = excluded.sort_order, is_collapsed = excluded.is_collapsed,
                       updated_at = MAX(sections.updated_at, excluded.updated_at)""",
                (
                    sid, uid, side_id, name, _text(sec.get("icon"), 40),
                    _text(sec.get("color"), 20), _int_or_none(sec.get("sort_order")) or 0,
                    1 if sec.get("is_collapsed") else 0, _ts(sec.get("created_at"), now), now,
                ),
            )
            applied["sections"] += 1

        # ---- goals ----
        for g in payload.goals:
            gid = _text(g.get("id"), 64) or new_id()
            if not _free(conn, "goals", gid, uid):
                continue
            deleted_at = _int_or_none(g.get("deleted_at"))
            if deleted_at:
                if _tombstone(conn, "goals", gid, uid, deleted_at, now):
                    applied["goals"] += 1
                continue
            title = _text(g.get("title"), 200)
            if not title:
                continue
            try:
                progress = max(0.0, min(100.0, float(g.get("progress_pct") or 0)))
            except (TypeError, ValueError):
                progress = 0.0
            horizon = g.get("horizon")
            if horizon not in ("weekly", "monthly", "yearly"):
                horizon = "monthly"
            g_status = "completed" if int(progress) >= 100 or g.get("is_completed") else "active"
            conn.execute(
                """INSERT INTO goals
                       (id, user_id, scope, workspace_id, life_side_id, parent_goal_id,
                        title, description, horizon, target_date, current_value, unit,
                        status, created_at, updated_at)
                   VALUES (?, ?, 'personal', NULL, ?, NULL, ?, ?, ?, ?, ?, '', ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       life_side_id = excluded.life_side_id, title = excluded.title,
                       description = excluded.description, horizon = excluded.horizon,
                       target_date = excluded.target_date, current_value = excluded.current_value,
                       status = excluded.status,
                       updated_at = MAX(goals.updated_at, excluded.updated_at)""",
                (
                    gid, uid, _owned(conn, "life_sides", g.get("life_side_id"), uid), title,
                    _text(g.get("description"), 5000), horizon, g.get("target_date") or None,
                    progress, g_status, _ts(g.get("created_at"), now), now,
                ),
            )
            applied["goals"] += 1

        # ---- habits ----
        for h in payload.habits:
            hid = _text(h.get("id"), 64) or new_id()
            if not _free(conn, "habits", hid, uid):
                continue
            deleted_at = _int_or_none(h.get("deleted_at"))
            if deleted_at:
                if _tombstone(conn, "habits", hid, uid, deleted_at, now):
                    applied["habits"] += 1
                continue
            title = _text(h.get("title"), 200)
            if not title:
                continue
            try:
                target = float(h.get("target_value") or 1)
            except (TypeError, ValueError):
                target = 1.0
            days_mask = _mask_from_days(h.get("days_of_week"))
            conn.execute(
                """INSERT INTO habits
                       (id, user_id, life_side_id, goal_id, title, kind, target_value, unit,
                        days_mask, reminder_time, alarm_enabled, active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       life_side_id = excluded.life_side_id, title = excluded.title,
                       kind = excluded.kind, target_value = excluded.target_value,
                       unit = excluded.unit, days_mask = excluded.days_mask,
                       reminder_time = excluded.reminder_time,
                       alarm_enabled = excluded.alarm_enabled,
                       updated_at = MAX(habits.updated_at, excluded.updated_at)""",
                (
                    hid, uid, _owned(conn, "life_sides", h.get("life_side_id"), uid),
                    _owned(conn, "goals", h.get("linked_goal_id"), uid), title,
                    "numeric" if h.get("kind") == "quantitative" else "boolean", target,
                    _text(h.get("unit"), 40), days_mask,
                    h.get("scheduled_time") or None, 1 if h.get("alarm_enabled") else 0,
                    _ts(h.get("created_at"), now), now,
                ),
            )
            applied["habits"] += 1

        # ---- habit logs ----
        for log in payload.habit_logs:
            habit_id = _owned(conn, "habits", log.get("habit_id"), uid)
            date = _text(log.get("date_iso"), 10)
            if not habit_id or len(date) != 10:
                continue
            state = str(log.get("status") or "done")
            completed = 1 if state == "done" else 0
            try:
                value = float(log.get("value") or (1.0 if completed else 0.0))
            except (TypeError, ValueError):
                value = 0.0
            conn.execute(
                """INSERT INTO habit_logs (id, habit_id, user_id, log_date, value, completed, note, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(habit_id, log_date) DO UPDATE SET
                       value = excluded.value, completed = excluded.completed,
                       note = excluded.note,
                       updated_at = MAX(habit_logs.updated_at, excluded.updated_at)""",
                (new_id(), habit_id, uid, date, value, completed, state, now, now),
            )
            applied["habit_logs"] += 1

        # ---- routines ----
        for r in payload.routines:
            rid = _text(r.get("id"), 64) or new_id()
            if not _free(conn, "routines", rid, uid):
                continue
            deleted_at = _int_or_none(r.get("deleted_at"))
            if deleted_at:
                if _tombstone(conn, "routines", rid, uid, deleted_at, now):
                    applied["routines"] += 1
                continue
            title = _text(r.get("title"), 200)
            if not title:
                continue
            conn.execute(
                """INSERT INTO routines
                       (id, user_id, life_side_id, title, description, start_time, duration_min,
                        days_mask, alarm_enabled, active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, 1, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       life_side_id = excluded.life_side_id, title = excluded.title,
                       start_time = excluded.start_time, duration_min = excluded.duration_min,
                       days_mask = excluded.days_mask, alarm_enabled = excluded.alarm_enabled,
                       updated_at = MAX(routines.updated_at, excluded.updated_at)""",
                (
                    rid, uid, _owned(conn, "life_sides", r.get("life_side_id"), uid), title,
                    r.get("start_time") or "09:00",
                    _int_or_none(r.get("duration_minutes")) or 30,
                    _mask_from_days(r.get("days_of_week")),
                    1 if r.get("alarm_enabled") else 0, _ts(r.get("created_at"), now), now,
                ),
            )
            applied["routines"] += 1

        # ---- tasks ----
        for t in payload.tasks:
            title = _text(t.get("title"), 300)
            if not title:
                continue
            tid = _text(t.get("id"), 64) or new_id()
            if not _free(conn, "tasks", tid, uid):
                continue
            deleted_at = _int_or_none(t.get("deleted_at"))
            if deleted_at:
                conn.execute(
                    "UPDATE tasks SET deleted_at = ?, updated_at = MAX(updated_at, ?) "
                    "WHERE id = ? AND user_id = ?",
                    (deleted_at, now, tid, uid),
                )
                applied["tasks"] += 1
                continue
            status = t.get("status")
            if status not in ("todo", "in_progress", "done", "failed"):
                status = "todo"
            priority = t.get("priority")
            if priority not in ("none", "low", "medium", "high", "urgent"):
                priority = "none"
            subtasks = t.get("subtasks") if isinstance(t.get("subtasks"), list) else []
            duration = _int_or_none(t.get("duration_minutes"))
            conn.execute(
                """INSERT INTO tasks (
                       id, user_id, workspace_id, life_side_id, section_id, goal_id,
                       goal_impact, routine_id, group_name, title, description, status,
                       priority, scheduled_date, start_time, duration_min, reminder_at,
                       alarm_enabled, check_in_prompt, recurrence_rule, subtasks_json,
                       assignee_id, created_by, created_at, updated_at, deleted_at
                   ) VALUES (?, ?, ?, ?, ?, ?, 1, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                             NULL, NULL, ?, ?, ?, ?, ?, NULL)
                   ON CONFLICT(id) DO UPDATE SET
                       workspace_id = excluded.workspace_id,
                       life_side_id = excluded.life_side_id,
                       section_id = excluded.section_id,
                       goal_id = excluded.goal_id,
                       title = excluded.title, description = excluded.description,
                       status = excluded.status, priority = excluded.priority,
                       scheduled_date = excluded.scheduled_date,
                       start_time = excluded.start_time, duration_min = excluded.duration_min,
                       alarm_enabled = excluded.alarm_enabled,
                       subtasks_json = excluded.subtasks_json,
                       assignee_id = excluded.assignee_id,
                       updated_at = MAX(tasks.updated_at, excluded.updated_at)""",
                (
                    tid, uid,
                    _owned_workspace(conn, t.get("workspace_id"), uid),
                    _owned(conn, "life_sides", t.get("life_side_id"), uid),
                    _owned(conn, "sections", t.get("section_id"), uid),
                    _owned(conn, "goals", t.get("linked_goal_id"), uid),
                    _text(t.get("goal_impact"), 300),
                    title,
                    _text(t.get("description"), 5000),
                    status, priority,
                    _text(t.get("scheduled_date"), 10) or None,
                    t.get("start_time") or None, duration, None,
                    1 if t.get("alarm_enabled") else 0,
                    _json.dumps(subtasks, ensure_ascii=False),
                    _owned(conn, "users", t.get("assignee_id"), uid),
                    uid, _ts(t.get("created_at"), now), now,
                ),
            )
            applied["tasks"] += 1

    return {"server_time": now, "applied": applied}


def _mask_from_days(days) -> int:
    """Saturday-first weekday list -> bitmask (bit 0 = Saturday)."""
    if not isinstance(days, list):
        return 127
    mask = 0
    for d in days:
        if isinstance(d, int) and 0 <= d <= 6:
            mask |= 1 << d
    return mask


# ---- row -> client model mappers ----
# The web client stores ISO dates and Jalali-friendly field names. These mappers
# keep the REST schema unchanged while making /api/sync/pull directly mergeable.

_STATUS_FROM_LOG = {"done": "done", "partial": "partial", "skipped": "skipped", "missed": "missed"}


def _tombstone(conn, table: str, row_id: str, uid: str, deleted_at: int, now: int) -> bool:
    cur = conn.execute(
        f"UPDATE {table} SET deleted_at = ?, updated_at = MAX(updated_at, ?) "
        f"WHERE id = ? AND user_id = ?",
        (deleted_at, now, row_id, uid),
    )
    return cur.rowcount > 0


def _days_from_mask(mask) -> list[int]:
    mask = int(mask or 127)
    return [d for d in range(7) if mask & (1 << d)]


def _client_task(r: dict) -> dict:
    try:
        subtasks = _json.loads(r.get("subtasks_json") or "[]")
    except (TypeError, ValueError):
        subtasks = []
    return {
        "id": r["id"],
        "life_side_id": r.get("life_side_id") or "",
        "section_id": r.get("section_id"),
        "linked_goal_id": r.get("goal_id"),
        "workspace_id": r.get("workspace_id"),
        "assignee_id": r.get("assignee_id"),
        "title": r["title"],
        "description": r.get("description") or "",
        "goal_impact": r.get("group_name") or "",
        "status": r.get("status") or "todo",
        "priority": r.get("priority") or "none",
        "scheduled_date": r.get("scheduled_date") or "",
        "start_time": r.get("start_time"),
        "end_time": None,
        "duration_minutes": r.get("duration_min"),
        "alarm_enabled": bool(r.get("alarm_enabled")),
        "subtasks": subtasks if isinstance(subtasks, list) else [],
        "is_shared": bool(r.get("workspace_id")),
        "position": 0,
        "estimated_minutes": None,
        "failure_reason": None,
        "completed_at": None,
        "updated_at": r["updated_at"],
        "deleted_at": r.get("deleted_at"),
    }


def _client_life_side(r: dict) -> dict:
    return {
        "id": r["id"],
        "name": r["name"],
        "icon": r.get("icon") or "layers",
        "color": r.get("color") or "#C9822B",
        "focus_status": r.get("focus_status") or "active",
        "goal_contribution": r.get("goal_contribution") or "",
        "sort_order": r.get("sort_order") or 0,
        "workspace_id": None,
        "updated_at": r["updated_at"],
        "deleted_at": r.get("deleted_at"),
    }


def _client_section(r: dict) -> dict:
    return {
        "id": r["id"],
        "life_side_id": r.get("life_side_id") or "",
        "name": r["name"],
        "sort_order": r.get("sort_order") or 0,
        "is_collapsed": bool(r.get("is_collapsed")),
        "icon": r.get("icon") or "",
        "color": r.get("color") or "",
        "updated_at": r["updated_at"],
        "deleted_at": r.get("deleted_at"),
    }


def _client_goal(r: dict) -> dict:
    horizon = r.get("horizon") or "monthly"
    if horizon == "quarterly":
        horizon = "monthly"
    elif horizon == "long_term":
        horizon = "yearly"
    try:
        progress = int(max(0.0, min(100.0, float(r.get("current_value") or 0))))
    except (TypeError, ValueError):
        progress = 0
    return {
        "id": r["id"],
        "life_side_id": r.get("life_side_id") or "",
        "parent_goal_id": r.get("parent_goal_id"),
        "title": r["title"],
        "description": r.get("description") or "",
        "horizon": horizon,
        "scope": "personal",
        "period_label": "",
        "target_date": r.get("target_date"),
        "progress_pct": progress,
        "is_completed": r.get("status") == "completed" or progress >= 100,
        "updated_at": r["updated_at"],
        "deleted_at": r.get("deleted_at"),
    }


def _client_habit(r: dict) -> dict:
    return {
        "id": r["id"],
        "life_side_id": r.get("life_side_id") or "",
        "section_id": None,
        "linked_goal_id": r.get("goal_id"),
        "title": r["title"],
        "kind": "quantitative" if r.get("kind") in ("numeric", "duration") else "boolean",
        "target_value": float(r.get("target_value") or 1),
        "unit": r.get("unit") or "",
        "scheduled_time": r.get("reminder_time"),
        "alarm_enabled": bool(r.get("alarm_enabled")),
        "days_of_week": _days_from_mask(r.get("days_mask")),
        "updated_at": r["updated_at"],
        "deleted_at": r.get("deleted_at"),
    }


def _client_habit_log(r: dict) -> dict:
    state = r.get("note") if r.get("note") in _STATUS_FROM_LOG else None
    if not state:
        state = "done" if r.get("completed") else "pending"
    return {
        "id": r["id"],
        "habit_id": r["habit_id"],
        "date_iso": r["log_date"],
        "status": state,
        "value": float(r.get("value") or 0),
        "note": None,
        "updated_at": r.get("updated_at") or r["created_at"],
        "deleted_at": None,
    }


def _client_routine(r: dict) -> dict:
    return {
        "id": r["id"],
        "life_side_id": r.get("life_side_id") or "",
        "section_id": None,
        "title": r["title"],
        "start_time": r.get("start_time") or "09:00",
        "duration_minutes": r.get("duration_min") or 30,
        "days_of_week": _days_from_mask(r.get("days_mask")),
        "alarm_enabled": bool(r.get("alarm_enabled")),
        "updated_at": r["updated_at"],
        "deleted_at": r.get("deleted_at"),
    }
