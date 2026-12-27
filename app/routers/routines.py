"""Routines router."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser
from ..schemas import RoutineCreate, RoutineOut, RoutineUpdate

router = APIRouter(prefix="/api/routines", tags=["routines"])


def _row_to_routine(row) -> RoutineOut:
    d = dict(row)
    d["alarm_enabled"] = bool(d["alarm_enabled"])
    d["active"] = bool(d["active"])
    return RoutineOut(**d)


@router.get("", response_model=list[RoutineOut])
def list_routines(user: CurrentUser):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM routines WHERE user_id = ? ORDER BY start_time, created_at",
            (user["id"],),
        ).fetchall()
    return [_row_to_routine(r) for r in rows]


@router.post("", response_model=RoutineOut, status_code=status.HTTP_201_CREATED)
def create_routine(payload: RoutineCreate, user: CurrentUser):
    routine_id = payload.id or new_id()
    now = now_ms()
    with connect() as conn:
        if conn.execute("SELECT 1 FROM routines WHERE id = ?", (routine_id,)).fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "Routine already exists")
        conn.execute(
            """INSERT INTO routines (
                   id, user_id, life_side_id, title, description, start_time, duration_min,
                   days_mask, reminder_time, alarm_enabled, active, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                routine_id, user["id"], payload.life_side_id, payload.title.strip(),
                payload.description, payload.start_time, payload.duration_min,
                payload.days_mask, payload.reminder_time, int(payload.alarm_enabled),
                int(payload.active), now, now,
            ),
        )
        row = conn.execute("SELECT * FROM routines WHERE id = ?", (routine_id,)).fetchone()
    return _row_to_routine(row)


@router.put("/{routine_id}", response_model=RoutineOut)
@router.patch("/{routine_id}", response_model=RoutineOut)
def update_routine(routine_id: str, payload: RoutineUpdate, user: CurrentUser):
    changes = payload.model_dump(exclude_unset=True)
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM routines WHERE id = ? AND user_id = ?", (routine_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Routine not found")
        if "alarm_enabled" in changes and changes["alarm_enabled"] is not None:
            changes["alarm_enabled"] = int(changes["alarm_enabled"])
        if "active" in changes and changes["active"] is not None:
            changes["active"] = int(changes["active"])
        fields = {k: v for k, v in changes.items() if k in {
            "life_side_id", "title", "description", "start_time", "duration_min",
            "days_mask", "reminder_time", "alarm_enabled", "active",
        }}
        if fields:
            assignments = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE routines SET {assignments}, updated_at = ? WHERE id = ?",
                list(fields.values()) + [now_ms(), routine_id],
            )
        row = conn.execute("SELECT * FROM routines WHERE id = ?", (routine_id,)).fetchone()
    return _row_to_routine(row)


@router.delete("/{routine_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_routine(routine_id: str, user: CurrentUser):
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM routines WHERE id = ? AND user_id = ?", (routine_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Routine not found")
        conn.execute("DELETE FROM routines WHERE id = ?", (routine_id,))
    return None
