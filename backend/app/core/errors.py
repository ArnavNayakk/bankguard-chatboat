"""Domain error taxonomy. Every error carries a stable code; customers see `public_message` only,
never a stack trace or internal detail."""

from __future__ import annotations


class BankGuardError(Exception):
    code = "INTERNAL_ERROR"
    http_status = 500
    public_message = "Something went wrong on our side. No action was taken. Please try again."

    def __init__(self, detail: str = "", *, public_message: str | None = None) -> None:
        super().__init__(detail or self.code)
        self.detail = detail
        if public_message:
            self.public_message = public_message


class AuthenticationRequired(BankGuardError):
    code = "AUTHENTICATION_REQUIRED"
    http_status = 401
    public_message = "Please start a demo session first."


class Forbidden(BankGuardError):
    code = "FORBIDDEN"
    http_status = 403
    public_message = "You are not authorised to access this resource."


class NotFound(BankGuardError):
    code = "NOT_FOUND"
    http_status = 404
    public_message = "The requested resource was not found."


class InvalidInput(BankGuardError):
    code = "INVALID_INPUT"
    http_status = 422
    public_message = "The request was not valid."


class RateLimited(BankGuardError):
    code = "RATE_LIMITED"
    http_status = 429
    public_message = "Too many requests. Please wait a moment and try again."


class FeatureDisabled(BankGuardError):
    code = "FEATURE_DISABLED"
    http_status = 503
    public_message = "This feature is not enabled in the current environment."


class ConfigurationError(BankGuardError):
    code = "CONFIGURATION_ERROR"


class CorpusError(BankGuardError):
    code = "CORPUS_ERROR"
    public_message = "Our policy library is temporarily unavailable, so I cannot give a verified answer."


class PersistenceError(BankGuardError):
    code = "PERSISTENCE_ERROR"
    public_message = "We could not save your request. No request was created. Please try again."


class PayloadTooLarge(BankGuardError):
    code = "PAYLOAD_TOO_LARGE"
    http_status = 413
    public_message = "Request body is too large."


class Conflict(BankGuardError):
    code = "CONFLICT"
    http_status = 409
    public_message = "That operation is already in progress."


class UpstreamUnavailable(BankGuardError):
    code = "UPSTREAM_UNAVAILABLE"
    http_status = 503
    public_message = "Your account details are temporarily unavailable. Nothing was assumed. Please try again."
