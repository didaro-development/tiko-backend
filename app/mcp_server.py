"""Tiko MCP server using the official Python `mcp` SDK (FastMCP).

Supports:
- Streamable HTTP mounted at `/mcp` in `app/main.py`
- Stdio transport via `python -m app.mcp_server`
"""
from __future__ import annotations

import json
import os
from datetime import date, timedelta
from typing import Any

from mcp.server.fastmcp import FastMCP

from .db import connect, init_db, new_id, now_ms
from .security import hash_api_key

mcp = FastMCP("Tiko")


def _active_user_id() -> str:
    """Resolve the active user for MCP calls from TIKO_MCP_API_KEY or first user."""
    raw_key = os.getenv("TIKO_MCP_API_KEY")
    with connect() as conn:
        if raw_key:
            row = conn.execute(
                "SELECT user_id FROM api_keys WHERE key_hash = ? AND revoked_at IS NULL",
                (hash_api_key(raw_key),),
            ).fetchone()
            if row:
                return row["user_id"]
        raise ValueError("Set TIKO_MCP_API_KEY to a valid Tiko API key to use MCP tools")


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


# =============================================================================
# Resources
# =============================================================================

@mcp.resource("tiko://today")
def resource_today() -> str:
    """Today's scheduled tasks, active habits, and routines."""
    return get_daily_plan()


@mcp.resource("tiko://inbox")
def resource_inbox() -> str:
    """Unscheduled inbox tasks."""
    return list_inbox()


@mcp.resource("tiko://life-sides")
def resource_life_sides() -> str:
    """User's life sides and focus statuses."""
    return list_life_sides()


@mcp.resource("tiko://goals")
def resource_goals() -> str:
    """User's active and historical goals."""
    return list_goals()


@mcp.resource("tiko://habits")
def resource_habits() -> str:
    """User's tracked habits."""
    return list_habits()


@mcp.resource("tiko://routines")
def resource_routines() -> str:
    """User's daily and weekly routines."""
    return list_routines()


@mcp.resource("tiko://family/overview")
def resource_family_overview() -> str:
    """Overview of family workspaces and adherence."""
    return get_family_adherence()


@mcp.resource("tiko://analytics/summary")
def resource_analytics_summary() -> str:
    """High-level analytics summary of tasks, goals, and habits."""
    return get_analytics_report()


# =============================================================================
# Tools
# =============================================================================

@mcp.tool()
def get_daily_plan(target_date: str | None = None) -> str:
    """Get tasks, active habits, and routines for a given ISO date (defaults to today)."""
    uid = _active_user_id()
    day = target_date or date.today().isoformat()
    with connect() as conn:
        tasks = [
            dict(r)
            for r in conn.execute(
                """SELECT * FROM tasks
                   WHERE user_id = ? AND scheduled_date = ? AND deleted_at IS NULL
                   ORDER BY start_time, created_at""",
                (uid, day),
            ).fetchall()
        ]
        habits = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM habits WHERE user_id = ? AND active = 1 ORDER BY created_at",
                (uid,),
            ).fetchall()
        ]
        routines = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM routines WHERE user_id = ? AND active = 1 ORDER BY start_time, created_at",
                (uid,),
            ).fetchall()
        ]
    return _json({"date": day, "tasks": tasks, "habits": habits, "routines": routines})


@mcp.tool()
def list_tasks(status: str | None = None, scheduled_date: str | None = None) -> str:
    """List personal tasks with optional status and scheduled_date filters."""
    uid = _active_user_id()
    clauses = ["user_id = ?", "deleted_at IS NULL"]
    params: list[Any] = [uid]
    if status:
        clauses.append("status = ?")
        params.append(status)
    if scheduled_date:
        clauses.append("scheduled_date = ?")
        params.append(scheduled_date)
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM tasks WHERE {' AND '.join(clauses)} ORDER BY created_at DESC",
                params,
            ).fetchall()
        ]
    return _json({"tasks": rows})


@mcp.tool()
def list_inbox() -> str:
    """List unscheduled inbox tasks."""
    uid = _active_user_id()
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """SELECT * FROM tasks
                   WHERE user_id = ? AND scheduled_date IS NULL AND deleted_at IS NULL
                   ORDER BY created_at DESC""",
                (uid,),
            ).fetchall()
        ]
    return _json({"inbox": rows})


