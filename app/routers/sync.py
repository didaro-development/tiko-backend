"""Delta sync router for offline-first clients."""
from __future__ import annotations

from fastapi import APIRouter, Query

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser
from ..schemas import SyncPushRequest

router = APIRouter(prefix="/api/sync", tags=["sync"])


@router.get("/pull")
def sync_pull(user: CurrentUser, since: int = Query(default=0, ge=0)):
    server_time = now_ms()
    with connect() as conn:
        tasks = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM tasks WHERE user_id = ? AND updated_at > ? ORDER BY updated_at",
                (user["id"], since),
            ).fetchall()
        ]
        life_sides = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM life_sides WHERE user_id = ? AND updated_at > ? ORDER BY updated_at",
                (user["id"], since),
            ).fetchall()
        ]
        goals = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM goals WHERE user_id = ? AND updated_at > ? ORDER BY updated_at",
                (user["id"], since),
            ).fetchall()
        ]
        habits = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM habits WHERE user_id = ? AND updated_at > ? ORDER BY updated_at",
                (user["id"], since),
            ).fetchall()
        ]
        routines = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM routines WHERE user_id = ? AND updated_at > ? ORDER BY updated_at",
                (user["id"], since),
            ).fetchall()
        ]
    return {
        "server_time": server_time,
        "since": since,
        "tasks": tasks,
        "life_sides": life_sides,
        "goals": goals,
        "habits": habits,
        "routines": routines,
    }


@router.post("/push")
def sync_push(payload: SyncPushRequest, user: CurrentUser):
    now = now_ms()
    applied = {"tasks": 0, "life_sides": 0, "goals": 0, "habits": 0, "routines": 0}
    with connect() as conn:
        for t in payload.tasks:
            title = (t.get("title") or "").strip()
            if not title:
                continue
            tid = t.get("id") or new_id()
            conn.execute(
                """INSERT INTO tasks (
                       id, user_id, workspace_id, life_side_id, section_id, goal_id,
                       goal_impact, routine_id, group_name, title, description, status,
                       priority, scheduled_date, start_time, duration_min, reminder_at,
                       alarm_enabled, check_in_prompt, recurrence_rule, subtasks_json,
                       assignee_id, created_by, created_at, updated_at, deleted_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       title = excluded.title,
                       description = excluded.description,
                       status = excluded.status,
                       priority = excluded.priority,
                       scheduled_date = excluded.scheduled_date,
                       start_time = excluded.start_time,
                       duration_min = excluded.duration_min,
                       updated_at = excluded.updated_at,
                       deleted_at = excluded.deleted_at
                   WHERE tasks.user_id = excluded.user_id""",
                (
                    tid, user["id"], t.get("workspace_id"), t.get("life_side_id"),
                    t.get("section_id"), t.get("goal_id"), t.get("goal_impact", 1),
                    t.get("routine_id"), t.get("group_name", ""), title,
                    t.get("description", ""), t.get("status", "todo"),
                    t.get("priority", "none"), t.get("scheduled_date"),
                    t.get("start_time"), t.get("duration_min"), t.get("reminder_at"),
                    int(bool(t.get("alarm_enabled", False))), t.get("check_in_prompt"),
                    t.get("recurrence_rule"), t.get("subtasks_json", "[]"),
                    t.get("assignee_id"), user["id"], t.get("created_at", now),
                    now, t.get("deleted_at"),
                ),
            )
            applied["tasks"] += 1

        for s in payload.life_sides:
            name = (s.get("name") or "").strip()
            if not name:
                continue
            sid = s.get("id") or new_id()
            conn.execute(
                """INSERT INTO life_sides (id, user_id, name, color, icon, focus_status, sort_order, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       name = excluded.name,
                       color = excluded.color,
                       icon = excluded.icon,
                       focus_status = excluded.focus_status,
                       sort_order = excluded.sort_order,
                       updated_at = excluded.updated_at
                   WHERE life_sides.user_id = excluded.user_id""",
                (
                    sid, user["id"], name, s.get("color", "#6366f1"),
                    s.get("icon", "circle"), s.get("focus_status", "active"),
                    s.get("sort_order", 0), s.get("created_at", now), now,
                ),
            )
            applied["life_sides"] += 1

        for g in payload.goals:
            title = (g.get("title") or "").strip()
            if not title:
                continue
            gid = g.get("id") or new_id()
            conn.execute(
                """INSERT INTO goals (
                       id, user_id, scope, workspace_id, life_side_id, parent_goal_id,
                       title, description, horizon, target_date, target_value, current_value,
                       unit, status, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       title = excluded.title,
                       description = excluded.description,
                       current_value = excluded.current_value,
                       status = excluded.status,
                       updated_at = excluded.updated_at
                   WHERE goals.user_id = excluded.user_id""",
                (
                    gid, user["id"], g.get("scope", "personal"), g.get("workspace_id"),
                    g.get("life_side_id"), g.get("parent_goal_id"), title,
                    g.get("description", ""), g.get("horizon", "quarterly"),
                    g.get("target_date"), g.get("target_value"), g.get("current_value", 0),
                    g.get("unit", ""), g.get("status", "active"), g.get("created_at", now), now,
                ),
            )
            applied["goals"] += 1

        for h in payload.habits:
            title = (h.get("title") or "").strip()
            if not title:
                continue
            hid = h.get("id") or new_id()
            conn.execute(
                """INSERT INTO habits (
                       id, user_id, life_side_id, goal_id, title, kind, target_value, unit,
                       frequency_type, days_mask, target_per_week, reminder_time,
                       alarm_enabled, active, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       title = excluded.title,
                       active = excluded.active,
                       updated_at = excluded.updated_at
                   WHERE habits.user_id = excluded.user_id""",
                (
                    hid, user["id"], h.get("life_side_id"), h.get("goal_id"), title,
                    h.get("kind", "boolean"), h.get("target_value", 1), h.get("unit", ""),
                    h.get("frequency_type", "daily"), h.get("days_mask", 127),
                    h.get("target_per_week", 7), h.get("reminder_time"),
                    int(bool(h.get("alarm_enabled", False))), int(bool(h.get("active", True))),
                    h.get("created_at", now), now,
                ),
            )
            applied["habits"] += 1

        for r in payload.routines:
            title = (r.get("title") or "").strip()
            if not title:
                continue
            rid = r.get("id") or new_id()
            conn.execute(
                """INSERT INTO routines (
                       id, user_id, life_side_id, title, description, start_time, duration_min,
                       days_mask, reminder_time, alarm_enabled, active, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       title = excluded.title,
                       active = excluded.active,
                       updated_at = excluded.updated_at
                   WHERE routines.user_id = excluded.user_id""",
                (
                    rid, user["id"], r.get("life_side_id"), title, r.get("description", ""),
                    r.get("start_time"), r.get("duration_min"), r.get("days_mask", 127),
                    r.get("reminder_time"), int(bool(r.get("alarm_enabled", False))),
                    int(bool(r.get("active", True))), r.get("created_at", now), now,
                ),
            )
            applied["routines"] += 1

    return {"server_time": now, "applied": applied}
