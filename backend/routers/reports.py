"""One-click reports with citations."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from app_core import get_current_user, raise_internal_error, supabase
from schemas import normalize_date_value
from services import reports as report_service
from services.life_context import get_life_context

router = APIRouter(prefix="/api/reports", tags=["reports"])


class ReportCreate(BaseModel):
    kind: str = Field(..., pattern="^(person|period)$")
    person: str | None = Field(default=None, max_length=30)
    date_from: str | None = None
    date_to: str | None = None

    @field_validator("date_from", "date_to")
    @classmethod
    def validate_dates(cls, value: str | None) -> str | None:
        return normalize_date_value(value, "date") if value else None


def _require_uuid(report_id: str) -> str:
    try:
        return str(uuid.UUID(report_id))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到這份報告") from error


@router.post("")
def create_report(request: ReportCreate, current_user=Depends(get_current_user)):
    user_id = str(current_user.id)
    params = report_service.ReportRequest(
        kind=request.kind, person=(request.person or "").strip() or None,
        date_from=request.date_from, date_to=request.date_to)
    if params.date_from and params.date_to and params.date_from > params.date_to:
        params.date_from, params.date_to = params.date_to, params.date_from
    try:
        report = report_service.generate_report(supabase, user_id, params, get_life_context(supabase, user_id))
    except report_service.ReportError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    except Exception as error:  # noqa: BLE001
        raise_internal_error("報告產生失敗，請稍後再試", error)
    report_id = report_service.save_report(supabase, user_id, report)
    return {"success": True, "id": report_id, "saved": report_id is not None, **report}


@router.get("")
def list_reports(current_user=Depends(get_current_user)):
    try:
        return {"success": True, "reports": report_service.list_reports(supabase, str(current_user.id))}
    except Exception as error:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="請先在 Supabase 執行 migration 20261212_people_and_reports.sql") from error


@router.get("/{report_id}")
def get_report(report_id: str, current_user=Depends(get_current_user)):
    report = report_service.get_report(supabase, str(current_user.id), _require_uuid(report_id))
    if not report:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到這份報告")
    return {"success": True, **report}


@router.delete("/{report_id}")
def delete_report(report_id: str, current_user=Depends(get_current_user)):
    rows = supabase.table("memory_reports").delete().eq("user_id", str(current_user.id)) \
        .eq("id", _require_uuid(report_id)).execute().data
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到這份報告")
    return {"success": True}