@mcp.tool()
def create_task(
    title: str,
    description: str = "",
    priority: str = "none",
    scheduled_date: str | None = None,
    start_time: str | None = None,
    duration_min: int | None = None,
    life_side_id: str | None = None,
    goal_id: str | None = None,
) -> str:
    """Create a new personal task."""
    uid = _active_user_id()
    tid = new_id()
    now = now_ms()
    with connect() as conn:
        conn.execute(
            """INSERT INTO tasks (
                   id, user_id, life_side_id, goal_id, title, description, status,
                   priority, scheduled_date, start_time, duration_min, created_by,
                   created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, 'todo', ?, ?, ?, ?, ?, ?, ?)""",
            (
                tid, uid, life_side_id, goal_id, title.strip(), description,
                priority, scheduled_date, start_time, duration_min, uid, now, now,
            ),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
    return _json(dict(row))


@mcp.tool()
def update_task(
    task_id: str,
    title: str | None = None,
    description: str | None = None,
    status: str | None = None,
    priority: str | None = None,
    scheduled_date: str | None = None,
    start_time: str | None = None,
    duration_min: int | None = None,
) -> str:
    """Update fields on an existing task."""
    uid = _active_user_id()
    fields = {
        k: v
        for k, v in {
            "title": title.strip() if title is not None else None,
            "description": description,
            "status": status,
            "priority": priority,
            "scheduled_date": scheduled_date,
            "start_time": start_time,
            "duration_min": duration_min,
        }.items()
        if v is not None
    }
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM tasks WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
            (task_id, uid),
        ).fetchone()
        if not existing:
            return _json({"error": "Task not found"})
        if fields:
            assignments = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE tasks SET {assignments}, updated_at = ? WHERE id = ?",
                list(fields.values()) + [now_ms(), task_id],
            )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _json(dict(row))


@mcp.tool()
def add_subtasks(task_id: str, subtasks: list[str]) -> str:
    """Append checklist subtasks to a task."""
    uid = _active_user_id()
    with connect() as conn:
        row = conn.execute(
            "SELECT subtasks_json FROM tasks WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
            (task_id, uid),
        ).fetchone()
        if not row:
            return _json({"error": "Task not found"})
        current = json.loads(row["subtasks_json"] or "[]")
        for s in subtasks:
            if s.strip():
                current.append({"id": new_id(), "title": s.strip(), "done": False})
        conn.execute(
            "UPDATE tasks SET subtasks_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(current), now_ms(), task_id),
        )
    return _json({"task_id": task_id, "subtasks": current})


@mcp.tool()
def schedule_day_plan(target_date: str, blocks: list[dict[str, Any]]) -> str:
    """Schedule a list of task blocks ({task_id, start_time, duration_min}) on target_date."""
    uid = _active_user_id()
    now = now_ms()
    updated = 0
    with connect() as conn:
        for b in blocks:
            tid = b.get("task_id")
            if not tid:
                continue
            cur = conn.execute(
                """UPDATE tasks
                   SET scheduled_date = ?, start_time = ?, duration_min = ?, updated_at = ?
                   WHERE id = ? AND user_id = ? AND deleted_at IS NULL""",
                (target_date, b.get("start_time"), b.get("duration_min"), now, tid, uid),
            )
            updated += cur.rowcount
    return _json({"date": target_date, "scheduled_count": updated})


