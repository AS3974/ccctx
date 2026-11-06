"""Database connection helper."""
import os
from contextlib import contextmanager

import psycopg
from dotenv import load_dotenv

load_dotenv()


def _conninfo() -> str:
    return (
        f"host={os.getenv('CCCTX_DB_HOST', 'localhost')} "
        f"port={os.getenv('CCCTX_DB_PORT', '5433')} "
        f"dbname={os.getenv('CCCTX_DB_NAME', 'ccctx')} "
        f"user={os.getenv('CCCTX_DB_USER', 'ccctx')} "
        f"password={os.getenv('CCCTX_DB_PASSWORD', '')}"
    )


@contextmanager
def connect():
    """Yield a connection; commits on clean exit, rolls back on error."""
    conn = psycopg.connect(_conninfo())
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
