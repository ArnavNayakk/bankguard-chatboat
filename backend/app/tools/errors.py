"""Exceptions named exactly as in data/tools.md."""


class ToolError(Exception):
    """Base class for supplied-tool failures."""


class CustomerNotFound(ToolError):
    """get_account_state / raise_service_request: unknown customer id."""


class UpstreamTimeout(ToolError):
    """get_account_state: deliberate simulated upstream timeout (~1 call in 12)."""


class InvalidCategory(ToolError):
    """raise_service_request: category is not a POL-SVC-006 queue. The tool never guesses."""


class ToolAuthorizationError(ToolError):
    """A tool was asked to act for a customer outside the authorised request scope."""