@mcp.tool()
def triage_failed_task(task_id: str, action: str, new_date: str | None = None, note: str = "") -> str:
    """Triage a failed/overdue task: action in ('moved_tomorrow','rescheduled','completed','deleted')."""
    uid = _active_user_id()
    now = now_ms()
    resolved_date = new_date
    with connect() as conn:
        task = conn.execute(
            "SELECT id FROM tasks WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
            (task_id, uid),
        ).fetchone()
        if not task:
            return _json({"error": "Task not found"})
        if action == "moved_tomorrow":
            resolved_date = (date.today() + timedelta(days=1)).isoformat()
            conn.execute(
                "UPDATE tasks SET scheduled_date = ?, status = 'todo', updated_at = ? WHERE id = ?",
                (resolved_date, now, task_id),
            )
        elif action == "rescheduled" and resolved_date:
            conn.execute(
                "UPDATE tasks SET scheduled_date = ?, status = 'todo', updated_at = ? WHERE id = ?",
                (resolved_date, now, task_id),
            )
        elif action == "completed":
            conn.execute(
                "UPDATE tasks SET status = 'done', updated_at = ? WHERE id = ?",
                (now, task_id),
            )
        elif action == "deleted":
            conn.execute(
                "UPDATE tasks SET deleted_at = ?, updated_at = ? WHERE id = ?",
                (now, now, task_id),
            )
        log_id = new_id()
        conn.execute(
            """INSERT INTO task_triage_logs (id, task_id, user_id, action, note, new_date, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (log_id, task_id, uid, action, note, resolved_date, now),
        )
    return _json({"log_id": log_id, "task_id": task_id, "action": action, "new_date": resolved_date})


@mcp.tool()
def list_life_sides() -> str:
    """List all life sides for the active user."""
    uid = _active_user_id()
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM life_sides WHERE user_id = ? ORDER BY sort_order, created_at",
                (uid,),
            ).fetchall()
        ]
    return _json({"life_sides": rows})


@mcp.tool()
def upsert_life_side(
    name: str,
    color: str = "#6366f1",
    icon: str = "circle",
    focus_status: str = "active",
    side_id: str | None = None,
) -> str:
    """Create or update a life side."""
    uid = _active_user_id()
    sid = side_id or new_id()
    now = now_ms()
    with connect() as conn:
        conn.execute(
            """INSERT INTO life_sides (id, user_id, name, color, icon, focus_status, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   name = excluded.name,
                   color = excluded.color,
                   icon = excluded.icon,
                   focus_status = excluded.focus_status,
                   updated_at = excluded.updated_at""",
            (sid, uid, name.strip(), color, icon, focus_status, now, now),
        )
        row = conn.execute("SELECT * FROM life_sides WHERE id = ?", (sid,)).fetchone()
    return _json(dict(row))


@mcp.tool()
def list_goals() -> str:
    """List all goals for the active user."""
    uid = _active_user_id()
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM goals WHERE user_id = ? ORDER BY created_at DESC",
                (uid,),
            ).fetchall()
        ]
    return _json({"goals": rows})


@mcp.tool()
def create_goal(
    title: str,
    horizon: str = "quarterly",
    target_date: str | None = None,
    life_side_id: str | None = None,
    description: str = "",
) -> str:
    """Create a new personal goal."""
    uid = _active_user_id()
    gid = new_id()
    now = now_ms()
    with connect() as conn:
        conn.execute(
            """INSERT INTO goals (
                   id, user_id, scope, life_side_id, title, description,
                   horizon, target_date, status, created_at, updated_at
               ) VALUES (?, ?, 'personal', ?, ?, ?, ?, ?, 'active', ?, ?)""",
            (gid, uid, life_side_id, title.strip(), description, horizon, target_date, now, now),
        )
        row = conn.execute("SELECT * FROM goals WHERE id = ?", (gid,)).fetchone()
    return _json(dict(row))


@mcp.tool()
def link_task_to_goal(task_id: str, goal_id: str, goal_impact: float = 1.0) -> str:
    """Link an existing task to a goal with an impact weight."""
    uid = _active_user_id()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET goal_id = ?, goal_impact = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            (goal_id, goal_impact, now_ms(), task_id, uid),
        )
        if cur.rowcount == 0:
            return _json({"error": "Task not found"})
    return _json({"task_id": task_id, "goal_id": goal_id, "goal_impact": goal_impact})


@mcp.tool()
def list_habits() -> str:
    """List all habits for the active user."""
    uid = _active_user_id()
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM habits WHERE user_id = ? ORDER BY created_at",
                (uid,),
            ).fetchall()
        ]
    return _json({"habits": rows})


@mcp.tool()
def create_habit(
    title: str,
    kind: str = "boolean",
    target_value: float = 1.0,
    unit: str = "",
    frequency_type: str = "daily",
    goal_id: str | None = None,
) -> str:
    """Create a new habit."""
    uid = _active_user_id()
    hid = new_id()
    now = now_ms()
    with connect() as conn:
        conn.execute(
            """INSERT INTO habits (
                   id, user_id, goal_id, title, kind, target_value, unit,
                   frequency_type, days_mask, target_per_week, active, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 127, 7, 1, ?, ?)""",
            (hid, uid, goal_id, title.strip(), kind, target_value, unit, frequency_type, now, now),
        )
        row = conn.execute("SELECT * FROM habits WHERE id = ?", (hid,)).fetchone()
    return _json(dict(row))


@mcp.tool()
def log_habit(habit_id: str, log_date: str | None = None, value: float = 1.0, completed: bool = True, note: str = "") -> str:
    """Log completion for a habit on an ISO date (defaults to today)."""
    uid = _active_user_id()
    day = log_date or date.today().isoformat()
    now = now_ms()
    lid = new_id()
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM habits WHERE id = ? AND user_id = ?", (habit_id, uid)
        ).fetchone()
        if not existing:
            return _json({"error": "Habit not found"})
        conn.execute(
            """INSERT INTO habit_logs (id, habit_id, user_id, log_date, value, completed, note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(habit_id, log_date) DO UPDATE SET
                   value = excluded.value,
                   completed = excluded.completed,
                   note = excluded.note""",
            (lid, habit_id, uid, day, value, int(completed), note, now),
        )
        row = conn.execute(
            "SELECT * FROM habit_logs WHERE habit_id = ? AND log_date = ?",
            (habit_id, day),
        ).fetchone()
    return _json(dict(row))


@mcp.tool()
def list_routines() -> str:
    """List all routines for the active user."""
    uid = _active_user_id()
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM routines WHERE user_id = ? ORDER BY start_time, created_at",
                (uid,),
            ).fetchall()
        ]
    return _json({"routines": rows})


@mcp.tool()
def create_routine(
    title: str,
    start_time: str | None = None,
    duration_min: int | None = None,
    description: str = "",
) -> str:
    """Create a new routine."""
    uid = _active_user_id()
    rid = new_id()
    now = now_ms()
    with connect() as conn:
        conn.execute(
            """INSERT INTO routines (
                   id, user_id, title, description, start_time, duration_min,
                   days_mask, active, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, 127, 1, ?, ?)""",
            (rid, uid, title.strip(), description, start_time, duration_min, now, now),
        )
        row = conn.execute("SELECT * FROM routines WHERE id = ?", (rid,)).fetchone()
    return _json(dict(row))


@mcp.tool()
def get_failed_tasks() -> str:
    """List tasks marked as failed for triage."""
    uid = _active_user_id()
    with connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM tasks WHERE user_id = ? AND status = 'failed' AND deleted_at IS NULL ORDER BY updated_at DESC",
                (uid,),
            ).fetchall()
        ]
    return _json({"failed_tasks": rows})


@mcp.tool()
def get_analytics_report() -> str:
    """Return a summary report of tasks, goals, and habits."""
    uid = _active_user_id()
    today = date.today().isoformat()
    with connect() as conn:
        task_stats = conn.execute(
            """SELECT
                   COUNT(*) AS total,
                   SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done,
                   SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed
               FROM tasks WHERE user_id = ? AND deleted_at IS NULL""",
            (uid,),
        ).fetchone()
        goals_active = conn.execute(
            "SELECT COUNT(*) AS c FROM goals WHERE user_id = ? AND status = 'active'",
            (uid,),
        ).fetchone()["c"]
        habits_today = conn.execute(
            "SELECT COUNT(*) AS c FROM habit_logs WHERE user_id = ? AND log_date = ? AND completed = 1",
            (uid, today),
        ).fetchone()["c"]
    total = task_stats["total"] or 0
    done = task_stats["done"] or 0
    rate = round((done / total) * 100, 1) if total > 0 else 0.0
    return _json({
        "date": today,
        "tasks_total": total,
        "tasks_done": done,
        "tasks_failed": task_stats["failed"] or 0,
        "completion_rate": rate,
        "active_goals": goals_active,
        "habits_completed_today": habits_today,
    })


@mcp.tool()
def get_family_adherence(workspace_id: str | None = None) -> str:
    """Return task adherence stats for family workspaces."""
    uid = _active_user_id()
    with connect() as conn:
        if workspace_id:
            workspaces = conn.execute(
                """SELECT w.id, w.name FROM workspaces w
                   JOIN workspace_members m ON m.workspace_id = w.id
                   WHERE w.id = ? AND m.user_id = ? AND w.kind = 'family'""",
                (workspace_id, uid),
            ).fetchall()
        else:
            workspaces = conn.execute(
                """SELECT w.id, w.name FROM workspaces w
                   JOIN workspace_members m ON m.workspace_id = w.id
                   WHERE m.user_id = ? AND w.kind = 'family'""",
                (uid,),
            ).fetchall()
        out = []
        for w in workspaces:
            stats = conn.execute(
                """SELECT COUNT(*) AS total,
                          SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done
                   FROM tasks WHERE workspace_id = ? AND deleted_at IS NULL""",
                (w["id"],),
            ).fetchone()
            total = stats["total"] or 0
            done = stats["done"] or 0
            out.append({
                "workspace_id": w["id"],
                "name": w["name"],
                "total_tasks": total,
                "completed_tasks": done,
                "adherence_rate": round((done / total) * 100, 1) if total > 0 else 100.0,
            })
    return _json({"family_workspaces": out})


@mcp.tool()
def create_family_task(
    workspace_id: str,
    title: str,
    assignee_id: str | None = None,
    scheduled_date: str | None = None,
    priority: str = "medium",
) -> str:
    """Create a shared task inside a family or organization workspace."""
    uid = _active_user_id()
    tid = new_id()
    now = now_ms()
    with connect() as conn:
        member = conn.execute(
            "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, uid),
        ).fetchone()
        if not member:
            return _json({"error": "Not a member of this workspace"})
        conn.execute(
            """INSERT INTO tasks (
                   id, user_id, workspace_id, title, status, priority,
                   scheduled_date, assignee_id, created_by, created_at, updated_at
               ) VALUES (?, ?, ?, ?, 'todo', ?, ?, ?, ?, ?, ?)""",
            (tid, uid, workspace_id, title.strip(), priority, scheduled_date, assignee_id, uid, now, now),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
    return _json(dict(row))


@mcp.tool()
def analyze_goal_alignment() -> str:
    """Measure how many active tasks are linked to goals versus unaligned."""
    uid = _active_user_id()
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE user_id = ? AND deleted_at IS NULL",
            (uid,),
        ).fetchone()["c"]
        linked = conn.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE user_id = ? AND goal_id IS NOT NULL AND deleted_at IS NULL",
            (uid,),
        ).fetchone()["c"]
    pct = round((linked / total) * 100, 1) if total > 0 else 0.0
    return _json({
        "total_tasks": total,
        "goal_linked_tasks": linked,
        "unlinked_tasks": total - linked,
        "alignment_percent": pct,
    })


# =============================================================================
# Prompts
# =============================================================================

@mcp.prompt()
def plan_my_day() -> str:
    """Generate a focused daily plan from today's tasks, routines, and habits."""
    return (
        "Read tiko://today and tiko://inbox. Propose a realistic time-blocked schedule "
        "for today prioritizing high-impact goal-linked tasks and active routines."
    )


@mcp.prompt()
def end_of_day_triage() -> str:
    """Run an end-of-day review and triage incomplete or failed tasks."""
    return (
        "Call get_failed_tasks and read tiko://today. For each unfinished task, recommend "
        "one triage action: moved_tomorrow, rescheduled, completed, or deleted."
    )


@mcp.prompt()
def weekly_life_review() -> str:
    """Perform a weekly life balance and goal alignment review."""
    return (
        "Read tiko://life-sides, tiko://goals, and tiko://analytics/summary, and call "
        "analyze_goal_alignment. Summarize progress, neglected life sides, and next week's top 3 priorities."
    )


@mcp.prompt()
def habit_recovery_coach() -> str:
    """Coach the user back on track with missed habits."""
    return (
        "Read tiko://habits and tiko://analytics/summary. Identify friction points and "
        "suggest the smallest viable daily version of each struggling habit."
    )


@mcp.prompt()
def family_sync_checkin() -> str:
    """Summarize shared family workspace tasks and adherence."""
    return (
        "Read tiko://family/overview and call get_family_adherence. Highlight completed "
        "shared responsibilities, overdue items, and balanced reassignments."
    )


if __name__ == "__main__":
    init_db()
    mcp.run(transport="stdio")
