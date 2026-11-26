import psycopg2
from psycopg2 import Error, extras
from psycopg2.pool import ThreadedConnectionPool
import os
import logging
from contextlib import contextmanager
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DATABASE_URL = None if os.getenv("TESTING") == "1" else os.getenv("DATABASE_URL")

_connection_pool: ThreadedConnectionPool | None = None

def get_pool() -> ThreadedConnectionPool | None:
    global _connection_pool
    if _connection_pool is None and DATABASE_URL:
        try:
            # Set keepalives so Neon / cloud Postgres does not drop idle sockets silently
            _connection_pool = ThreadedConnectionPool(
                minconn=2,
                maxconn=15,
                dsn=DATABASE_URL,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=5
            )
            logger.info("Database connection pool initialized (min=2, max=15).")
        except Error as e:
            logger.error(f"Error initializing connection pool: {e}")
    return _connection_pool

def get_db_connection():
    """Get a healthy database connection from the connection pool with auto-reconnect."""
    pool = get_pool()
    if pool is None:
        if DATABASE_URL:
            # Fallback direct connection if pool fails
            try:
                return psycopg2.connect(DATABASE_URL)
            except Error as e:
                logger.error(f"Fallback connection failed: {e}")
        return None

    try:
        conn = pool.getconn()
        # Verify connection is alive (Neon sleep recovery)
        if conn.closed != 0:
            pool.putconn(conn, close=True)
            conn = pool.getconn()
        else:
            try:
                with conn.cursor() as test_cur:
                    test_cur.execute("SELECT 1;")
            except Exception:
                # Connection dropped by server; replace it
                pool.putconn(conn, close=True)
                conn = pool.getconn()
        return conn
    except Error as e:
        logger.error(f"Error getting connection from pool: {e}")
        return None

def release_db_connection(conn, close=False):
    """Return a connection back to the connection pool."""
    pool = get_pool()
    if pool is not None and conn is not None:
        try:
            pool.putconn(conn, close=close)
        except Error as e:
            logger.error(f"Error returning connection to pool: {e}")
    elif conn is not None and not close:
        try:
            conn.close()
        except Exception:
            pass

@contextmanager
def get_db_cursor(commit=False, dict_cursor=True):
    """
    Context manager that safely acquires a connection, yields a cursor,
    and returns the connection back to the pool cleanly.
    """
    conn = get_db_connection()
    if conn is None:
        raise HTTPException_DB_Error("Database unavailable")

    factory = psycopg2.extras.DictCursor if dict_cursor else None
    cur = conn.cursor(cursor_factory=factory)
    try:
        yield cur
        if commit:
            conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"Database transaction error: {e}")
        raise e
    finally:
        cur.close()
        release_db_connection(conn)

class HTTPException_DB_Error(Exception):
    pass

def init_db():
    conn = get_db_connection()
    if conn is not None:
        try:
            cursor = conn.cursor()
            
            # 1. Users Table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                total_storage_used BIGINT DEFAULT 0,
                storage_quota_bytes BIGINT DEFAULT NULL,
                is_admin BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            
            # 2. Folders Table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS folders (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                parent_id TEXT REFERENCES folders(id),
                is_pinned BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            """)

            # 3. Files Metadata Table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS files (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                type TEXT NOT NULL,
                size BIGINT NOT NULL,
                s3_key TEXT NOT NULL,
                is_starred BOOLEAN DEFAULT FALSE,
                is_trashed BOOLEAN DEFAULT FALSE,
                folder_id TEXT REFERENCES folders(id),
                uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            """)

            # 4. Refresh Tokens Table (Rotation & Revocation)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS refresh_tokens (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TIMESTAMP NOT NULL,
                revoked_at TIMESTAMP DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # 5. Persistent IP Bans & Violation Tracking
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS ip_bans (
                ip TEXT PRIMARY KEY,
                violations_count INT DEFAULT 0,
                banned_until TIMESTAMP,
                last_violation TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # Create Indexes
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_files_user_id ON files(user_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_files_folder_id ON files(folder_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_folders_user_id ON folders(user_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_folders_parent_id ON folders(parent_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_refresh_tokens_hash ON refresh_tokens(token_hash);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user_id ON refresh_tokens(user_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_ip_bans_banned_until ON ip_bans(banned_until);")
            
            conn.commit()

            # Migrations for existing DBs
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN DEFAULT FALSE;")
                cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS storage_quota_bytes BIGINT DEFAULT NULL;")
                cursor.execute("ALTER TABLE folders ADD COLUMN IF NOT EXISTS is_pinned BOOLEAN DEFAULT FALSE;")
                conn.commit()
            except Error:
                conn.rollback()

            logger.info("Database tables and indexes initialized successfully.")
        except Error as e:
            logger.error(f"Error creating tables/indexes: {e}")
        finally:
            cursor.close()
            release_db_connection(conn)
    else:
        logger.error("Error! cannot create the database connection.")

# Initialize the DB if configured
if DATABASE_URL:
    try:
        init_db()
    except Exception as e:
        logger.warning(f"Database init warning (can proceed if offline): {e}")
else:
    logger.warning("WARNING: DATABASE_URL not found in environment. Database not initialized.")
