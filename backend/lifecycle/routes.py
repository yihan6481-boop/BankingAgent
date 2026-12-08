"""Task response helpers shared by the authenticated HTTP adapters."""

from api.runtime import get_runtime
from execution.sessions import session_for
from lifecycle.views import task_response

from .application import prepare_structured
from .store import TaskStore


def create(session_id, body, principal, **kwargs):
    data = prepare_structured(session_id, body, principal, **kwargs)
    record = TaskStore().load(data["task"]["task"]["task_id"], principal)
    return task_response(record, session_for(session_id))


def perform(session_id, task_id, body, action, principal):
    from .application import perform as apply

    apply(session_id, task_id, body, action, principal)
    record = TaskStore().load(task_id, principal)
    session = session_for(session_id)
    get_runtime().set_last_reply(session_id, None)
    return task_response(record, session)
