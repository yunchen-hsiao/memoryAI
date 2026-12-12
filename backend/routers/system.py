"""Health probes and background job status."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from app_core import get_current_user, raise_internal_error, supabase
from services import graph_service

logger = logging.getLogger("memoryai")
router = APIRouter(tags=["system"])


@router.get("/health/live")
def liveness_check():
    return {"status": "ok", "service": "memoryai-backend"}


@router.get("/api/health")
def health_check():
    # Backward-compatible alias used by the frontend status line.
    return {"status": "ok", "service": "memoryai-backend", "message": "Backend is running"}


@router.get("/health/ready")
def readiness_check():
    """Dependency check for traffic readiness; never calls AI providers."""
    checks = {"supabase": "ok", "graph_outbox": "ok", "background_jobs": "ok"}
    try:
        supabase.table("profiles").select("id").limit(1).execute()
        supabase.table("graph_sync_outbox").select("id").limit(1).execute()
        supabase.table("background_jobs").select("id").limit(1).execute()
    except Exception as error:  # noqa: BLE001
        logger.warning("readiness_check_failed")
        checks["supabase"] = "unavailable"
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"status": "not_ready", "checks": checks}) from error
    checks["graph"] = graph_service.status()["neo4j"]
    return {"status": "ready", "checks": checks}


@router.get("/api/jobs/{job_id}")
def get_background_job(job_id: str, current_user=Depends(get_current_user)):
    try:
        uuid.UUID(job_id)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="job_id 格式無效") from error
    try:
        rows = supabase.table("background_jobs").select(
            "id, job_type, status, progress, progress_message, attempts, "
            "last_error, created_at, updated_at, completed_at"
        ).eq("id", job_id).eq("user_id", str(current_user.id)).limit(1).execute().data
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法讀取背景任務狀態", error)
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return {"success": True, "job": rows[0]}
