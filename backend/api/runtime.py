"""Process-wide execution bindings and security service access."""

from threading import RLock

from functools import lru_cache
from execution import sessions as registry
from execution.context import ExecutionContext
from security.service import get_security_services


class AgentRuntime:
    def __init__(self):
        self._lock = registry.lock
        self._sessions = registry.sessions
        self._last_replies = {}

    @property
    def security(self):
        return get_security_services()

    def session_lock(self, session_id):
        return registry.session_lock(session_id)

    def create_session(self, principal, protocol, session_id):
        session = ExecutionContext(
            principal=principal,
            principal_id=principal.principal_id,
            user_id=principal.user_id,
            session_id=session_id,
            protocol=protocol,
        )
        with self._lock:
            self._sessions[session_id] = session
            self._last_replies[session_id] = None
            registry.locks[session_id] = RLock()
        return session_id

    def get_session(self, session_id):
        with self._lock:
            return self._sessions.get(session_id)

    def discard_session(self, session_id):
        with self.session_lock(session_id), self._lock:
            session = self._sessions.pop(session_id, None)
            if session:
                session.__dict__.clear()
                session.__dict__.update(ExecutionContext().__dict__)
            self._last_replies.pop(session_id, None)

    def get_last_reply(self, session_id):
        with self._lock:
            return self._last_replies.get(session_id)

    def set_last_reply(self, session_id, reply):
        with self._lock:
            self._last_replies[session_id] = reply
            session = self._sessions.get(session_id)
            if session:
                session.reply_lifecycle_id = session.lifecycle_id


@lru_cache(maxsize=1)
def get_runtime():
    return AgentRuntime()
