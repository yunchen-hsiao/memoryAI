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


# ── People management ────────────────────────────────────────────────────────

from services import people_admin  # noqa: E402
from services.people_admin import PeopleError  # noqa: E402


class NameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=30)


class MergeRequest(BaseModel):
    source: str = Field(..., min_length=1, max_length=30)
    target: str = Field(..., min_length=1, max_length=30)


class AliasRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=30)
    aliases: list[str] = Field(default_factory=list, max_length=20)


class ProfileRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=30)
    relationship: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=3000)
    locked: bool | None = None


def _queue_profiles(user_id: str, names: list[str]) -> str | None:
    try:
        return enqueue_background_job(supabase, user_id, "entity_profile", {"mentioned_names": names})
    except (JobConflict, JobStoreUnavailable):
        return None


def _people_call(action):
    try:
        return action()
    except PeopleError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    except HTTPException:
        raise
    except Exception as error:  # noqa: BLE001
        raise_internal_error("人物資料更新失敗", error)


@router.get("")
def list_people(current_user=Depends(get_current_user)):
    user_id = str(current_user.id)

    def run():
        index = memory_index.get_memory_index(supabase, user_id)
        overview = people_admin.people_overview(
            index, people_admin.load_entities(supabase, user_id), people_admin.load_exclusions(supabase, user_id))
        return {"success": True, **overview}
    return _people_call(run)


@router.post("")
def add_person(request: NameRequest, current_user=Depends(get_current_user)):
    user_id = str(current_user.id)

    def run():
        people_admin.add_person(supabase, user_id, request.name)
        return {"success": True, "job_id": _queue_profiles(user_id, [request.name.strip()])}
    return _people_call(run)


@router.post("/merge")
def merge_people(request: MergeRequest, background_tasks: BackgroundTasks, current_user=Depends(get_current_user)):
    """Rename (target is new) or merge (target already exists) two names."""
    user_id = str(current_user.id)

    def run():
        result = people_admin.merge_people(supabase, user_id, request.source, request.target, background_tasks)
        return {"success": True, **result, "job_id": _queue_profiles(user_id, [request.target.strip()])}
    return _people_call(run)


@router.post("/exclude")
def exclude(request: NameRequest, current_user=Depends(get_current_user)):
    """Mark a keyword as not a person (place, project, …)."""
    _people_call(lambda: people_admin.mark_not_person(supabase, str(current_user.id), request.name))
    return {"success": True}


@router.post("/include")
def include(request: NameRequest, current_user=Depends(get_current_user)):
    _people_call(lambda: people_admin.unexclude(supabase, str(current_user.id), request.name))
    return {"success": True}


@router.put("/aliases")
def set_aliases(request: AliasRequest, current_user=Depends(get_current_user)):
    return _people_call(lambda: {"success": True, "aliases": people_admin.set_aliases(
        supabase, str(current_user.id), request.name, request.aliases)})


@router.put("/profile")
def update_profile(request: ProfileRequest, current_user=Depends(get_current_user)):
    _people_call(lambda: people_admin.update_profile(
        supabase, str(current_user.id), request.name, request.relationship, request.description, request.locked))
    return {"success": True}


@router.post("/rebuild-profile")
def rebuild_profile(request: NameRequest, current_user=Depends(get_current_user)):
    job_id = _queue_profiles(str(current_user.id), [request.name.strip()])
    if not job_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="已有人物編譯任務在執行，請稍後再試")
    return {"success": True, "job_id": job_id}
