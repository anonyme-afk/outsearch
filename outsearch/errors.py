"""Typed errors that map cleanly to MCP tool failures."""

from __future__ import annotations


class OutsearchError(Exception):
    """Base class for all expected engine errors."""

    code = "outsearch_error"

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, str]:
        data = {"code": self.code, "message": self.message}
        if self.detail:
            data["detail"] = self.detail
        return data


class ValidationError(OutsearchError):
    code = "validation_error"


class SecurityError(OutsearchError):
    code = "security_error"


class UnsafeURLError(SecurityError):
    code = "unsafe_url"


class FetchError(OutsearchError):
    code = "fetch_error"


class ExtractionError(OutsearchError):
    code = "extraction_error"


class ProviderError(OutsearchError):
    code = "provider_error"


class RateLimitedError(ProviderError):
    code = "rate_limited"


class TimeoutError_(OutsearchError):
    code = "timeout"


class NotFoundError(OutsearchError):
    code = "not_found"


class CancelledError(OutsearchError):
    code = "cancelled"
