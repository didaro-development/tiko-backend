"""Life sides and sections router."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from ..db import connect, new_id, now_ms
from ..deps import CurrentUser
from ..schemas import LifeSideCreate, LifeSideOut, LifeSideUpdate, SectionCreate, SectionOut

router = APIRouter(prefix="/api", tags=["life-sides"])


@router.get("/life-sides", response_model=list[LifeSideOut])
def list_life_sides(user: CurrentUser):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM life_sides WHERE user_id = ? ORDER BY sort_order, created_at",
            (user["id"],),
        ).fetchall()
    return [LifeSideOut(**dict(r)) for r in rows]


@router.post("/life-sides", response_model=LifeSideOut, status_code=status.HTTP_201_CREATED)
def create_life_side(payload: LifeSideCreate, user: CurrentUser):
    side_id = payload.id or new_id()
    now = now_ms()
    with connect() as conn:
        if conn.execute("SELECT 1 FROM life_sides WHERE id = ?", (side_id,)).fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "Life side already exists")
        conn.execute(
            """INSERT INTO life_sides (id, user_id, name, color, icon, focus_status, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (side_id, user["id"], payload.name.strip(), payload.color, payload.icon,
             payload.focus_status, payload.sort_order, now, now),
        )
        row = conn.execute("SELECT * FROM life_sides WHERE id = ?", (side_id,)).fetchone()
    return LifeSideOut(**dict(row))


@router.put("/life-sides/{side_id}", response_model=LifeSideOut)
@router.patch("/life-sides/{side_id}", response_model=LifeSideOut)
def update_life_side(side_id: str, payload: LifeSideUpdate, user: CurrentUser):
    changes = payload.model_dump(exclude_unset=True)
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM life_sides WHERE id = ? AND user_id = ?", (side_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Life side not found")
        fields = {k: v for k, v in changes.items() if v is not None}
        if fields:
            assignments = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE life_sides SET {assignments}, updated_at = ? WHERE id = ?",
                list(fields.values()) + [now_ms(), side_id],
            )
        row = conn.execute("SELECT * FROM life_sides WHERE id = ?", (side_id,)).fetchone()
    return LifeSideOut(**dict(row))


@router.delete("/life-sides/{side_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_life_side(side_id: str, user: CurrentUser):
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM life_sides WHERE id = ? AND user_id = ?", (side_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Life side not found")
        conn.execute("DELETE FROM life_sides WHERE id = ?", (side_id,))
    return None


# ---- Sections ----

@router.get("/sections", response_model=list[SectionOut])
def list_sections(user: CurrentUser, life_side_id: str | None = None):
    with connect() as conn:
        if life_side_id:
            rows = conn.execute(
                "SELECT * FROM sections WHERE user_id = ? AND life_side_id = ? ORDER BY sort_order, created_at",
                (user["id"], life_side_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM sections WHERE user_id = ? ORDER BY sort_order, created_at",
                (user["id"],),
            ).fetchall()
    return [SectionOut(**dict(r)) for r in rows]


@router.post("/sections", response_model=SectionOut, status_code=status.HTTP_201_CREATED)
def create_section(payload: SectionCreate, user: CurrentUser):
    section_id = payload.id or new_id()
    now = now_ms()
    with connect() as conn:
        if conn.execute("SELECT 1 FROM sections WHERE id = ?", (section_id,)).fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "Section already exists")
        conn.execute(
            """INSERT INTO sections (id, user_id, life_side_id, name, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (section_id, user["id"], payload.life_side_id, payload.name.strip(), payload.sort_order, now, now),
        )
        row = conn.execute("SELECT * FROM sections WHERE id = ?", (section_id,)).fetchone()
    return SectionOut(**dict(row))


@router.delete("/sections/{section_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_section(section_id: str, user: CurrentUser):
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM sections WHERE id = ? AND user_id = ?", (section_id, user["id"])
        ).fetchone()
        if not existing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Section not found")
        conn.execute("DELETE FROM sections WHERE id = ?", (section_id,))
    return None
