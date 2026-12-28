"""Selective sharing between members of a family / team workspace.

An owner picks a folder, a section, a task, a goal, a habit or a routine and
grants read access to it for one workspace member (`grantee`). Sharing a folder
also exposes its sections and the tasks, goals, habits and routines filed under
it. Nothing else is visible: the grantee only sees what was explicitly shared.

Endpoints:
- `GET    /api/shares?workspace_id=...`       shares created by the caller
- `POST   /api/shares`                        create / refresh a share
- `DELETE /api/shares/{share_id}`             revoke a share
- `GET    /api/shared-with-me`                everything others shared with the caller
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser, require_workspace_member
from ..schemas import ShareCreate, SharedItemOut, ShareOut
from .sync import (
    _client_goal,
    _client_habit,
    _client_habit_log,
    _client_life_side,
    _client_routine,
    _client_section,
    _client_task,
)

router = APIRouter(prefix="/api", tags=["shares"])

# entity_type -> (table, title column)
_ENTITIES = {
    "life_side": ("life_sides", "name"),
    "section": ("sections", "name"),
    "task": ("tasks", "title"),
    "goal": ("goals", "title"),
    "habit": ("habits", "title"),
    "routine": ("routines", "title"),
}

_CLIENT_MAPPERS = {
    "life_side": _client_life_side,
    "section": _client_section,
    "task": _client_task,
    "goal": _client_goal,
    "habit": _client_habit,
    "routine": _client_routine,
}


def _entity_title(conn, entity_type: str, entity_id: str) -> str:
    table, column = _ENTITIES[entity_type]
    row = conn.execute(f"SELECT {column} FROM {table} WHERE id = ?", (entity_id,)).fetchone()
    return row[column] if row else ""


def _owned_entity(conn, entity_type: str, entity_id: str, owner_id: str) -> bool:
    table, _ = _ENTITIES[entity_type]
    row = conn.execute(
        f"SELECT 1 FROM {table} WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
        (entity_id, owner_id),
    ).fetchone()
    return row is not None


@router.get("/shares", response_model=list[ShareOut])
def list_shares(user: CurrentUser, workspace_id: str = Query(min_length=4, max_length=64)):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"])
        rows = conn.execute(
            """SELECT s.id, s.workspace_id, s.owner_id, s.grantee_id, s.entity_type,
                      s.entity_id, s.created_at, u.name AS grantee_name
               FROM shares s JOIN users u ON u.id = s.grantee_id
               WHERE s.workspace_id = ? AND s.owner_id = ? AND s.revoked_at IS NULL
               ORDER BY s.created_at DESC""",
            (workspace_id, user["id"]),
        ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["entity_title"] = _entity_title(conn, r["entity_type"], r["entity_id"])
            out.append(ShareOut(**item))
    return out


@router.post("/shares", response_model=ShareOut, status_code=status.HTTP_201_CREATED)
def create_share(payload: ShareCreate, user: CurrentUser):
    if payload.grantee_id == user["id"]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "You cannot share with yourself")
    with connect() as conn:
        require_workspace_member(conn, payload.workspace_id, user["id"])
        # The grantee must be a member of the same workspace.
        member = conn.execute(
            "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (payload.workspace_id, payload.grantee_id),
        ).fetchone()
        if not member:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That user is not a member of this workspace")
        if not _owned_entity(conn, payload.entity_type, payload.entity_id, user["id"]):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Record not found")
        now = now_ms()
        existing = conn.execute(
            """SELECT id, revoked_at FROM shares
               WHERE workspace_id = ? AND owner_id = ? AND grantee_id = ?
                 AND entity_type = ? AND entity_id = ?""",
            (payload.workspace_id, user["id"], payload.grantee_id, payload.entity_type, payload.entity_id),
        ).fetchone()
        if existing:
            share_id = existing["id"]
            if existing["revoked_at"] is not None:
                conn.execute("UPDATE shares SET revoked_at = NULL, created_at = ? WHERE id = ?", (now, share_id))
        else:
            share_id = new_id()
            conn.execute(
                """INSERT INTO shares (id, workspace_id, owner_id, grantee_id, entity_type, entity_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (share_id, payload.workspace_id, user["id"], payload.grantee_id,
                 payload.entity_type, payload.entity_id, now),
            )
        grantee = conn.execute("SELECT name FROM users WHERE id = ?", (payload.grantee_id,)).fetchone()
        title = _entity_title(conn, payload.entity_type, payload.entity_id)
    return ShareOut(
        id=share_id,
        workspace_id=payload.workspace_id,
        owner_id=user["id"],
        grantee_id=payload.grantee_id,
        grantee_name=grantee["name"] if grantee else "",
        entity_type=payload.entity_type,
        entity_id=payload.entity_id,
        entity_title=title,
        created_at=now,
    )


