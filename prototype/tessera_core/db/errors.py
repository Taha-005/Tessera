"""One error type for everything the database functions refuse, with a message a person can act on."""

from __future__ import annotations


class Refused(ValueError):
    """A value or action the database does not accept (bad value, unknown term, duplicate...)."""


class NotFound(Refused):
    """The record asked for does not exist."""
