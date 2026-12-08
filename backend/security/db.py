"""Transaction helpers for PostgreSQL security operations."""

from contextlib import contextmanager

from database import get_connection


@contextmanager
def write_transaction(connection=None, busy_timeout_ms: int = 15_000):
    """Acquire the owner lock before checking or changing security state."""
    own_connection = connection is None
    active = connection or get_connection()
    try:
        active.lock_owner()
        yield active
        active.commit()
    except Exception:
        active.rollback()
        raise
    finally:
        if own_connection:
            active.close()


@contextmanager
def read_connection():
    connection = get_connection()
    try:
        yield connection
        connection.rollback()
    finally:
        connection.close()
