"""Analytics summary router."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter

from ..db import connect
from ..deps import CurrentUser

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/summary")
def analytics_summary(user: CurrentUser):
    today = date.today().isoformat()
    with connect() as conn:
        task_stats = conn.execute(
            """SELECT
                   COUNT(*) AS total,
                   SUM(CASE WHEN status = 'todo' THEN 1 ELSE 0 END) AS todo,
                   SUM(CASE WHEN status = 'in_progress' THEN 1 ELSE 0 END) AS in_progress,
                   SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done,
                   SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
                   SUM(CASE WHEN scheduled_date = ? THEN 1 ELSE 0 END) AS today_total,
                   SUM(CASE WHEN scheduled_date IS NULL THEN 1 ELSE 0 END) AS inbox_total
               FROM tasks
               WHERE user_id = ? AND deleted_at IS NULL""",
            (today, user["id"]),
        ).fetchone()

        goals_total = conn.execute(
            "SELECT COUNT(*) AS c FROM goals WHERE user_id = ?", (user["id"],)
        ).fetchone()["c"]
        goals_active = conn.execute(
            "SELECT COUNT(*) AS c FROM goals WHERE user_id = ? AND status = 'active'",
            (user["id"],),
        ).fetchone()["c"]

        habits_active = conn.execute(
            "SELECT COUNT(*) AS c FROM habits WHERE user_id = ? AND active = 1",
            (user["id"],),
        ).fetchone()["c"]
        habits_logged_today = conn.execute(
            "SELECT COUNT(*) AS c FROM habit_logs WHERE user_id = ? AND log_date = ? AND completed = 1",
            (user["id"], today),
        ).fetchone()["c"]

        total = task_stats["total"] or 0
        done = task_stats["done"] or 0
        completion_rate = round((done / total) * 100, 1) if total > 0 else 0.0

    return {
        "date": today,
        "tasks": {
            "total": total,
            "todo": task_stats["todo"] or 0,
            "in_progress": task_stats["in_progress"] or 0,
            "done": done,
            "failed": task_stats["failed"] or 0,
            "today_total": task_stats["today_total"] or 0,
            "inbox_total": task_stats["inbox_total"] or 0,
            "completion_rate": completion_rate,
        },
        "goals": {"total": goals_total, "active": goals_active},
        "habits": {"active": habits_active, "completed_today": habits_logged_today},
    }
