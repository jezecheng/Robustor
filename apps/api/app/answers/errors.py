"""Small answer-domain errors, without introducing a shared DTO or ORM."""

from __future__ import annotations

from typing import Any


class AnswerError(ValueError):
    def __init__(self, status_code: int, code: str, detail: str, **context: Any) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.context = context

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "detail": self.detail, **self.context}
