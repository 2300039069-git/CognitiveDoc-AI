import logging
from typing import Optional
import psycopg2
from psycopg2.pool import ThreadedConnectionPool
from psycopg2.extras import DictCursor
from app.core.config import DATABASE_URL

logger = logging.getLogger(__name__)

_pool: Optional[ThreadedConnectionPool] = None


class _PooledConnection:
    """Wrapper returning pooled PostgreSQL connections cleanly on .close()."""

    def __init__(self, pool: ThreadedConnectionPool, conn):
        self._pool = pool
        self._conn = conn
        self._closed = False

    def cursor(self, *args, **kwargs):
        kwargs.setdefault("cursor_factory", DictCursor)
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        if not self._closed:
            self._closed = True
            try:
                if not self._conn.closed:
                    self._conn.rollback()
            except Exception:
                pass
            self._pool.putconn(self._conn)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _get_pool() -> ThreadedConnectionPool:
    global _pool
    if _pool is None:
        if not DATABASE_URL:
            raise RuntimeError("DATABASE_URL is not configured. Set your Supabase PostgreSQL connection string in .env.")
        _pool = ThreadedConnectionPool(
            minconn=1,
            maxconn=10,
            dsn=DATABASE_URL,
            sslmode="require",
            connect_timeout=10,
        )
        logger.info("Initialized Supabase PostgreSQL connection pool.")
    return _pool


def get_db_connection() -> _PooledConnection:
    """Get a pooled Supabase PostgreSQL connection."""
    pool = _get_pool()
    conn = pool.getconn()
    # Recover if a pooled connection was dropped remotely
    try:
        if conn.closed:
            pool.putconn(conn, close=True)
            conn = pool.getconn()
    except Exception:
        pool.putconn(conn, close=True)
        conn = pool.getconn()
    return _PooledConnection(pool, conn)


def is_supabase_connected() -> bool:
    """Verify live connectivity to Supabase PostgreSQL."""
    if not DATABASE_URL:
        return False
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        return True
    except Exception as exc:
        logger.error(f"Supabase PostgreSQL connectivity check failed: {exc}")
        return False
    finally:
        if conn is not None:
            conn.close()


def init_db():
    """Initialize all tables and indexes in Supabase PostgreSQL."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        role TEXT DEFAULT 'user',
        is_active INTEGER DEFAULT 1,
        organization TEXT DEFAULT 'General',
        tier TEXT DEFAULT 'Pro',
        created_at TEXT NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_email_lower ON users (LOWER(email))")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS documents (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        filename TEXT NOT NULL,
        original_name TEXT NOT NULL,
        file_path TEXT NOT NULL,
        file_type TEXT NOT NULL,
        file_size BIGINT DEFAULT 0,
        char_count INTEGER DEFAULT 0,
        word_count INTEGER DEFAULT 0,
        page_count INTEGER DEFAULT 1,
        extracted_text TEXT NOT NULL,
        status TEXT DEFAULT 'processed',
        tags TEXT DEFAULT '[]',
        uploaded_at TEXT NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_documents_user_id ON documents (user_id)")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS summaries (
        id TEXT PRIMARY KEY,
        doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        summary_type TEXT NOT NULL,
        length_type TEXT NOT NULL,
        executive_summary TEXT NOT NULL,
        bullet_points TEXT NOT NULL,
        key_takeaways TEXT NOT NULL,
        entities TEXT DEFAULT '[]',
        confidence_score DOUBLE PRECISION DEFAULT 0.95,
        compression_ratio DOUBLE PRECISION DEFAULT 0.25,
        reading_time_saved_min DOUBLE PRECISION DEFAULT 5.0,
        model_used TEXT DEFAULT 'Hybrid-TextRank-T5',
        language TEXT DEFAULT 'en',
        created_at TEXT NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_summaries_doc_id ON summaries (doc_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_summaries_user_id ON summaries (user_id)")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS chat_messages (
        id TEXT PRIMARY KEY,
        doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        sender TEXT NOT NULL,
        message TEXT NOT NULL,
        citations TEXT DEFAULT '[]',
        confidence_score DOUBLE PRECISION DEFAULT 0.92,
        latency_ms DOUBLE PRECISION DEFAULT 150.0,
        created_at TEXT NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_chat_messages_doc_id ON chat_messages (doc_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_chat_messages_user_id ON chat_messages (user_id)")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS feedback (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        user_email TEXT NOT NULL,
        doc_id TEXT,
        rating INTEGER NOT NULL,
        category TEXT NOT NULL,
        message TEXT NOT NULL,
        status TEXT DEFAULT 'pending',
        created_at TEXT NOT NULL
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS system_logs (
        id TEXT PRIMARY KEY,
        level TEXT NOT NULL,
        module TEXT NOT NULL,
        message TEXT NOT NULL,
        latency_ms DOUBLE PRECISION DEFAULT 0.0,
        memory_mb DOUBLE PRECISION DEFAULT 0.0,
        created_at TEXT NOT NULL
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS password_resets (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        code TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_password_resets_email ON password_resets (LOWER(email))")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS registration_otps (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        code TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_registration_otps_email ON registration_otps (LOWER(email))")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS email_verifications (
        id TEXT PRIMARY KEY,
        token TEXT UNIQUE NOT NULL,
        email TEXT NOT NULL,
        full_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        organization TEXT DEFAULT 'General',
        expires_at TEXT NOT NULL,
        used INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """)

    conn.commit()
    conn.close()
    logger.info("Supabase PostgreSQL schema initialized successfully.")
