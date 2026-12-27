"""Backward-compatible alias module re-exporting workspaces router."""
from __future__ import annotations

from .workspaces import router

__all__ = ["router"]
