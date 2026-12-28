"""Pydantic request/response schemas with strict validation."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

TaskStatus = Literal["todo", "in_progress", "done", "failed"]
TaskPriority = Literal["none", "low", "medium", "high", "urgent"]
Role = Literal["owner", "admin", "member"]
WorkspaceKind = Literal["organization", "family"]
FocusStatus = Literal["active", "maintenance", "paused"]
GoalScope = Literal["personal", "workspace"]
GoalHorizon = Literal["weekly", "monthly", "quarterly", "yearly", "long_term"]
GoalStatus = Literal["active", "completed", "paused", "abandoned"]
HabitKind = Literal["boolean", "numeric", "duration"]
FrequencyType = Literal["daily", "weekly", "custom"]
TriageAction = Literal["moved_tomorrow", "rescheduled", "completed", "deleted"]

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strip_non_empty(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        raise ValueError("Must not be empty or whitespace")
    return stripped


def _validate_iso_date(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not _ISO_DATE_RE.match(stripped):
        raise ValueError("Date must be in YYYY-MM-DD format")
    return stripped


# ---- Auth ----

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str | None = Field(default=None, max_length=80)
    display_name: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def check_name(self):
        value = _strip_non_empty(self.name or self.display_name or "")
        if not value:
            raise ValueError("Name is required")
        self.name = value
        return self


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    verified: bool = True
    verified_at: int | None = None
    eod_review_time: str = "21:00"
    created_at: int


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    eod_review_time: str | None = Field(default=None, max_length=10)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None) -> str | None:
        return _strip_non_empty(v)


class AuthResponse(BaseModel):
    token: str
    user: UserOut
    dev_code: str | None = None
    dev_otp: str | None = None


class VerifyRequest(BaseModel):
    code: str = Field(min_length=4, max_length=8)


class ResendResponse(BaseModel):
    message: str
    dev_code: str | None = None
    dev_otp: str | None = None


class ForgotRequest(BaseModel):
    email: EmailStr


class ResetRequest(BaseModel):
    email: EmailStr
    code: str = Field(min_length=4, max_length=8)
    password: str = Field(min_length=8, max_length=128)


class McpKeyCreate(BaseModel):
    name: str = Field(default="MCP Client", min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res


class McpKeyOut(BaseModel):
    id: str
    name: str
    key: str
    created_at: int


# ---- Workspaces / Orgs ----

class WorkspaceCreate(BaseModel):
    id: str | None = Field(default=None, min_length=8, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    kind: WorkspaceKind = "organization"
    description: str = Field(default="", max_length=400)
    color: str = Field(default="", max_length=20)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res


class WorkspaceOut(BaseModel):
    id: str
    name: str
    kind: WorkspaceKind = "organization"
    description: str = ""
    color: str = ""
    owner_id: str
    role: Role
    created_at: int


OrgCreate = WorkspaceCreate
OrgOut = WorkspaceOut


class MemberOut(BaseModel):
    user_id: str
    email: str
    name: str
    role: Role
    joined_at: int


class InviteCreate(BaseModel):
    email: EmailStr
    role: Literal["admin", "member"] = "member"


class InviteOut(BaseModel):
    id: str
    workspace_id: str
    org_id: str
    org_name: str
    workspace_name: str
    email: str
    role: Literal["admin", "member"]
    status: str
    token: str
    created_at: int


class InviteAccept(BaseModel):
    token: str = Field(min_length=8, max_length=128)


# ---- Life Sides & Sections ----

class LifeSideCreate(BaseModel):
    id: str | None = Field(default=None, min_length=4, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    color: str = Field(default="#6366f1", max_length=20)
    icon: str = Field(default="circle", max_length=40)
    focus_status: FocusStatus = "active"
    sort_order: int = 0

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res


class LifeSideUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    color: str | None = Field(default=None, max_length=20)
    icon: str | None = Field(default=None, max_length=40)
    focus_status: FocusStatus | None = None
    sort_order: int | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None) -> str | None:
        return _strip_non_empty(v)


class LifeSideOut(BaseModel):
    id: str
    user_id: str
    name: str
    color: str
    icon: str
    focus_status: FocusStatus
    sort_order: int
    created_at: int
    updated_at: int


class SectionCreate(BaseModel):
    id: str | None = Field(default=None, min_length=4, max_length=64)
    life_side_id: str | None = None
    name: str = Field(min_length=1, max_length=80)
    icon: str = Field(default="", max_length=40)
    color: str = Field(default="", max_length=20)
    sort_order: int = 0
    is_collapsed: bool = False

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res


class SectionOut(BaseModel):
    id: str
    user_id: str
    life_side_id: str | None
    name: str
    icon: str = ""
    color: str = ""
    sort_order: int
    is_collapsed: bool = False
    created_at: int
    updated_at: int


# ---- Goals ----

class GoalCreate(BaseModel):
    id: str | None = Field(default=None, min_length=4, max_length=64)
    scope: GoalScope = "personal"
    workspace_id: str | None = None
    life_side_id: str | None = None
    parent_goal_id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    horizon: GoalHorizon = "quarterly"
    target_date: str | None = None
    target_value: float | None = None
    current_value: float = 0
    unit: str = Field(default="", max_length=40)
    status: GoalStatus = "active"

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res

    @field_validator("target_date")
    @classmethod
    def check_target_date(cls, v: str | None) -> str | None:
        return _validate_iso_date(v)


class GoalUpdate(BaseModel):
    life_side_id: str | None = None
    parent_goal_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    horizon: GoalHorizon | None = None
    target_date: str | None = None
    target_value: float | None = None
    current_value: float | None = None
    unit: str | None = Field(default=None, max_length=40)
    status: GoalStatus | None = None

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str | None) -> str | None:
        return _strip_non_empty(v)

    @field_validator("target_date")
    @classmethod
    def check_target_date(cls, v: str | None) -> str | None:
        return _validate_iso_date(v)


class GoalOut(BaseModel):
    id: str
    user_id: str
    scope: GoalScope
    workspace_id: str | None
    life_side_id: str | None
    parent_goal_id: str | None
    title: str
    description: str
    horizon: GoalHorizon
    target_date: str | None
    target_value: float | None
    current_value: float
    unit: str
    status: GoalStatus
    created_at: int
    updated_at: int


# ---- Routines ----

class RoutineCreate(BaseModel):
    id: str | None = Field(default=None, min_length=4, max_length=64)
    life_side_id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    start_time: str | None = None
    duration_min: int | None = Field(default=None, ge=1, le=1440)
    days_mask: int = Field(default=127, ge=0, le=127)
    reminder_time: str | None = None
    alarm_enabled: bool = False
    active: bool = True

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res


class RoutineUpdate(BaseModel):
    life_side_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    start_time: str | None = None
    duration_min: int | None = Field(default=None, ge=1, le=1440)
    days_mask: int | None = Field(default=None, ge=0, le=127)
    reminder_time: str | None = None
    alarm_enabled: bool | None = None
    active: bool | None = None

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str | None) -> str | None:
        return _strip_non_empty(v)


class RoutineOut(BaseModel):
    id: str
    user_id: str
    life_side_id: str | None
    title: str
    description: str
    start_time: str | None
    duration_min: int | None
    days_mask: int
    reminder_time: str | None
    alarm_enabled: bool
    active: bool
    created_at: int
    updated_at: int


# ---- Habits ----

class HabitCreate(BaseModel):
    id: str | None = Field(default=None, min_length=4, max_length=64)
    life_side_id: str | None = None
    goal_id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    kind: HabitKind = "boolean"
    target_value: float = Field(default=1, gt=0)
    unit: str = Field(default="", max_length=40)
    frequency_type: FrequencyType = "daily"
    days_mask: int = Field(default=127, ge=0, le=127)
    target_per_week: int = Field(default=7, ge=1, le=7)
    reminder_time: str | None = None
    alarm_enabled: bool = False
    active: bool = True

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res


class HabitUpdate(BaseModel):
    life_side_id: str | None = None
    goal_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    kind: HabitKind | None = None
    target_value: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=40)
    frequency_type: FrequencyType | None = None
    days_mask: int | None = Field(default=None, ge=0, le=127)
    target_per_week: int | None = Field(default=None, ge=1, le=7)
    reminder_time: str | None = None
    alarm_enabled: bool | None = None
    active: bool | None = None

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str | None) -> str | None:
        return _strip_non_empty(v)


class HabitOut(BaseModel):
    id: str
    user_id: str
    life_side_id: str | None
    goal_id: str | None
    title: str
    kind: HabitKind
    target_value: float
    unit: str
    frequency_type: FrequencyType
    days_mask: int
    target_per_week: int
    reminder_time: str | None
    alarm_enabled: bool
    active: bool
    created_at: int
    updated_at: int


class HabitLogCreate(BaseModel):
    log_date: str
    value: float = 1
    completed: bool = True
    note: str = Field(default="", max_length=500)

    @field_validator("log_date")
    @classmethod
    def check_log_date(cls, v: str) -> str:
        res = _validate_iso_date(v)
        assert res is not None
        return res


class HabitLogOut(BaseModel):
    id: str
    habit_id: str
    user_id: str
    log_date: str
    value: float
    completed: bool
    note: str
    created_at: int


# ---- Tasks ----

class TaskCreate(BaseModel):
    id: str | None = Field(default=None, min_length=4, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    status: TaskStatus = "todo"
    priority: TaskPriority = "none"
    workspace_id: str | None = None
    life_side_id: str | None = None
    section_id: str | None = None
    goal_id: str | None = None
    goal_impact: float = 1
    routine_id: str | None = None
    group_name: str = Field(default="", max_length=100)
    scheduled_date: str | None = None
    due_date: str | None = None
    start_time: str | None = None
    duration_min: int | None = Field(default=None, ge=1, le=1440)
    reminder_at: str | None = None
    alarm_enabled: bool = False
    check_in_prompt: str | None = Field(default=None, max_length=500)
    recurrence_rule: str | None = Field(default=None, max_length=200)
    subtasks_json: str = Field(default="[]")
    assignee_id: str | None = None

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str) -> str:
        res = _strip_non_empty(v)
        assert res is not None
        return res

    @field_validator("scheduled_date", "due_date")
    @classmethod
    def check_dates(cls, v: str | None) -> str | None:
        return _validate_iso_date(v)


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    life_side_id: str | None = None
    section_id: str | None = None
    goal_id: str | None = None
    goal_impact: float | None = None
    routine_id: str | None = None
    group_name: str | None = Field(default=None, max_length=100)
    scheduled_date: str | None = None
    due_date: str | None = None
    start_time: str | None = None
    duration_min: int | None = Field(default=None, ge=1, le=1440)
    reminder_at: str | None = None
    alarm_enabled: bool | None = None
    check_in_prompt: str | None = Field(default=None, max_length=500)
    recurrence_rule: str | None = Field(default=None, max_length=200)
    subtasks_json: str | None = None
    assignee_id: str | None = None

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str | None) -> str | None:
        return _strip_non_empty(v)

    @field_validator("scheduled_date", "due_date")
    @classmethod
    def check_dates(cls, v: str | None) -> str | None:
        return _validate_iso_date(v)


class TaskOut(BaseModel):
    id: str
    user_id: str
    workspace_id: str | None = None
    org_id: str | None = None
    life_side_id: str | None = None
    section_id: str | None = None
    goal_id: str | None = None
    goal_impact: float = 1
    routine_id: str | None = None
    group_name: str = ""
    title: str
    description: str
    status: TaskStatus
    priority: TaskPriority
    scheduled_date: str | None = None
    due_date: str | None = None
    start_time: str | None = None
    duration_min: int | None = None
    reminder_at: str | None = None
    alarm_enabled: bool = False
    check_in_prompt: str | None = None
    recurrence_rule: str | None = None
    subtasks_json: str = "[]"
    assignee_id: str | None = None
    created_by: str
    created_at: int
    updated_at: int


class TaskListOut(BaseModel):
    tasks: list[TaskOut]
    server_time: int


class TaskTriageRequest(BaseModel):
    action: TriageAction
    new_date: str | None = None
    note: str = Field(default="", max_length=500)

    @field_validator("new_date")
    @classmethod
    def check_new_date(cls, v: str | None) -> str | None:
        return _validate_iso_date(v)


class TaskTriageLogOut(BaseModel):
    id: str
    task_id: str
    user_id: str
    action: TriageAction
    note: str
    new_date: str | None
    created_at: int


class SyncPushRequest(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list, max_length=2000)
    life_sides: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    sections: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)
    goals: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)
    habits: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    habit_logs: list[dict[str, Any]] = Field(default_factory=list, max_length=5000)
    routines: list[dict[str, Any]] = Field(default_factory=list, max_length=500)


class SectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    icon: str | None = Field(default=None, max_length=40)
    color: str | None = Field(default=None, max_length=20)
    sort_order: int | None = None
    is_collapsed: bool | None = None


class MessageOut(BaseModel):
    message: str


# ---- Selective sharing ----

ShareEntityType = Literal["life_side", "section", "task", "goal", "habit", "routine"]


class ShareCreate(BaseModel):
    workspace_id: str = Field(min_length=4, max_length=64)
    grantee_id: str = Field(min_length=4, max_length=64)
    entity_type: ShareEntityType
    entity_id: str = Field(min_length=1, max_length=64)


class ShareOut(BaseModel):
    id: str
    workspace_id: str
    owner_id: str
    grantee_id: str
    grantee_name: str = ""
    entity_type: ShareEntityType
    entity_id: str
    entity_title: str = ""
    created_at: int


class SharedItemOut(BaseModel):
    """A record another member shared with the caller (read-only view)."""

    owner_id: str
    owner_name: str
    entity_type: ShareEntityType
    entity_id: str
    entity_title: str
    workspace_id: str
    data: dict[str, Any]

