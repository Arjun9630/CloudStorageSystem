from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, Header, Form, BackgroundTasks, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from middleware import SecurityHeadersMiddleware, SuspiciousQueryMiddleware, IPBanMiddleware, get_client_ip
from logging_config import setup_logging, RequestTracingMiddleware
import malware_scanner
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from typing import List, Dict, Any, Optional
from pydantic import BaseModel
import aws
import auth
import database
import os
import time
import uuid
import mailer
import logging

setup_logging()
logger = logging.getLogger(__name__)

app = FastAPI(title="CloudStore API")

# Ensure database tables and indexes exist before taking requests
if database.DATABASE_URL:
    database.init_db()

# Strict CORS check: Enforce that the environment variable is set
allowed_origins_raw = os.getenv("CORS_ALLOWED_ORIGINS")
if not allowed_origins_raw:
    # In development, fall back to localhost if not set, but warn
    allowed_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
else:
    allowed_origins = [o.strip() for o in allowed_origins_raw.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
)

app.add_middleware(RequestTracingMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(SuspiciousQueryMiddleware)
app.add_middleware(IPBanMiddleware)

limiter = Limiter(key_func=get_client_ip)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Configurable Quotas: Defaults to 1GB per user (configurable via DEFAULT_STORAGE_QUOTA_BYTES)
DEFAULT_STORAGE_QUOTA_BYTES = int(os.getenv("DEFAULT_STORAGE_QUOTA_BYTES", str(1024 * 1024 * 1024)))

# Helper for httpOnly Cookie Management
def set_auth_cookies(response: Response, access_token: str, refresh_token: str):
    is_prod = os.getenv("ENVIRONMENT", "").lower() in ["production", "prod"]
    # 15-minute access token cookie
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=is_prod,
        samesite="lax",
        max_age=15 * 60,
        path="/"
    )
    # 7-day refresh token cookie (strictly scoped to /api/auth endpoints)
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=is_prod,
        samesite="lax",
        max_age=7 * 24 * 60 * 60,
        path="/api/auth"
    )

def clear_auth_cookies(response: Response):
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("refresh_token", path="/api/auth")
    response.delete_cookie("refresh_token", path="/")

# --- Models ---
class UserLogin(BaseModel):
    email: str
    password: str

class UserSignup(BaseModel):
    name: str
    email: str
    password: str

class ForgotPasswordRequest(BaseModel):
    email: str

class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

class RefreshTokenRequest(BaseModel):
    refreshToken: Optional[str] = None

