from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

PASSWORD = "Tiko-Test-Passw0rd!"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TIKO_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("TIKO_SECRET", "test-secret")
    monkeypatch.setenv("TIKO_DEV_MODE", "1")
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


def signup(client, email="ada@example.com", name="Ada"):
    res = client.post(
        "/api/auth/register",
        json={"email": email, "password": PASSWORD, "name": name},
    )
    assert res.status_code == 201, res.text
    return res.json()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_register_login_me_logout_and_mcp_key(client):
    data = signup(client)
    assert data["user"]["email"] == "ada@example.com"

    dup = client.post(
        "/api/auth/register",
        json={"email": "ada@example.com", "password": PASSWORD, "name": "Ada"},
    )
    assert dup.status_code == 409

    login = client.post(
        "/api/auth/login", json={"email": "ada@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200
    token = login.json()["token"]

    me = client.get("/api/auth/me", headers=auth(token))
    assert me.status_code == 200
    assert me.json()["name"] == "Ada"

    patched = client.patch(
        "/api/auth/me",
        json={"name": "Ada Lovelace", "eod_review_time": "22:00"},
        headers=auth(token),
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Ada Lovelace"
    assert patched.json()["eod_review_time"] == "22:00"

    bad = client.post(
        "/api/auth/login", json={"email": "ada@example.com", "password": "wrong-password"}
    )
    assert bad.status_code == 401
    unknown = client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"}
    )
    assert unknown.status_code == 401
    assert client.get("/api/auth/me").status_code == 401

    mcp_key = client.post("/api/auth/mcp-key", json={"name": "CLI"}, headers=auth(token))
    assert mcp_key.status_code == 201
    assert client.get("/api/auth/me", headers=auth(mcp_key.json()["key"])).status_code == 200

    logout = client.post("/api/auth/logout", headers=auth(token))
    assert logout.status_code == 204
    assert client.get("/api/auth/me", headers=auth(token)).status_code == 401


def test_email_verification_flow(client):
    data = signup(client, "vera@example.com", "Vera")
    assert data["user"]["verified"] is False
    assert len(data["dev_code"]) == 6
    headers = auth(data["token"])

    wrong = client.post("/api/auth/verify", json={"code": "000000"}, headers=headers)
    assert wrong.status_code == 400

    ok = client.post("/api/auth/verify", json={"code": data["dev_code"]}, headers=headers)
    assert ok.status_code == 200
    assert ok.json()["verified"] is True

    again = client.post("/api/auth/resend-code", headers=headers)
    assert again.status_code == 400


def test_workspace_family_invite_adherence_and_remove_member(client):
    owner = signup(client, "owner@example.com", "Owner")
    member = signup(client, "member@example.com", "Member")
    outsider = signup(client, "outsider@example.com", "Outsider")

    ws = client.post(
        "/api/workspaces",
        json={"name": "Home", "kind": "family"},
        headers=auth(owner["token"]),
    ).json()
    assert ws["role"] == "owner"
    assert ws["kind"] == "family"

    invite = client.post(
        f"/api/workspaces/{ws['id']}/invites",
        json={"email": "member@example.com", "role": "member"},
        headers=auth(owner["token"]),
    )
    assert invite.status_code == 201
    token = invite.json()["token"]

    pending = client.get("/api/invites", headers=auth(member["token"])).json()
    assert len(pending) == 1 and pending[0]["workspace_name"] == "Home"

    wrong_user = client.post(
        "/api/invites/accept", json={"token": token}, headers=auth(outsider["token"])
    )
    assert wrong_user.status_code == 403

    accepted = client.post(
        "/api/invites/accept", json={"token": token}, headers=auth(member["token"])
    )
    assert accepted.status_code == 200 and accepted.json()["role"] == "member"

    task = client.post(
        f"/api/workspaces/{ws['id']}/tasks",
        json={"title": "Buy milk", "priority": "high", "assignee_id": member["user"]["id"]},
        headers=auth(owner["token"]),
    )
    assert task.status_code == 201
    task_id = task.json()["id"]

    updated = client.put(
        f"/api/workspaces/{ws['id']}/tasks/{task_id}",
        json={"status": "done"},
        headers=auth(member["token"]),
    )
    assert updated.json()["status"] == "done"

    adherence = client.get(
        f"/api/workspaces/{ws['id']}/adherence", headers=auth(owner["token"])
    )
    assert adherence.status_code == 200

    rem = client.delete(
        f"/api/workspaces/{ws['id']}/members/{member['user']['id']}",
        headers=auth(owner["token"]),
    )
    assert rem.status_code == 204
    listed = client.get(
        f"/api/workspaces/{ws['id']}/tasks", headers=auth(owner["token"])
    ).json()
    assert listed["tasks"][0]["assignee_id"] is None


def test_personal_tasks_triage_goals_habits_routines_sync(client):
    user = signup(client, "plan@example.com", "Planner")
    headers = auth(user["token"])

    side = client.post(
        "/api/life-sides",
        json={"name": "Health", "focus_status": "active"},
        headers=headers,
    )
    assert side.status_code == 201
    side_id = side.json()["id"]

    goal = client.post(
        "/api/goals",
        json={"title": "Run 5k", "life_side_id": side_id, "target_date": "2027-01-15"},
        headers=headers,
    )
    assert goal.status_code == 201

    habit = client.post(
        "/api/habits",
        json={"title": "Morning stretch", "goal_id": goal.json()["id"]},
        headers=headers,
    )
    assert habit.status_code == 201
    log = client.post(
        f"/api/habits/{habit.json()['id']}/logs",
        json={"log_date": "2026-12-27", "completed": True},
        headers=headers,
    )
    assert log.status_code == 201

    routine = client.post(
        "/api/routines",
        json={"title": "Morning Flow", "start_time": "07:00", "duration_min": 30},
        headers=headers,
    )
    assert routine.status_code == 201

    task = client.post(
        "/api/tasks",
        json={"title": "Jog 2km", "goal_id": goal.json()["id"], "scheduled_date": "2026-12-27"},
        headers=headers,
    )
    assert task.status_code == 201
    task_id = task.json()["id"]

    # Null into NOT NULL field must return 422
    bad_put = client.put(f"/api/tasks/{task_id}", json={"title": None}, headers=headers)
    assert bad_put.status_code == 422

    triage = client.post(
        f"/api/tasks/{task_id}/triage",
        json={"action": "moved_tomorrow", "note": "Rainy evening"},
        headers=headers,
    )
    assert triage.status_code == 200
    assert triage.json()["action"] == "moved_tomorrow"

    summary = client.get("/api/analytics/summary", headers=headers)
    assert summary.status_code == 200
    assert summary.json()["tasks"]["total"] == 1

    pull = client.get("/api/sync/pull?since=0", headers=headers)
    assert pull.status_code == 200
    assert len(pull.json()["tasks"]) == 1

    push = client.post(
        "/api/sync/push",
        json={"tasks": [{"title": "Synced task", "status": "todo"}]},
        headers=headers,
    )
    assert push.status_code == 200
    assert push.json()["applied"]["tasks"] == 1


def test_selective_sharing_with_family_member(client):
    owner = signup(client, "mom@example.com", "Mom")
    member = signup(client, "kid@example.com", "Kid")
    outsider = signup(client, "stranger@example.com", "Stranger")
    owner_h, member_h = auth(owner["token"]), auth(member["token"])

    ws = client.post(
        "/api/workspaces", json={"name": "Family", "kind": "family"}, headers=owner_h
    ).json()
    invite = client.post(
        f"/api/workspaces/{ws['id']}/invites",
        json={"email": "kid@example.com", "role": "member"},
        headers=owner_h,
    ).json()
    assert client.post(
        "/api/invites/accept", json={"token": invite["token"]}, headers=member_h
    ).status_code == 200

    folder = client.post(
        "/api/life-sides", json={"name": "Home", "focus_status": "active"}, headers=owner_h
    ).json()
    other_folder = client.post(
        "/api/life-sides", json={"name": "Private", "focus_status": "active"}, headers=owner_h
    ).json()
    goal = client.post(
        "/api/goals", json={"title": "Family trip", "life_side_id": folder["id"]}, headers=owner_h
    ).json()
    task = client.post(
        "/api/tasks",
        json={"title": "Buy bread", "life_side_id": folder["id"], "goal_id": goal["id"]},
        headers=owner_h,
    ).json()
    secret_task = client.post(
        "/api/tasks",
        json={"title": "Secret gift", "life_side_id": other_folder["id"]},
        headers=owner_h,
    ).json()

    # Outsider cannot post into the workspace.
    assert client.post(
        "/api/shares",
        json={"workspace_id": ws["id"], "grantee_id": owner["user"]["id"],
              "entity_type": "life_side", "entity_id": folder["id"]},
        headers=auth(outsider["token"]),
    ).status_code == 404

    # Sharing with a non-member is rejected.
    assert client.post(
        "/api/shares",
        json={"workspace_id": ws["id"], "grantee_id": outsider["user"]["id"],
              "entity_type": "life_side", "entity_id": folder["id"]},
        headers=owner_h,
    ).status_code == 422

    # Member cannot share something they do not own.
    assert client.post(
        "/api/shares",
        json={"workspace_id": ws["id"], "grantee_id": owner["user"]["id"],
              "entity_type": "life_side", "entity_id": folder["id"]},
        headers=member_h,
    ).status_code == 404

    # Owner shares the whole folder with the member.
    shared = client.post(
        "/api/shares",
        json={"workspace_id": ws["id"], "grantee_id": member["user"]["id"],
              "entity_type": "life_side", "entity_id": folder["id"]},
        headers=owner_h,
    )
    assert shared.status_code == 201, shared.text
    share_id = shared.json()["id"]
    assert shared.json()["entity_title"] == "Home"
    assert shared.json()["grantee_name"] == "Kid"

    # A second share with the same target is idempotent.
    again = client.post(
        "/api/shares",
        json={"workspace_id": ws["id"], "grantee_id": member["user"]["id"],
              "entity_type": "life_side", "entity_id": folder["id"]},
        headers=owner_h,
    )
    assert again.status_code == 201 and again.json()["id"] == share_id

    mine = client.get(f"/api/shares?workspace_id={ws['id']}", headers=owner_h).json()
    assert len(mine) == 1 and mine[0]["id"] == share_id

    # Member sees the folder with its goal and task, but NOT anything from the private folder.
    received = client.get("/api/shared-with-me", headers=member_h)
    assert received.status_code == 200
    items = {(i["entity_type"], i["entity_id"]) for i in received.json()}
    assert ("life_side", folder["id"]) in items
    assert ("goal", goal["id"]) in items
    assert ("task", task["id"]) in items
    assert ("life_side", other_folder["id"]) not in items
    assert ("task", secret_task["id"]) not in items
    entry = next(i for i in received.json() if i["entity_id"] == folder["id"])
    assert entry["owner_name"] == "Mom" and entry["data"]["name"] == "Home"

    # Member's own sync pull is untouched: no shared rows leak into it.
    assert client.get("/api/sync/pull?since=0", headers=member_h).json()["life_sides"] == []

    # Only the owner can revoke.
    assert client.delete(f"/api/shares/{share_id}", headers=member_h).status_code == 403
    assert client.delete(f"/api/shares/{share_id}", headers=owner_h).status_code == 204
    assert client.get("/api/shared-with-me", headers=member_h).json() == []
