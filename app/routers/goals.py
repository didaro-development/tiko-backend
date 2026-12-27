"""Goals router."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser, require_workspace_member
from ..schemas import GoalCreate, GoalOut, GoalUpdate

router = APIRouter(prefix="/api/goals", tags=["goals"])


@router.get("", response_model=list[GoalOut])
def list_goals(user: CurrentUser, workspace_id: str | None = None):
    with connect() as conn:
        if workspace_id:
            require_workspace_member(conn, workspace_id, user["id"])
            rows = conn.execute(
                "SELECT * FROM goals WHERE workspace_id = ? ORDER BY created_at DESC",
                (workspace_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM goals WHERE user_id = ? ORDER BY created_at DESC",
                (user["id"],),
            ).fetchall()
    return [GoalOut(**dict(r)) for r in rows]


@router.post("", response_model=GoalOut, status_code=status.HTTP_201_CREATED)
def create_goal(payload: GoalCreate, user: CurrentUser):
    goal_id = payload.id or new_id()
    now = now_ms()
    with connect() as conn:
        if payload.workspace_id:
            require_workspace_member(conn, payload.workspace_id, user["id"])
        if conn.execute("SELECT 1 FROM goals WHERE id = ?", (goal_id,)).fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "Goal already exists")
        conn.execute(
            """INSERT INTO goals (
                   id, user_id, scope, workspace_id, life_side_id, parent_goal_id,
                   title, description, horizon, target_date, target_value, current_value,
                   unit, status, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                goal_id, user["id"], payload.scope, payload.workspace_id, payload.life_side_id,
                payload.parent_goal_id, payload.title.strip(), payload.description,
                payload.horizon, payload.target_date, payload.target_value, payload.current_value,
                payload.unit, payload.status, now, now,
            ),
        )
        row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
    return GoalOut(**dict(row))


@router.put("/{goal_id}", response_model=GoalOut)
@router.patch("/{goal_id}", response_model=GoalOut)
def update_goal(goal_id: str, payload: GoalUpdate, user: CurrentUser):
    changes = payload.model_dump(exclude_unset=True)
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM goals WHERE id = ? AND user_id = ?", (goal_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Goal not found")
        fields = {k: v for k, v in changes.items() if k in {
            "life_side_id", "parent_goal_id", "title", "description", "horizon",
            "target_date", "target_value", "current_value", "unit", "status",
        }}
        if fields:
            assignments = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE goals SET {assignments}, updated_at = ? WHERE id = ?",
                list(fields.values()) + [now_ms(), goal_id],
            )
        row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
    return GoalOut(**dict(row))


@router.delete("/{goal_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_goal(goal_id: str, user: CurrentUser):
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM goals WHERE id = ? AND user_id = ?", (goal_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Goal not found")
        conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
    return None