# --- Dependencies ---
def get_current_user(request: Request, authorization: Optional[str] = Header(None)) -> dict:
    """
    Extracts and verifies JWT access token from httpOnly cookie OR Authorization header,
    AND validates that the linked refresh session (sid) is still active (not revoked/expired).
    """
    token = None
    if request.cookies.get("access_token"):
        token = request.cookies.get("access_token")
    elif authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ")[1]

    if not token:
        raise HTTPException(status_code=401, detail="Authentication credentials required")

    payload = auth.decode_access_token(token)
    if not payload or "sub" not in payload or "sid" not in payload:
        raise HTTPException(status_code=401, detail="Invalid or expired access token")

    with database.get_db_cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.name, u.email, u.total_storage_used, u.storage_quota_bytes, u.is_admin
            FROM users u
            JOIN refresh_tokens rt ON rt.user_id = u.id
            WHERE u.id = %s
              AND rt.id = %s
              AND rt.revoked_at IS NULL
              AND rt.expires_at > CURRENT_TIMESTAMP
            """,
            (payload["sub"], payload["sid"])
        )
        user = cur.fetchone()

    if not user:
        raise HTTPException(status_code=401, detail="Session expired or revoked")

    user_dict = dict(user)
    if not user_dict.get("storage_quota_bytes"):
        user_dict["storage_quota_bytes"] = DEFAULT_STORAGE_QUOTA_BYTES
    return user_dict

# --- Auth Routes ---
@app.get("/api/auth/me")
def get_me(current_user: dict = Depends(get_current_user)):
    """Returns the currently authenticated user profile from the active httpOnly session."""
    return {
        "user": {
            "id": current_user["id"],
            "name": current_user["name"],
            "email": current_user["email"],
            "isAdmin": current_user["is_admin"],
            "storageQuota": current_user["storage_quota_bytes"]
        }
    }

def _issue_session_cookies(request: Request, response: Response, user_id: str, email: str):
    """Revoke any existing refresh cookie on this browser before issuing a new session."""
    existing_refresh_token = request.cookies.get("refresh_token")
    if existing_refresh_token:
        auth.revoke_refresh_token(existing_refresh_token)

    refresh_token, session_id = auth.create_refresh_token(user_id)
    access_token = auth.create_access_token({"sub": user_id, "email": email, "sid": session_id})
    set_auth_cookies(response, access_token, refresh_token)


@app.post("/api/auth/signup")
@limiter.limit("10/minute")
def signup(request: Request, response: Response, data: UserSignup):
    if not auth.validate_password_strength(data.password):
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long and contain uppercase, lowercase, digit, and special character.")

    with database.get_db_cursor() as cur:
        cur.execute("SELECT id FROM users WHERE email = %s", (data.email,))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="Email already registered")

    user_id = str(uuid.uuid4())
    hashed_password = auth.get_password_hash(data.password)

    # Insert user
    with database.get_db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO users (id, name, email, password_hash, storage_quota_bytes) VALUES (%s, %s, %s, %s, %s)",
            (user_id, data.name, data.email, hashed_password, DEFAULT_STORAGE_QUOTA_BYTES)
        )

    _issue_session_cookies(request, response, user_id, data.email)

    return {
        "user": {
            "id": user_id,
            "name": data.name,
            "email": data.email,
            "isAdmin": False,
            "storageQuota": DEFAULT_STORAGE_QUOTA_BYTES
        }
    }

@app.post("/api/auth/login")
@limiter.limit("5/minute")
def login(request: Request, response: Response, data: UserLogin):
    with database.get_db_cursor() as cur:
        cur.execute(
            "SELECT id, name, email, password_hash, is_admin, storage_quota_bytes FROM users WHERE email = %s",
            (data.email,)
        )
        user = cur.fetchone()

    if not user or not auth.verify_password(data.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    user_id = user["id"]
    _issue_session_cookies(request, response, user_id, user["email"])

    user_quota = user["storage_quota_bytes"] or DEFAULT_STORAGE_QUOTA_BYTES
    return {
        "user": {
            "id": user_id,
            "name": user["name"],
            "email": user["email"],
            "isAdmin": user["is_admin"],
            "storageQuota": user_quota
        }
    }

@app.post("/api/auth/refresh")
def refresh_token_endpoint(request: Request, response: Response, data: Optional[RefreshTokenRequest] = None):
    """
    Refreshes access token and rotates the refresh token.
    Accepts token from httpOnly cookie or optional JSON payload.
    """
    raw_token = request.cookies.get("refresh_token")
    if not raw_token and data and data.refreshToken:
        raw_token = data.refreshToken

    if not raw_token:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token required")

    result = auth.rotate_refresh_token(raw_token)
    if not result:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Invalid, expired, or revoked refresh token")

    set_auth_cookies(response, result["accessToken"], result["refreshToken"])
    return {
        "user": result["user"]
    }

@app.post("/api/auth/logout")
def logout(request: Request, response: Response, data: Optional[RefreshTokenRequest] = None):
    """Revokes refresh token and clears auth cookies."""
    raw_token = request.cookies.get("refresh_token")
    if not raw_token and data and data.refreshToken:
        raw_token = data.refreshToken
    if raw_token:
        auth.revoke_refresh_token(raw_token)
    clear_auth_cookies(response)
    return {"status": "success", "message": "Successfully logged out"}

@app.post("/api/auth/forgot-password")
@limiter.limit("5/minute")
async def forgot_password(request: Request, data: ForgotPasswordRequest, background_tasks: BackgroundTasks):
    with database.get_db_cursor() as cur:
        cur.execute("SELECT email FROM users WHERE email = %s", (data.email,))
        user = cur.fetchone()

    # Always return 200 for security reasons (don't reveal if email exists)
    if not user:
        return {"status": "success", "message": "If this email is registered, a reset link has been sent."}

    token = auth.create_reset_token(data.email)
    background_tasks.add_task(mailer.send_reset_email, data.email, token)
    return {"status": "success", "message": "If this email is registered, a reset link has been sent."}

@app.post("/api/auth/reset-password")
@limiter.limit("5/minute")
async def reset_password(request: Request, data: ResetPasswordRequest):
    if not auth.validate_password_strength(data.new_password):
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long and contain uppercase, lowercase, digit, and special character.")

    email = auth.decode_reset_token(data.token)
    if not email:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    hashed_password = auth.get_password_hash(data.new_password)
    with database.get_db_cursor(commit=True) as cur:
        cur.execute("UPDATE users SET password_hash = %s WHERE email = %s RETURNING id", (hashed_password, email))
        updated = cur.fetchone()
        if updated:
            cur.execute(
                "UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE user_id = %s AND revoked_at IS NULL",
                (updated["id"],)
            )

    return {"status": "success", "message": "Password updated successfully"}

# --- File Routes ---
@app.get("/api/files")
async def list_files(prefix: str = "", skip: int = 0, limit: int = 200, current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor() as cur:
            cur.execute("""
                SELECT id, name, type, size, s3_key, is_starred, is_trashed, uploaded_at, folder_id 
                FROM files WHERE user_id = %s
                LIMIT %s OFFSET %s
            """, (current_user["id"], limit, skip))
            files_query = cur.fetchall()

        formatted_files = []
        for row in files_query:
            formatted_files.append({
                "id": row["id"],
                "name": row["name"],
                "type": row["type"],
                "size": row["size"],
                "uploadedAt": row["uploaded_at"].isoformat() if hasattr(row["uploaded_at"], "isoformat") else row["uploaded_at"],
                "url": aws.get_presigned_url(row["s3_key"], row["name"]),
                "folderId": row["folder_id"],
                "isStarred": bool(row["is_starred"]),
                "isTrashed": bool(row["is_trashed"])
            })
        return formatted_files
    except Exception as e:
        logger.error(f"Error listing files: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.post("/api/files/upload")
async def upload_file(
    file: UploadFile = File(...), 
    folder_id: Optional[str] = Form(None),
    current_user: dict = Depends(get_current_user)
):
    try:
        # 1. Block dangerous file extensions & MIME types
        banned_types = ["application/x-msdownload", "application/x-sh", "text/javascript", "application/x-bat", "application/x-executable"]
        banned_extensions = [".exe", ".bat", ".sh", ".cmd", ".ps1", ".msi", ".com", ".scr", ".vbs", ".js"]

        if file.content_type in banned_types or any(file.filename.lower().endswith(ext) for ext in banned_extensions):
            raise HTTPException(status_code=400, detail="File type not allowed for security reasons")

        safe_filename = auth.sanitize_name(file.filename)

        # 2. Deep Content & Malware Inspection Engine
        is_safe, threat_desc = malware_scanner.scan_file_content(file.file, safe_filename, file.content_type or "")
        if not is_safe:
            logger.warning(f"Malware blocked for user {current_user['id']}: {threat_desc} in file {safe_filename}")
            raise HTTPException(status_code=400, detail=f"File rejected by security scanner: {threat_desc}")

        file_size = file.size
        if file_size is None:
            raise HTTPException(status_code=400, detail="File size could not be determined")

        user_quota = current_user.get("storage_quota_bytes") or DEFAULT_STORAGE_QUOTA_BYTES

        with database.get_db_cursor() as cur:
            cur.execute("SELECT total_storage_used FROM users WHERE id = %s", (current_user["id"],))
            user_storage = cur.fetchone()

        if user_storage and user_storage["total_storage_used"] + file_size > user_quota:
            available_mb = (user_quota - user_storage["total_storage_used"]) / (1024 * 1024)
            requested_mb = file_size / (1024 * 1024)
            raise HTTPException(
                status_code=400,
                detail=f"Storage quota exceeded. Available: {available_mb:.2f}MB, Requested: {requested_mb:.2f}MB"
            )

        file_id = str(uuid.uuid4())
        s3_key_suffix = f"{int(time.time())}-{file_id[:8]}-{safe_filename}"

        # Stream file directly to S3
        s3_full_key = aws.upload_s3_file(current_user["id"], file.file, s3_key_suffix, file.content_type or "application/octet-stream")

        uploaded_time = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("""
                INSERT INTO files (id, user_id, name, type, size, s3_key, uploaded_at, folder_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (file_id, current_user["id"], safe_filename, file.content_type, file_size, s3_full_key, uploaded_time, folder_id))
            cur.execute("UPDATE users SET total_storage_used = total_storage_used + %s WHERE id = %s", (file_size, current_user["id"]))

        return {
            "id": file_id,
            "name": safe_filename,
            "type": file.content_type,
            "size": file_size,
            "uploadedAt": uploaded_time,
            "url": aws.get_presigned_url(s3_full_key, safe_filename),
            "folderId": folder_id,
            "isStarred": False,
            "isTrashed": False
        }
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Error uploading file: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.delete("/api/files/{file_id}")
async def delete_file(file_id: str, current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("SELECT id, s3_key, size FROM files WHERE id = %s AND user_id = %s", (file_id, current_user["id"]))
            file_row = cur.fetchone()

            if not file_row:
                raise HTTPException(status_code=404, detail="File not found")

            cur.execute("DELETE FROM files WHERE id = %s", (file_id,))
            cur.execute("UPDATE users SET total_storage_used = GREATEST(0, total_storage_used - %s) WHERE id = %s", (file_row["size"], current_user["id"]))

        try:
            aws.delete_s3_file(file_row["s3_key"])
        except Exception as e:
            logger.error(f"Warning: Failed to delete S3 file {file_row['s3_key']}: {e}")

        return {"status": "success"}
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Error deleting file: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.put("/api/files/{file_id}/star")
async def toggle_star(file_id: str, current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("SELECT is_starred FROM files WHERE id = %s AND user_id = %s", (file_id, current_user["id"]))
            file_row = cur.fetchone()
            if not file_row:
                raise HTTPException(status_code=404, detail="File not found")

            new_val = not file_row["is_starred"]
            cur.execute("UPDATE files SET is_starred = %s WHERE id = %s", (new_val, file_id))

        return {"status": "success", "isStarred": new_val}
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.put("/api/files/{file_id}/trash")
async def toggle_trash(file_id: str, current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("SELECT is_trashed FROM files WHERE id = %s AND user_id = %s", (file_id, current_user["id"]))
            file_row = cur.fetchone()
            if not file_row:
                raise HTTPException(status_code=404, detail="File not found")

            new_val = not file_row["is_trashed"]
            cur.execute("UPDATE files SET is_trashed = %s WHERE id = %s", (new_val, file_id))

        return {"status": "success", "isTrashed": new_val}
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

class FileMove(BaseModel):
    folder_id: Optional[str] = None

@app.put("/api/files/{file_id}/move")
async def move_file(file_id: str, data: FileMove, current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("SELECT id FROM files WHERE id = %s AND user_id = %s", (file_id, current_user["id"]))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="File not found")
            cur.execute("UPDATE files SET folder_id = %s WHERE id = %s", (data.folder_id, file_id))

        return {"status": "success"}
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

class RenameRequest(BaseModel):
    name: str

@app.put("/api/files/{file_id}/rename")
async def rename_file(file_id: str, data: RenameRequest, current_user: dict = Depends(get_current_user)):
    try:
        safe_name = auth.sanitize_name(data.name)
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE files SET name = %s WHERE id = %s AND user_id = %s", (safe_name, file_id, current_user["id"]))
        return {"status": "success"}
    except Exception as e:
        logger.error(f"Error renaming file: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

# --- Folder Routes ---
class FolderCreate(BaseModel):
    name: str
    parent_id: Optional[str] = None

@app.get("/api/folders")
async def list_folders(current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor() as cur:
            cur.execute("SELECT id, name, parent_id, is_pinned, created_at FROM folders WHERE user_id = %s", (current_user["id"],))
            rows = cur.fetchall()

        return [
            {
                "id": r["id"],
                "name": r["name"],
                "parentId": r["parent_id"],
                "isPinned": bool(r["is_pinned"]),
                "createdAt": r["created_at"].isoformat() if hasattr(r["created_at"], "isoformat") else r["created_at"]
            }
            for r in rows
        ]
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.post("/api/folders")
async def create_folder(data: FolderCreate, current_user: dict = Depends(get_current_user)):
    try:
        safe_name = auth.sanitize_name(data.name)
        folder_id = str(uuid.uuid4())
        created_time = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        with database.get_db_cursor(commit=True) as cur:
            cur.execute(
                "INSERT INTO folders (id, user_id, name, parent_id, created_at) VALUES (%s, %s, %s, %s, %s)",
                (folder_id, current_user["id"], safe_name, data.parent_id, created_time)
            )
        return {"id": folder_id, "name": safe_name, "parentId": data.parent_id, "createdAt": created_time}
    except Exception as e:
        logger.error(f"Error creating folder: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.put("/api/folders/{folder_id}/pin")
async def toggle_folder_pin(folder_id: str, current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("SELECT is_pinned FROM folders WHERE id = %s AND user_id = %s", (folder_id, current_user["id"]))
            folder = cur.fetchone()
            if not folder:
                raise HTTPException(status_code=404, detail="Folder not found")

            new_status = not bool(folder["is_pinned"])
            if new_status:
                cur.execute("SELECT COUNT(*) FROM folders WHERE user_id = %s AND is_pinned = TRUE", (current_user["id"],))
                pinned_count = cur.fetchone()[0]
                if pinned_count >= 6:
                    raise HTTPException(status_code=400, detail="Maximum 6 folders can be pinned")

            cur.execute("UPDATE folders SET is_pinned = %s WHERE id = %s", (new_status, folder_id))

        return {"status": "success", "isPinned": new_status}
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Error toggling folder pin: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.delete("/api/folders/{folder_id}")
async def delete_folder(folder_id: str, current_user: dict = Depends(get_current_user)):
    try:
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE files SET folder_id = NULL WHERE folder_id = %s AND user_id = %s", (folder_id, current_user["id"]))
            cur.execute("UPDATE folders SET parent_id = NULL WHERE parent_id = %s AND user_id = %s", (folder_id, current_user["id"]))
            cur.execute("DELETE FROM folders WHERE id = %s AND user_id = %s", (folder_id, current_user["id"]))
        return {"status": "success"}
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.put("/api/folders/{folder_id}/rename")
async def rename_folder(folder_id: str, data: RenameRequest, current_user: dict = Depends(get_current_user)):
    try:
        safe_name = auth.sanitize_name(data.name)
        with database.get_db_cursor(commit=True) as cur:
            cur.execute("UPDATE folders SET name = %s WHERE id = %s AND user_id = %s", (safe_name, folder_id, current_user["id"]))
        return {"status": "success"}
    except Exception as e:
        logger.error(f"Error renaming folder: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

# --- Admin Routes ---
@app.get("/api/admin/users")
async def admin_list_users(current_user: dict = Depends(get_current_user)):
    if not current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        with database.get_db_cursor() as cur:
            cur.execute("""
                SELECT u.id, u.name, u.email, u.total_storage_used, u.storage_quota_bytes, u.created_at, u.is_admin,
                (SELECT COUNT(*) FROM files f WHERE f.user_id = u.id) as file_count
                FROM users u
                ORDER BY u.created_at DESC
            """)
            users = cur.fetchall()

        return [
            {
                "id": u["id"],
                "name": u["name"],
                "email": u["email"],
                "totalStorageUsed": u["total_storage_used"],
                "storageQuota": u["storage_quota_bytes"] or DEFAULT_STORAGE_QUOTA_BYTES,
                "fileCount": u["file_count"],
                "isAdmin": u["is_admin"],
                "createdAt": u["created_at"].isoformat() if hasattr(u["created_at"], "isoformat") else u["created_at"]
            }
            for u in users
        ]
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.delete("/api/admin/users/{user_id}")
async def admin_delete_user(user_id: str, current_user: dict = Depends(get_current_user)):
    if not current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    if user_id == current_user["id"]:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")

    try:
        with database.get_db_cursor() as cur:
            cur.execute("SELECT s3_key FROM files WHERE user_id = %s", (user_id,))
            files = cur.fetchall()

        for f in files:
            try:
                aws.delete_s3_file(f["s3_key"])
            except Exception:
                pass

        with database.get_db_cursor(commit=True) as cur:
            cur.execute("DELETE FROM files WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM folders WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM users WHERE id = %s", (user_id,))

        return {"status": "success", "message": "User and all associated data deleted"}
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.post("/api/admin/sync")
async def admin_global_sync(current_user: dict = Depends(get_current_user)):
    if not current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        with database.get_db_cursor() as cur:
            cur.execute("SELECT id, email FROM users")
            users = cur.fetchall()

        summary = {
            "total_users_processed": len(users),
            "total_files_removed": 0,
            "users_synced": []
        }

        for user in users:
            user_id = user["id"]
            s3_objects = aws.list_s3_files(user_id)
            s3_keys = {obj["Key"] for obj in s3_objects}

            with database.get_db_cursor(commit=True) as cur:
                cur.execute("SELECT id, s3_key, size FROM files WHERE user_id = %s", (user_id,))
                db_files = cur.fetchall()

                removed_count = 0
                remaining_size = 0

                for db_f in db_files:
                    if db_f["s3_key"] not in s3_keys:
                        cur.execute("DELETE FROM files WHERE id = %s", (db_f["id"],))
                        removed_count += 1
                    else:
                        remaining_size += db_f["size"]

                cur.execute("UPDATE users SET total_storage_used = %s WHERE id = %s", (remaining_size, user_id))

            if removed_count > 0:
                summary["total_files_removed"] += removed_count
                summary["users_synced"].append({
                    "email": user["email"],
                    "files_removed": removed_count
                })

        return {"status": "success", "summary": summary}
    except Exception as e:
        logger.error(f"Internal Server Error: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

# --- Static File Serving (Production) ---
dist_path = os.path.join(os.path.dirname(__file__), "../dist")
if os.path.exists(dist_path):
    app.mount("/assets", StaticFiles(directory=os.path.join(dist_path, "assets")), name="assets")

    @app.get("/{full_path:path}")
    async def serve_react_app(full_path: str):
        if full_path.startswith("api"):
            raise HTTPException(status_code=404)

        file_path = os.path.join(dist_path, full_path)
        if os.path.isfile(file_path):
            return FileResponse(file_path)

        index_file = os.path.join(dist_path, "index.html")
        return FileResponse(index_file)
