"""Privacy-engine exceptions.

Messages are fixed, safe texts. They never contain the value being masked, the record, or the raw
input of a policy, so they can be logged or shown without leaking data.
"""

from __future__ import annotations


class PrivacyError(Exception):
    """Base class for privacy-engine errors."""


class MaskingError(PrivacyError):
    """A value could not be masked (unsupported type, unknown strategy, invalid reveal counts)."""


class PolicyValidationError(PrivacyError):
    """A policy rule is malformed or unsafe. ``problems`` lists field locations and error kinds only."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("invalid privacy policy rule: " + "; ".join(problems))
