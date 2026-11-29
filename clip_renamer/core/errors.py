"""Typed domain and application error hierarchy (0 Qt)."""

from __future__ import annotations

from typing import Any


class ClipRenamerError(Exception):
    """Base error mapped cleanly across GUI, CLI (exit codes), and MCP JSON envelopes."""

    code: str = "error"
    exit_code: int = 1

    def __init__(self, message: str, *, code: str | None = None, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": str(self)}
        if self.details:
            payload["details"] = self.details
        return payload


class ValidationError(ClipRenamerError):
    code = "validation_error"
    exit_code = 2


class NotFoundError(ClipRenamerError):
    code = "not_found"
    exit_code = 2


class ConflictError(ClipRenamerError):
    code = "conflict"
    exit_code = 2


class ConfirmationRequiredError(ClipRenamerError):
    code = "confirmation_required"
    exit_code = 2


class ExternalServiceError(ClipRenamerError):
    code = "external_service_error"
    exit_code = 1
