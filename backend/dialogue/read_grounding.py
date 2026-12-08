"""Render verified read results directly from the current owned call rows."""

from .answer_contract import call_fact
from .projection import safe_text
from .read_results import effective


def grounded_read(principal, dialogue_id, turn_id, calls):
    # The loop owns the turn lease and obtained these rows from the owned turn.
    # Authorization snapshots still pass their original scope/revocation checks.
    lines = []
    for supplied in calls:
        call = effective(supplied, principal, dialogue_id, turn_id)
        kind, text = call_fact(call)
        if kind not in {"source", "context"} and text:
            lines.append(safe_text(text))
    return "\n\n".join(dict.fromkeys(lines))
