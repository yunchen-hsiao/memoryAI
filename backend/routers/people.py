"""Split ambiguous titles such as 「教授」 into specific people."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app_core import get_current_user, raise_internal_error, supabase
from services import memory_index, title_cleanup
from services.background_jobs import JobConflict, JobStoreUnavailable, enqueue_background_job
from services.settings import role_titles

router = APIRouter(prefix="/api/people", tags=["people"])


class SuggestRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=20)


class Assignment(BaseModel):
    memory_id: str = Field(..., max_length=64)
    names: list[str] = Field(default_factory=list, max_length=5)
    suggested: list[str] = Field(default_factory=list, max_length=5)  # what the AI proposed


class AssignRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=20)
    assignments: list[Assignment] = Field(..., max_length=500)


def _check_title(title: str) -> str:
    if title not in role_titles():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="這不是可以整理的稱謂")
    return title


@router.get("/titles")
def list_titles(current_user=Depends(get_current_user)):
    try:
        index = memory_index.get_memory_index(supabase, str(current_user.id))
        people = title_cleanup.person_names(supabase, str(current_user.id))
        return {"success": True, "titles": title_cleanup.title_counts(index, people)}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法讀取稱謂統計", error)


@router.post("/suggest")
def suggest(request: SuggestRequest, current_user=Depends(get_current_user)):
    title = _check_title(request.title)
    try:
        return {"success": True, **title_cleanup.suggest(supabase, str(current_user.id), title)}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法產生人物建議", error)


@router.post("/assign")
def assign(request: AssignRequest, background_tasks: BackgroundTasks, current_user=Depends(get_current_user)):
    title = _check_title(request.title)
    user_id = str(current_user.id)
    try:
        result = title_cleanup.apply(
            supabase, user_id, title, [a.model_dump() for a in request.assignments], background_tasks)
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法套用人物分配", error)

    job_id = None
    if result["new_names"]:
        try:
            job_id = enqueue_background_job(
                supabase, user_id, "entity_profile", {"mentioned_names": result["new_names"]})
        except (JobConflict, JobStoreUnavailable):
            job_id = None
    return {"success": True, **result, "entity_profile_job_id": job_id}
