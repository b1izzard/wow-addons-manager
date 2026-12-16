"""Exceptions that are reported to the user as plain error messages."""

from __future__ import annotations


class WamError(Exception):
    """Base class for all expected, user facing errors."""


class ConfigError(WamError):
    """Missing or invalid configuration (paths, keys, options)."""


class NetError(WamError):
    """Network level failure (DNS, TLS, timeouts, ...)."""


class HttpError(NetError):
    def __init__(self, status: int, url: str, message: str = "", headers: dict | None = None):
        self.status = status
        self.url = url
        self.message = message or ""
        self.headers = headers or {}
        text = f"HTTP {status} from {url}"
        if self.message:
            text += f": {self.message}"
        super().__init__(text)


class CurseForgeError(WamError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GitHubError(WamError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class InstallError(WamError):
    """Downloading or unpacking an addon failed."""


class DistributionDenied(InstallError):
    """The CurseForge author does not allow downloads through third-party tools."""
