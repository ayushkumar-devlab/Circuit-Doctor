import contextlib
from collections.abc import Iterator
from typing import Any, Callable, Optional


class PostgresConfigurationError(ValueError):
    """Raised when PostgreSQL is selected without a valid DATABASE_URL."""


def validate_database_url(database_url: Optional[str]) -> str:
    """Validate that DATABASE_URL is configured without exposing its value."""
    clean = (database_url or "").strip()
    if not clean:
        raise PostgresConfigurationError(
            "DATABASE_URL must be configured when SESSION_STORE='postgres'."
        )
    return clean


class PostgresDatabase:
    """Shared lightweight psycopg 3 connection helper for PostgreSQL persistence."""

    def __init__(
        self,
        database_url: Optional[str],
        *,
        connect_timeout: int = 15,
        connect_fn: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._database_url = validate_database_url(database_url)
        self._connect_timeout = max(1, int(connect_timeout))
        self._connect_fn = connect_fn

    def _open_connection(self) -> Any:
        if self._connect_fn is not None:
            return self._connect_fn(
                self._database_url,
                connect_timeout=self._connect_timeout,
            )
        import psycopg

        return psycopg.connect(
            self._database_url,
            connect_timeout=self._connect_timeout,
            prepare_threshold=None,
        )

    @contextlib.contextmanager
    def connection(self) -> Iterator[Any]:
        """Open a short-lived PostgreSQL connection and always close it."""
        conn = self._open_connection()
        try:
            yield conn
        finally:
            close_fn = getattr(conn, "close", None)
            if callable(close_fn):
                close_fn()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[Any]:
        """Execute work inside a PostgreSQL transaction and always close the connection."""
        with self.connection() as conn:
            tx_factory = getattr(conn, "transaction", None)
            if callable(tx_factory):
                with tx_factory():
                    yield conn
            else:
                try:
                    yield conn
                    commit_fn = getattr(conn, "commit", None)
                    if callable(commit_fn):
                        commit_fn()
                except Exception:
                    rollback_fn = getattr(conn, "rollback", None)
                    if callable(rollback_fn):
                        rollback_fn()
                    raise
