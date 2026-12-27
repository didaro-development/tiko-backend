"""Workspaces router supporting both organization and family workspaces.

Exposes `/api/workspaces/*` as primary routes and `/api/orgs/*` as backward-compatible aliases.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser, new_token, require_workspace_member
from ..schemas import (
    InviteAccept,
    InviteCreate,
    InviteOut,
    MemberOut,
    WorkspaceCreate,
    WorkspaceOut,
)

router = APIRouter(prefix="/api", tags=["workspaces"])


def _invite_out(row) -> InviteOut:
    return InviteOut(
        id=row["id"],
        workspace_id=row["workspace_id"],
        org_id=row["workspace_id"],
        org_name=row["workspace_name"],
        workspace_name=row["workspace_name"],
        email=row["email"],
        role=row["role"],
        status=row["status"],
        token=row["token"],
        created_at=row["created_at"],
    )


@router.post("/workspaces", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
@router.post("/orgs", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, user: CurrentUser):
    workspace_id = payload.id or new_id()
    now = now_ms()
    with connect() as conn:
        if conn.execute("SELECT 1 FROM workspaces WHERE id = ?", (workspace_id,)).fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "Workspace already exists")
        conn.execute(
            "INSERT INTO workspaces (id, name, kind, description, color, owner_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (workspace_id, payload.name.strip(), payload.kind, payload.description.strip(), payload.color, user["id"], now),
        )
        conn.execute(
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_at) VALUES (?, ?, 'owner', ?)",
            (workspace_id, user["id"], now),
        )
    return WorkspaceOut(
        id=workspace_id,
        name=payload.name.strip(),
        kind=payload.kind,
        description=payload.description.strip(),
        color=payload.color,
        owner_id=user["id"],
        role="owner",
        created_at=now,
    )


@router.get("/workspaces", response_model=list[WorkspaceOut])
@router.get("/orgs", response_model=list[WorkspaceOut])
def list_workspaces(user: CurrentUser):
    with connect() as conn:
        rows = conn.execute(
            """SELECT w.id, w.name, w.kind, w.description, w.color, w.owner_id, m.role, w.created_at
               FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id
               WHERE m.user_id = ? ORDER BY w.created_at""",
            (user["id"],),
        ).fetchall()
    return [WorkspaceOut(**dict(r)) for r in rows]


@router.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("/orgs/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(workspace_id: str, user: CurrentUser):
    with connect() as conn:
        ws = conn.execute("SELECT owner_id FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        if not ws:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
        if ws["owner_id"] != user["id"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can delete the workspace")
        conn.execute("DELETE FROM workspaces WHERE id = ?", (workspace_id,))
    return None


@router.get("/workspaces/{workspace_id}/members", response_model=list[MemberOut])
@router.get("/orgs/{workspace_id}/members", response_model=list[MemberOut])
def list_members(workspace_id: str, user: CurrentUser):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"])
        rows = conn.execute(
            """SELECT u.id AS user_id, u.email, u.name, m.role, m.joined_at
               FROM workspace_members m JOIN users u ON u.id = m.user_id
               WHERE m.workspace_id = ? ORDER BY m.joined_at""",
            (workspace_id,),
        ).fetchall()
    return [MemberOut(**dict(r)) for r in rows]


@router.post("/workspaces/{workspace_id}/invites", response_model=InviteOut, status_code=status.HTTP_201_CREATED)
@router.post("/orgs/{workspace_id}/invites", response_model=InviteOut, status_code=status.HTTP_201_CREATED)
def create_invite(workspace_id: str, payload: InviteCreate, user: CurrentUser):
    email = payload.email.strip().lower()
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"], manage=True)
        ws = conn.execute("SELECT name FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        member = conn.execute(
            """SELECT 1 FROM workspace_members m JOIN users u ON u.id = m.user_id
               WHERE m.workspace_id = ? AND u.email = ?""",
            (workspace_id, email),
        ).fetchone()
        if member:
            raise HTTPException(status.HTTP_409_CONFLICT, "This user is already a member")
        duplicate = conn.execute(
            "SELECT 1 FROM invitations WHERE workspace_id = ? AND email = ? AND status = 'pending'",
            (workspace_id, email),
        ).fetchone()
        if duplicate:
            raise HTTPException(status.HTTP_409_CONFLICT, "An invitation is already pending for this email")
        invite_id = new_id()
        token = new_token()
        now = now_ms()
        conn.execute(
            """INSERT INTO invitations (id, workspace_id, email, role, token, invited_by, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
            (invite_id, workspace_id, email, payload.role, token, user["id"], now),
        )
    return InviteOut(
        id=invite_id,
        workspace_id=workspace_id,
        org_id=workspace_id,
        org_name=ws["name"],
        workspace_name=ws["name"],
        email=email,
        role=payload.role,
        status="pending",
        token=token,
        created_at=now,
    )


@router.get("/workspaces/{workspace_id}/invites", response_model=list[InviteOut])
@router.get("/orgs/{workspace_id}/invites", response_model=list[InviteOut])
def list_invites(workspace_id: str, user: CurrentUser):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"], manage=True)
        rows = conn.execute(
            """SELECT i.id, i.workspace_id, w.name AS workspace_name, i.email, i.role, i.status, i.token, i.created_at
               FROM invitations i JOIN workspaces w ON w.id = i.workspace_id
               WHERE i.workspace_id = ? ORDER BY i.created_at DESC""",
            (workspace_id,),
        ).fetchall()
    return [_invite_out(r) for r in rows]


