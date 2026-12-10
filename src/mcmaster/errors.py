"""Exception types raised by :mod:`mcmaster`."""

from __future__ import annotations

from typing import Optional


class McMasterError(Exception):
    """Base class for every error raised by this package."""


class SessionError(McMasterError):
    """The browser/session bootstrap could not establish a usable session."""


class AuthenticationError(McMasterError):
    """McMaster rejected the request (Akamai bot check) and refreshing did not help.

    Usually means the headless browser is being blocked, the IP is rate limited,
    or the site changed. Try again later, or run ``mcm auth --refresh``.
    """


class RateLimited(McMasterError):
    """Too many requests were made in a short window."""


class NotFound(McMasterError):
    """The part number or query does not exist."""


class NoResults(McMasterError):
    """The query returned no product table."""

    def __init__(self, query: str, message: Optional[str] = None) -> None:
        super().__init__(message if message is not None else f"no results for {query!r}")
        self.query = query


class DownloadError(McMasterError):
    """A CAD or image file could not be downloaded."""