@router.delete("/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_share(share_id: str, user: CurrentUser):
    with connect() as conn:
        row = conn.execute("SELECT owner_id FROM shares WHERE id = ?", (share_id,)).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found")
        if row["owner_id"] != user["id"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can revoke a share")
        conn.execute("UPDATE shares SET revoked_at = ? WHERE id = ?", (now_ms(), share_id))
    return None


def _visible_for(conn, owner_id: str, entity_type: str, entity_id: str) -> tuple[set[str], dict]:
    """Returns (entity_ids_by_type, data) that a share on `entity_type/entity_id` exposes."""
    table, _ = _ENTITIES[entity_type]
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ? AND deleted_at IS NULL", (entity_id,)).fetchone()
    if not row:
        return set(), {}
    items: dict[str, dict] = {}
    mapper = _CLIENT_MAPPERS[entity_type]
    items[f"{entity_type}:{entity_id}"] = mapper(dict(row))

    def add_rows(kind: str, sql: str, params: tuple) -> None:
        for r in conn.execute(sql, params).fetchall():
            items[f"{kind}:{r['id']}"] = _CLIENT_MAPPERS[kind](dict(r))

    if entity_type == "life_side":
        # The whole folder travels with its sections and everything filed under it.
        add_rows("section", "SELECT * FROM sections WHERE life_side_id = ? AND user_id = ? AND deleted_at IS NULL", (entity_id, owner_id))
        add_rows("task", "SELECT * FROM tasks WHERE life_side_id = ? AND user_id = ? AND deleted_at IS NULL", (entity_id, owner_id))
        add_rows("goal", "SELECT * FROM goals WHERE life_side_id = ? AND user_id = ? AND deleted_at IS NULL", (entity_id, owner_id))
        add_rows("habit", "SELECT * FROM habits WHERE life_side_id = ? AND user_id = ? AND deleted_at IS NULL", (entity_id, owner_id))
        add_rows("routine", "SELECT * FROM routines WHERE life_side_id = ? AND user_id = ? AND deleted_at IS NULL", (entity_id, owner_id))
    elif entity_type == "section":
        add_rows("task", "SELECT * FROM tasks WHERE section_id = ? AND user_id = ? AND deleted_at IS NULL", (entity_id, owner_id))
    elif entity_type == "habit":
        add_rows("habit_log", "SELECT * FROM habit_logs WHERE habit_id = ? AND user_id = ?", (entity_id, owner_id))
    return set(), items


@router.get("/shared-with-me", response_model=list[SharedItemOut])
def shared_with_me(user: CurrentUser):
    """Everything other members explicitly shared with the caller, grouped per owner."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT s.id, s.owner_id, s.entity_type, s.entity_id, s.workspace_id,
                      u.name AS owner_name
               FROM shares s JOIN users u ON u.id = s.owner_id
               WHERE s.grantee_id = ? AND s.revoked_at IS NULL
               ORDER BY s.created_at DESC""",
            (user["id"],),
        ).fetchall()
        items: dict[str, SharedItemOut] = {}
        for r in rows:
            # Skip shares whose workspace membership was removed.
            member = conn.execute(
                "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (r["workspace_id"], user["id"]),
            ).fetchone()
            if not member:
                continue
            _, data = _visible_for(conn, r["owner_id"], r["entity_type"], r["entity_id"])
            for key, payload in data.items():
                kind, eid = key.split(":", 1)
                if key in items:
                    continue
                items[key] = SharedItemOut(
                    owner_id=r["owner_id"],
                    owner_name=r["owner_name"],
                    entity_type=kind,
                    entity_id=eid,
                    entity_title=payload.get("title") or payload.get("name") or "",
                    workspace_id=r["workspace_id"],
                    data=payload,
                )
    return list(items.values())
