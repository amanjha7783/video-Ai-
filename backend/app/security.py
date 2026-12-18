import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database import get_db
from app.models import User

# Login accepts a JSON body. Swagger's OAuth password form cannot issue this token.
access_bearer = HTTPBearer(bearerFormat="JWT", scheme_name="VideoMindAccess")
BEARER = Depends(access_bearer)
DB_SESSION = Depends(get_db)
ALGORITHM = "HS256"
_PASSWORD_ITERATIONS = 600_000


def needs_rehash(password_hash: str) -> bool:
    """Only call after successful verification. Never downgrade stronger hashes."""
    return int(password_hash.split("$", 2)[1]) < _PASSWORD_ITERATIONS


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${_PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    try:
        algorithm, iterations_text, salt_hex, digest_hex = password_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        calculated = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations_text)
        )
        return hmac.compare_digest(calculated.hex(), digest_hex)
    except (ValueError, TypeError, OverflowError):
        return False


def create_access_token(user_id: str) -> str:
    expires = datetime.now(UTC) + timedelta(minutes=settings.access_token_expire_minutes)
    return jwt.encode({"sub": user_id, "exp": expires}, settings.secret_key, algorithm=ALGORITHM)


def access_subject(token: str) -> str:
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM], options={"require": ["sub", "exp"]})
        user_id = payload.get("sub")
        if not user_id:
            raise credentials_error
    except jwt.PyJWTError:
        raise credentials_error from None
    return user_id


def get_current_user(
    bearer: HTTPAuthorizationCredentials = BEARER, db: Session = DB_SESSION
) -> User:
    user_id = access_subject(bearer.credentials)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(401, "Invalid or expired authentication token", headers={"WWW-Authenticate": "Bearer"})
    return user
