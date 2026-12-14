"""Short-lived financial read snapshots; metadata and writes stay outside."""

from contextlib import contextmanager
from functools import wraps

from database import require_postgres


@contextmanager
def snapshot():
    from .pg02 import read_snapshot

    require_postgres()
    with read_snapshot():
        yield


def financial_read(function):
    @wraps(function)
    def run(*args, **kwargs):
        # Pool acquisition/BEGIN can fail before the service's own try block.
        import psycopg
        from .errors import StorageError
        from .pg02 import read_snapshot

        require_postgres()
        try:
            with read_snapshot():
                return function(*args, **kwargs)
        except (StorageError, psycopg.Error):
            return dict(
                success=False,
                error_code="analysis_data_unavailable",
                message="账单数据不可用，请稍后重试",
                data=None,
            )

    return run
