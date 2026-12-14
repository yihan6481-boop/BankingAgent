"""Compatibility exports for existing structured clients; implementation is R1."""

from foundation.contracts import Call, feedback, classify  # noqa: F401
from foundation.drafts import GoalStore, TransferDraft, normalized, inspect, public, merge  # noqa: F401
from foundation.service import recover_preparation  # noqa: F401
from foundation.gateway import run  # noqa: F401
