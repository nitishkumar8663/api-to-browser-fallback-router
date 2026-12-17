"""Errors for the fallback router."""

from __future__ import annotations


class RouterError(Exception):
    """Base error for the fallback router."""


class BrowserError(RouterError):
    """The browser leg failed (launch, navigation, extraction, teardown)."""
