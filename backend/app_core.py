"""Process-wide setup shared by every router: env validation, logging, Supabase, auth."""

from __future__ import annotations

import logging
import os

from dotenv import load_dotenv
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

# .env must be loaded before any client is created.
load_dotenv()

from observability import configure_logging  # noqa: E402

configure_logging()
logger = logging.getLogger("memoryai")

APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
_REQUIRED_ENV_VARS = ("GEMINI_API_KEY", "COHERE_API_KEY", "SUPABASE_URL", "ENCRYPTION_KEY")
_missing = [name for name in _REQUIRED_ENV_VARS if not os.environ.get(name)]
if _missing:
    raise RuntimeError("Missing required environment variables: " + ", ".join(_missing))

# The backend needs the service-role key. SUPABASE_KEY is accepted only for old local setups.
_service_role_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
_legacy_key = os.environ.get("SUPABASE_KEY")
if not _service_role_key and APP_ENV in {"staging", "production"}:
    raise RuntimeError("SUPABASE_SERVICE_ROLE_KEY is required when APP_ENV is staging or production")
if not _service_role_key and not _legacy_key:
    raise RuntimeError("Missing SUPABASE_SERVICE_ROLE_KEY (or legacy SUPABASE_KEY for local development)")

import security  # noqa: E402,F401 - validates ENCRYPTION_KEY at startup
from supabase import Client, create_client  # noqa: E402

supabase: Client = create_client(os.environ["SUPABASE_URL"], _service_role_key or _legacy_key)

_bearer = HTTPBearer()


def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(_bearer)):
    try:
        user_res = supabase.auth.get_user(credentials.credentials)
    except Exception as error:  # noqa: BLE001
        logger.warning("authentication_validation_failed", extra={"error_type": type(error).__name__})
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token") from error
    if not user_res or not user_res.user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    return user_res.user


def raise_internal_error(message: str, error: Exception):
    """Log details server-side and return a safe public error."""
    if isinstance(error, HTTPException):
        raise error
    logger.exception("internal_api_error", extra={"error_type": type(error).__name__})
    raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=message) from error
