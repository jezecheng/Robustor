"""Stable workflow errors shared by the API and workers."""

from __future__ import annotations

from fastapi import HTTPException


class WorkflowError(HTTPException):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        current_revision: int | None = None,
        **context,
    ) -> None:
        detail = {"code": code, "detail": message, **context}
        if current_revision is not None:
            detail["current_revision"] = current_revision
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.current_revision = current_revision


class InvalidPatch(ValueError):
    """Pure helpers do not import the database or create HTTP transactions."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
