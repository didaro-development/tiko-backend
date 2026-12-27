"""Personal and workspace tasks router with triage support."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query, status

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser, require_workspace_member
from ..schemas import TaskCreate, TaskListOut, TaskOut, TaskTriageLogOut, TaskTriageRequest, TaskUpdate

router = APIRouter(prefix="/api", tags=["tasks"])

_COLUMNS = (
    "id, user_id, workspace_id, life_side_id, section_id, goal_id, goal_impact, "
    "routine_id, group_name, title, description, status, priority, scheduled_date, "
    "start_time, duration_min, reminder_at, alarm_enabled, check_in_prompt, "
    "recurrence_rule, subtasks_json, assignee_id, created_by, created_at, updated_at"
)

_NON_NULL_FIELDS = {"title", "description", "status", "priority"}
_UPDATABLE_FIELDS = {
    "title", "description", "status", "priority", "life_side_id", "section_id",
    "goal_id", "goal_impact", "routine_id", "group_name", "scheduled_date",
    "start_time", "duration_min", "reminder_at", "alarm_enabled",
    "check_in_prompt", "recurrence_rule", "subtasks_json", "assignee_id",
}


def _row_to_task(row) -> TaskOut:
    d = dict(row)
    d["org_id"] = d["workspace_id"]
    d["due_date"] = d["scheduled_date"]
    d["alarm_enabled"] = bool(d["alarm_enabled"])
    return TaskOut(**d)


def _validate_assignee(conn, workspace_id: str | None, assignee_id: str | None) -> None:
    if assignee_id is None or workspace_id is None:
        return
    member = conn.execute(
        "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
        (workspace_id, assignee_id),
    ).fetchone()
    if not member:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Assignee must be a member of this workspace",
        )


def _insert_task(conn, payload: TaskCreate, user_id: str, workspace_id: str | None) -> TaskOut:
    task_id = payload.id or new_id()
    now = now_ms()
    if conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone():
        raise HTTPException(status.HTTP_409_CONFLICT, "Task already exists")
    _validate_assignee(conn, workspace_id, payload.assignee_id)
    scheduled_date = payload.scheduled_date if payload.scheduled_date is not None else payload.due_date
    conn.execute(
        """INSERT INTO tasks (
               id, user_id, workspace_id, life_side_id, section_id, goal_id, goal_impact,
               routine_id, group_name, title, description, status, priority, scheduled_date,
               start_time, duration_min, reminder_at, alarm_enabled, check_in_prompt,
               recurrence_rule, subtasks_json, assignee_id, created_by, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            task_id, user_id, workspace_id, payload.life_side_id, payload.section_id,
            payload.goal_id, payload.goal_impact, payload.routine_id, payload.group_name,
            payload.title.strip(), payload.description, payload.status, payload.priority,
            scheduled_date, payload.start_time, payload.duration_min, payload.reminder_at,
            int(payload.alarm_enabled), payload.check_in_prompt, payload.recurrence_rule,
            payload.subtasks_json, payload.assignee_id, user_id, now, now,
        ),
    )
    row = conn.execute(f"SELECT {_COLUMNS} FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _row_to_task(row)


def _apply_task_update(conn, task_id: str, payload: TaskUpdate, workspace_id: str | None) -> TaskOut:
    changes = payload.model_dump(exclude_unset=True)
    if "due_date" in changes and "scheduled_date" not in changes:
        changes["scheduled_date"] = changes.pop("due_date")
    else:
        changes.pop("due_date", None)

    for key in _NON_NULL_FIELDS:
        if key in changes and changes[key] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{key} cannot be null")

    if "assignee_id" in changes:
        _validate_assignee(conn, workspace_id, changes["assignee_id"])
    if "title" in changes and changes["title"] is not None:
        changes["title"] = changes["title"].strip()
    if "alarm_enabled" in changes and changes["alarm_enabled"] is not None:
        changes["alarm_enabled"] = int(changes["alarm_enabled"])

    fields = {k: v for k, v in changes.items() if k in _UPDATABLE_FIELDS}
    if fields:
        now = now_ms()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        params = list(fields.values()) + [now, task_id]
        conn.execute(f"UPDATE tasks SET {assignments}, updated_at = ? WHERE id = ?", params)

    row = conn.execute(f"SELECT {_COLUMNS} FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _row_to_task(row)


# ---- Personal tasks ----

@router.get("/tasks", response_model=TaskListOut)
def list_personal_tasks(
    user: CurrentUser,
    scheduled_date: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    inbox: bool = Query(default=False),
):
    clauses = ["user_id = ?", "deleted_at IS NULL"]
    params: list = [user["id"]]
    if scheduled_date:
        clauses.append("scheduled_date = ?")
        params.append(scheduled_date)
    if status_filter:
        clauses.append("status = ?")
        params.append(status_filter)
    if inbox:
        clauses.append("scheduled_date IS NULL")
    where = " AND ".join(clauses)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM tasks WHERE {where} ORDER BY created_at",
            params,
        ).fetchall()
    return TaskListOut(tasks=[_row_to_task(r) for r in rows], server_time=now_ms())


@router.post("/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_personal_task(payload: TaskCreate, user: CurrentUser):
    with connect() as conn:
        if payload.workspace_id:
            require_workspace_member(conn, payload.workspace_id, user["id"])
        return _insert_task(conn, payload, user["id"], payload.workspace_id)


@router.get("/tasks/{task_id}", response_model=TaskOut)
def get_personal_task(task_id: str, user: CurrentUser):
    with connect() as conn:
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM tasks WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
            (task_id, user["id"]),
        ).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        return _row_to_task(row)


@router.put("/tasks/{task_id}", response_model=TaskOut)
@router.patch("/tasks/{task_id}", response_model=TaskOut)
def update_personal_task(task_id: str, payload: TaskUpdate, user: CurrentUser):
    with connect() as conn:
        task = conn.execute(
            "SELECT * FROM tasks WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
            (task_id, user["id"]),
        ).fetchone()
        if not task:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        return _apply_task_update(conn, task_id, payload, task["workspace_id"])


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_personal_task(task_id: str, user: CurrentUser):
    now = now_ms()
    with connect() as conn:
        task = conn.execute(
            "SELECT id FROM tasks WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
            (task_id, user["id"]),
        ).fetchone()
        if not task:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        conn.execute(
            "UPDATE tasks SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, task_id),
        )
    return None


@router.post("/tasks/{task_id}/triage", response_model=TaskTriageLogOut)
def triage_task(task_id: str, payload: TaskTriageRequest, user: CurrentUser):
    now = now_ms()
    log_id = new_id()
    with connect() as conn:
        task = conn.execute(
            "SELECT id, workspace_id, user_id FROM tasks WHERE id = ? AND deleted_at IS NULL",
            (task_id,),
        ).fetchone()
        if not task:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        if task["user_id"] != user["id"]:
            if not task["workspace_id"]:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
            require_workspace_member(conn, task["workspace_id"], user["id"])

        new_date = payload.new_date
        if payload.action == "moved_tomorrow":
            new_date = (date.today() + timedelta(days=1)).isoformat()
            conn.execute(
                "UPDATE tasks SET scheduled_date = ?, status = 'todo', updated_at = ? WHERE id = ?",
                (new_date, now, task_id),
            )
        elif payload.action == "rescheduled":
            if not new_date:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    "new_date is required when action is rescheduled",
                )
            conn.execute(
                "UPDATE tasks SET scheduled_date = ?, status = 'todo', updated_at = ? WHERE id = ?",
                (new_date, now, task_id),
            )
        elif payload.action == "completed":
            conn.execute(
                "UPDATE tasks SET status = 'done', updated_at = ? WHERE id = ?",
                (now, task_id),
            )
        elif payload.action == "deleted":
            conn.execute(
                "UPDATE tasks SET deleted_at = ?, updated_at = ? WHERE id = ?",
                (now, now, task_id),
            )

        conn.execute(
            """INSERT INTO task_triage_logs (id, task_id, user_id, action, note, new_date, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (log_id, task_id, user["id"], payload.action, payload.note, new_date, now),
        )
    return TaskTriageLogOut(
        id=log_id,
        task_id=task_id,
        user_id=user["id"],
        action=payload.action,
        note=payload.note,
        new_date=new_date,
        created_at=now,
    )


# ---- Workspace / Org tasks ----

@router.get("/workspaces/{workspace_id}/tasks", response_model=TaskListOut)
@router.get("/orgs/{workspace_id}/tasks", response_model=TaskListOut)
def list_workspace_tasks(workspace_id: str, user: CurrentUser):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"])
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM tasks WHERE workspace_id = ? AND deleted_at IS NULL ORDER BY created_at",
            (workspace_id,),
        ).fetchall()
    return TaskListOut(tasks=[_row_to_task(r) for r in rows], server_time=now_ms())


@router.post("/workspaces/{workspace_id}/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
@router.post("/orgs/{workspace_id}/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_workspace_task(workspace_id: str, payload: TaskCreate, user: CurrentUser):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"])
        return _insert_task(conn, payload, user["id"], workspace_id)


@router.put("/workspaces/{workspace_id}/tasks/{task_id}", response_model=TaskOut)
@router.put("/orgs/{workspace_id}/tasks/{task_id}", response_model=TaskOut)
def update_workspace_task(workspace_id: str, task_id: str, payload: TaskUpdate, user: CurrentUser):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"])
        task = conn.execute(
            "SELECT * FROM tasks WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
            (task_id, workspace_id),
        ).fetchone()
        if not task:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        return _apply_task_update(conn, task_id, payload, workspace_id)


@router.delete("/workspaces/{workspace_id}/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("/orgs/{workspace_id}/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace_task(workspace_id: str, task_id: str, user: CurrentUser):
    now = now_ms()
    with connect() as conn:
        role = require_workspace_member(conn, workspace_id, user["id"])
        task = conn.execute(
            "SELECT created_by, assignee_id FROM tasks WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
            (task_id, workspace_id),
        ).fetchone()
        if not task:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        if role == "member" and user["id"] not in (task["created_by"], task["assignee_id"]):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own tasks")
        conn.execute(
            "UPDATE tasks SET deleted_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (now, now, task_id, workspace_id),
        )
    return None
