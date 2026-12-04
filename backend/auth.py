import bcrypt
from jose import jwt
import os
import secrets
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
import logging
import re
import database

logger = logging.getLogger(__name__)

# Use a secure random string or load from ENV
SECRET_KEY = os.getenv("JWT_SECRET_KEY")
if not SECRET_KEY:
    raise ValueError("JWT_SECRET_KEY environment variable is required")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 15  # Short-lived access token: 15 minutes
REFRESH_TOKEN_EXPIRE_DAYS = 7     # Long-lived refresh token: 7 days


def _utc_now() -> datetime:
    """Return naive UTC datetime compatible with PostgreSQL TIMESTAMP columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def validate_password_strength(password: str) -> bool:
    """Check if password meets complexity requirements: min 8 chars, 1 uppercase, 1 lowercase, 1 digit, 1 special."""
    if len(password) < 8:
        return False
    if not re.search(r"[A-Z]", password):
        return False
    if not re.search(r"[a-z]", password):
        return False
    if not re.search(r"\d", password):
        return False
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>]", password):
        return False
    return True


def sanitize_name(name: str) -> str:
    """Sanitize file or folder name to prevent path traversal and strip invalid characters."""
    if not name:
        return "unnamed"
    name = os.path.basename(name)
    name = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', name)
    name = re.sub(r'[<>:"/\\|?*]', '_', name)
    if len(name) > 255:
        name = name[:250] + "_trim"
    name = name.strip(' .')
    if not name:
        return "unnamed"
    return name


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Check if the provided plain text password matches the hashed password."""
    try:
        password_bytes = plain_password.encode('utf-8')[:72]
        hash_bytes = hashed_password.encode('utf-8')
        return bcrypt.checkpw(password_bytes, hash_bytes)
    except Exception as e:
        logger.error(f"Error verifying password: {e}")
        return False


def get_password_hash(password: str) -> str:
    """Hash a plain text password with salt."""
    password_bytes = password.encode('utf-8')[:72]
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password_bytes, salt)
    return hashed.decode('utf-8')


def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    """Create a short-lived JWT access token (15 mins default), linked to a session ID (sid)."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.update({"exp": expire, "type": "access"})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def decode_access_token(token: str) -> dict | None:
    """Decode a JWT and verify it is a valid access token."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("type") != "access":
            return None
        return payload
    except jwt.JWTError:
        return None


def hash_token(raw_token: str) -> str:
    """Generate SHA256 hash of a raw token for secure database storage."""
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def create_refresh_token(user_id: str) -> tuple[str, str]:
    """
    Generate an opaque, high-entropy refresh token and store its hash in the DB.
    Returns (raw_token, session_id) so the access token can bind to session_id.
    """
    raw_token = secrets.token_urlsafe(64)
    token_hash = hash_token(raw_token)
    token_id = str(uuid.uuid4())
    expires_at = _utc_now() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)

    with database.get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at)
            VALUES (%s, %s, %s, %s)
            """,
            (token_id, user_id, token_hash, expires_at)
        )
    return raw_token, token_id


def rotate_refresh_token(raw_token: str) -> dict | None:
    """
    Validates the refresh token, revokes it, and issues a new pair:
    (new_access_token bound to new session_id, new_refresh_token, user_dict).
    Implements Refresh Token Rotation with reuse/theft detection.
    """
    token_hash = hash_token(raw_token)
    now = _utc_now()

    with database.get_db_cursor(commit=True) as cur:
        # Find token
        cur.execute(
            """
            SELECT rt.id, rt.user_id, rt.expires_at, rt.revoked_at,
                   u.name, u.email, u.is_admin, u.total_storage_used, u.storage_quota_bytes
            FROM refresh_tokens rt
            JOIN users u ON u.id = rt.user_id
            WHERE rt.token_hash = %s
            """,
            (token_hash,)
        )
        record = cur.fetchone()

        if not record:
            return None

        # Check revocation / reuse attempt
        if record["revoked_at"] is not None:
            # Possible token theft! Revoke all refresh tokens for this user as a safeguard
            cur.execute("UPDATE refresh_tokens SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL", (now, record["user_id"]))
            logger.warning(f"Re-used revoked refresh token detected for user {record['user_id']}. Revoking all sessions!")
            return None

        # Check expiration
        if record["expires_at"] < now:
            return None

        # 1. Revoke the used refresh token
        cur.execute("UPDATE refresh_tokens SET revoked_at = %s WHERE id = %s", (now, record["id"]))

        # 2. Generate a new refresh token
        new_raw_refresh = secrets.token_urlsafe(64)
        new_hash = hash_token(new_raw_refresh)
        new_token_id = str(uuid.uuid4())
        new_expires_at = now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)

        cur.execute(
            """
            INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at)
            VALUES (%s, %s, %s, %s)
            """,
            (new_token_id, record["user_id"], new_hash, new_expires_at)
        )

        # 3. Create fresh access token bound to the new refresh session ID
        new_access_token = create_access_token({
            "sub": record["user_id"],
            "email": record["email"],
            "sid": new_token_id
        })

        return {
            "user": {
                "id": record["user_id"],
                "name": record["name"],
                "email": record["email"],
                "isAdmin": record["is_admin"],
                "storageQuota": record["storage_quota_bytes"]
            },
            "accessToken": new_access_token,
            "refreshToken": new_raw_refresh,
            "sessionId": new_token_id
        }


def revoke_refresh_token(raw_token: str):
    """Revoke a refresh token on logout."""
    if not raw_token:
        return
    token_hash = hash_token(raw_token)
    with database.get_db_cursor(commit=True) as cur:
        cur.execute(
            "UPDATE refresh_tokens SET revoked_at = %s WHERE token_hash = %s AND revoked_at IS NULL",
            (_utc_now(), token_hash)
        )


def revoke_all_user_tokens(user_id: str):
    """Revoke all active refresh tokens for a user (e.g., on password reset)."""
    with database.get_db_cursor(commit=True) as cur:
        cur.execute(
            "UPDATE refresh_tokens SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL",
            (_utc_now(), user_id)
        )


def create_reset_token(email: str) -> str:
    """Create a short-lived token specifically for password resetting."""
    expire = datetime.now(timezone.utc) + timedelta(minutes=15)
    to_encode = {"sub": email, "exp": expire, "purpose": "password_reset"}
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_reset_token(token: str) -> str | None:
    """Validate a reset token and return the internal email if valid."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("purpose") != "password_reset":
            return None
        return payload.get("sub")
    except jwt.JWTError:
        return None
