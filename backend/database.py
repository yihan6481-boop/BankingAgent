"""Business connection facade over the existing PostgreSQL UoW. No fallback."""

from storage.config import pg02_enabled
from storage.errors import StorageError, Code


def require_postgres():
    if not pg02_enabled():
        raise StorageError(Code.CONFIG)


def get_connection(busy_timeout_ms=None):
    require_postgres()
    from storage.pg02 import get_connection as connect

    return connect()


def initialize_database():
    require_postgres()
    from storage.pg02 import store

    store()  # Readiness only. Schema/seed are explicit administration operations.
