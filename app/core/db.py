import json
from contextlib import contextmanager
from functools import lru_cache

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.core.config import settings


def _database_url():
    url = settings().database_url
    if not url:
        raise RuntimeError("DATABASE_URL is missing from .env")
    return url


def _new_pool(**kwargs):
    return ConnectionPool(_database_url(), min_size=1, max_size=10, open=True,
                          check=ConnectionPool.check_connection,
                          kwargs={'row_factory': dict_row, 'connect_timeout': 10, **kwargs})


@lru_cache(maxsize=1)
def pool():
    return _new_pool()


@lru_cache(maxsize=1)
def checkpoint_pool():
    # The LangGraph checkpointer requires autocommit connections.
    return _new_pool(autocommit=True, prepare_threshold=0)


@contextmanager
def connection():
    """One transaction: committed on success, rolled back on error."""
    with pool().connection() as conn:
        yield conn


def audit(conn, actor, tenant, action, detail):
    conn.execute('INSERT INTO audit_events (actor,tenant_id,action,detail) VALUES (%s,%s,%s,%s)',
                 (actor, tenant, action, json.dumps(detail, default=str)))
