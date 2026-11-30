from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from psycopg import InterfaceError, OperationalError
from psycopg.errors import DeadlockDetected, QueryCanceled, SerializationFailure, UniqueViolation
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from .telemetry import child_span


class StorageUnavailable(Exception):
    pass


class WriteConflict(Exception):
    def __init__(self, constraint: str | None) -> None:
        super().__init__("Конфликт при сохранении.")
        self.constraint = constraint


type Row = dict[str, Any]
type Store = ConnectionPool[Any]


def make_pool(dsn: str) -> Store:
    return ConnectionPool(
        dsn,
        kwargs={
            "row_factory": dict_row,
            "connect_timeout": 3,
            "options": "-c statement_timeout=3500",
        },
        min_size=1,
        max_size=10,
        timeout=4,
        open=False,
    )


class Transaction:
    def __init__(self, pool: Store) -> None:
        self.pool = pool

    @contextmanager
    def open(self) -> Iterator[Queries]:
        try:
            with child_span("postgres.transaction", **{"db.system.name": "postgresql"}):
                with self.pool.connection() as connection:
                    yield Queries(connection)
        except UniqueViolation as error:
            raise WriteConflict(error.diag.constraint_name) from error
        except (
            PoolTimeout,
            OperationalError,
            InterfaceError,
            QueryCanceled,
            SerializationFailure,
            DeadlockDetected,
        ) as error:
            raise StorageUnavailable("Хранилище временно недоступно.") from error


class Queries:
    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def one(self, query: str, *params: object) -> Row | None:
        result: Row | None = self.connection.execute(query, params).fetchone()
        return result

    def all(self, query: str, *params: object) -> list[Row]:
        result: list[Row] = self.connection.execute(query, params).fetchall()
        return result

    def execute(self, query: str, *params: object) -> None:
        self.connection.execute(query, params)

    def many(self, query: str, params: Sequence[Sequence[object]]) -> None:
        with self.connection.cursor() as cursor:
            cursor.executemany(query, params)