@router.get("/invites", response_model=list[InviteOut])
def my_invites(user: CurrentUser):
    with connect() as conn:
        rows = conn.execute(
            """SELECT i.id, i.workspace_id, w.name AS workspace_name, i.email, i.role, i.status, i.token, i.created_at
               FROM invitations i JOIN workspaces w ON w.id = i.workspace_id
               WHERE i.email = ? AND i.status = 'pending' ORDER BY i.created_at DESC""",
            (user["email"],),
        ).fetchall()
    return [_invite_out(r) for r in rows]


@router.delete("/workspaces/{workspace_id}/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("/orgs/{workspace_id}/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invite(workspace_id: str, invite_id: str, user: CurrentUser):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"], manage=True)
        invite = conn.execute(
            "SELECT id FROM invitations WHERE id = ? AND workspace_id = ?", (invite_id, workspace_id)
        ).fetchone()
        if not invite:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
        conn.execute("UPDATE invitations SET status = 'revoked' WHERE id = ?", (invite_id,))
    return None


@router.post("/invites/accept", response_model=WorkspaceOut)
def accept_invite(payload: InviteAccept, user: CurrentUser):
    with connect() as conn:
        invite = conn.execute("SELECT * FROM invitations WHERE token = ?", (payload.token.strip(),)).fetchone()
        if not invite or invite["status"] != "pending":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found or no longer valid")
        if invite["email"] != user["email"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This invitation was issued for another email")
        exists = conn.execute(
            "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (invite["workspace_id"], user["id"]),
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO workspace_members (workspace_id, user_id, role, joined_at) VALUES (?, ?, ?, ?)",
                (invite["workspace_id"], user["id"], invite["role"], now_ms()),
            )
        conn.execute("UPDATE invitations SET status = 'accepted' WHERE id = ?", (invite["id"],))
        ws = conn.execute("SELECT * FROM workspaces WHERE id = ?", (invite["workspace_id"],)).fetchone()
    return WorkspaceOut(
        id=ws["id"],
        name=ws["name"],
        kind=ws["kind"],
        description=ws["description"],
        color=ws["color"],
        owner_id=ws["owner_id"],
        role=invite["role"],
        created_at=ws["created_at"],
    )


@router.post("/invites/decline", status_code=status.HTTP_204_NO_CONTENT)
def decline_invite(payload: InviteAccept, user: CurrentUser):
    with connect() as conn:
        invite = conn.execute("SELECT * FROM invitations WHERE token = ?", (payload.token.strip(),)).fetchone()
        if not invite or invite["status"] != "pending" or invite["email"] != user["email"]:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found or no longer valid")
        conn.execute("UPDATE invitations SET status = 'declined' WHERE id = ?", (invite["id"],))
    return None


@router.delete("/workspaces/{workspace_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("/orgs/{workspace_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(workspace_id: str, member_id: str, user: CurrentUser):
    with connect() as conn:
        caller_role = require_workspace_member(conn, workspace_id, user["id"], manage=True)
        target = conn.execute(
            "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, member_id),
        ).fetchone()
        if not target:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
        if target["role"] == "owner":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "The owner cannot be removed")
        if caller_role == "admin" and target["role"] == "admin":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins cannot remove other admins")
        conn.execute(
            "UPDATE tasks SET assignee_id = NULL, updated_at = ? WHERE workspace_id = ? AND assignee_id = ?",
            (now_ms(), workspace_id, member_id),
        )
        conn.execute(
            "DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, member_id),
        )
    return None


@router.get("/workspaces/{workspace_id}/adherence")
@router.get("/orgs/{workspace_id}/adherence")
def workspace_adherence(workspace_id: str, user: CurrentUser):
    with connect() as conn:
        require_workspace_member(conn, workspace_id, user["id"])
        members = conn.execute(
            """SELECT u.id AS user_id, u.name, u.email, m.role
               FROM workspace_members m JOIN users u ON u.id = m.user_id
               WHERE m.workspace_id = ? ORDER BY m.joined_at""",
            (workspace_id,),
        ).fetchall()
        results = []
        for m in members:
            stats = conn.execute(
                """SELECT
                       COUNT(*) AS total,
                       SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done,
                       SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed
                   FROM tasks
                   WHERE workspace_id = ? AND deleted_at IS NULL
                     AND (assignee_id = ? OR (assignee_id IS NULL AND created_by = ?))""",
                (workspace_id, m["user_id"], m["user_id"]),
            ).fetchone()
            total = stats["total"] or 0
            done = stats["done"] or 0
            failed = stats["failed"] or 0
            rate = round((done / total) * 100, 1) if total > 0 else 100.0
            results.append(
                {
                    "user_id": m["user_id"],
                    "name": m["name"],
                    "email": m["email"],
                    "role": m["role"],
                    "total_tasks": total,
                    "completed_tasks": done,
                    "failed_tasks": failed,
                    "adherence_rate": rate,
                }
            )
    return {"workspace_id": workspace_id, "members": results}
