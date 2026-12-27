"""Habits and habit logs router."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser
from ..schemas import HabitCreate, HabitLogCreate, HabitLogOut, HabitOut, HabitUpdate

router = APIRouter(prefix="/api/habits", tags=["habits"])


def _row_to_habit(row) -> HabitOut:
    d = dict(row)
    d["alarm_enabled"] = bool(d["alarm_enabled"])
    d["active"] = bool(d["active"])
    return HabitOut(**d)


def _row_to_log(row) -> HabitLogOut:
    d = dict(row)
    d["completed"] = bool(d["completed"])
    return HabitLogOut(**d)


@router.get("", response_model=list[HabitOut])
def list_habits(user: CurrentUser):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM habits WHERE user_id = ? ORDER BY created_at",
            (user["id"],),
        ).fetchall()
    return [_row_to_habit(r) for r in rows]


@router.post("", response_model=HabitOut, status_code=status.HTTP_201_CREATED)
def create_habit(payload: HabitCreate, user: CurrentUser):
    habit_id = payload.id or new_id()
    now = now_ms()
    with connect() as conn:
        if conn.execute("SELECT 1 FROM habits WHERE id = ?", (habit_id,)).fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "Habit already exists")
        conn.execute(
            """INSERT INTO habits (
                   id, user_id, life_side_id, goal_id, title, kind, target_value, unit,
                   frequency_type, days_mask, target_per_week, reminder_time,
                   alarm_enabled, active, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                habit_id, user["id"], payload.life_side_id, payload.goal_id,
                payload.title.strip(), payload.kind, payload.target_value, payload.unit,
                payload.frequency_type, payload.days_mask, payload.target_per_week,
                payload.reminder_time, int(payload.alarm_enabled), int(payload.active), now, now,
            ),
        )
        row = conn.execute("SELECT * FROM habits WHERE id = ?", (habit_id,)).fetchone()
    return _row_to_habit(row)


@router.put("/{habit_id}", response_model=HabitOut)
@router.patch("/{habit_id}", response_model=HabitOut)
def update_habit(habit_id: str, payload: HabitUpdate, user: CurrentUser):
    changes = payload.model_dump(exclude_unset=True)
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM habits WHERE id = ? AND user_id = ?", (habit_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Habit not found")
        if "alarm_enabled" in changes and changes["alarm_enabled"] is not None:
            changes["alarm_enabled"] = int(changes["alarm_enabled"])
        if "active" in changes and changes["active"] is not None:
            changes["active"] = int(changes["active"])
        fields = {k: v for k, v in changes.items() if k in {
            "life_side_id", "goal_id", "title", "kind", "target_value", "unit",
            "frequency_type", "days_mask", "target_per_week", "reminder_time",
            "alarm_enabled", "active",
        }}
        if fields:
            assignments = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE habits SET {assignments}, updated_at = ? WHERE id = ?",
                list(fields.values()) + [now_ms(), habit_id],
            )
        row = conn.execute("SELECT * FROM habits WHERE id = ?", (habit_id,)).fetchone()
    return _row_to_habit(row)


@router.delete("/{habit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_habit(habit_id: str, user: CurrentUser):
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM habits WHERE id = ? AND user_id = ?", (habit_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Habit not found")
        conn.execute("DELETE FROM habits WHERE id = ?", (habit_id,))
    return None


@router.get("/{habit_id}/logs", response_model=list[HabitLogOut])
def list_habit_logs(habit_id: str, user: CurrentUser):
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM habits WHERE id = ? AND user_id = ?", (habit_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Habit not found")
        rows = conn.execute(
            "SELECT * FROM habit_logs WHERE habit_id = ? ORDER BY log_date DESC",
            (habit_id,),
        ).fetchall()
    return [_row_to_log(r) for r in rows]


@router.post("/{habit_id}/logs", response_model=HabitLogOut, status_code=status.HTTP_201_CREATED)
def log_habit(habit_id: str, payload: HabitLogCreate, user: CurrentUser):
    now = now_ms()
    log_id = new_id()
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM habits WHERE id = ? AND user_id = ?", (habit_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Habit not found")
        conn.execute(
            """INSERT INTO habit_logs (id, habit_id, user_id, log_date, value, completed, note, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(habit_id, log_date) DO UPDATE SET
                   value = excluded.value,
                   completed = excluded.completed,
                   note = excluded.note,
                   updated_at = excluded.updated_at""",
            (log_id, habit_id, user["id"], payload.log_date, payload.value, int(payload.completed), payload.note, now, now),
        )
        row = conn.execute(
            "SELECT * FROM habit_logs WHERE habit_id = ? AND log_date = ?",
            (habit_id, payload.log_date),
        ).fetchone()
    return _row_to_log(row)
