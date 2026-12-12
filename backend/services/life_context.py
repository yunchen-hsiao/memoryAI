"""The rolling "前情提要" (life context): always encrypted at rest, with history."""

from __future__ import annotations

import logging

from security import decrypt_text, encrypt_text
from services.settings import utc_now_iso

logger = logging.getLogger(__name__)

DEFAULT_CONTEXT = "這是一段全新的人生故事紀錄，目前還沒有任何前情提要。"
MAX_CONTEXT_CHARS = 2000


def get_life_context(supabase, user_id: str) -> str:
    try:
        res = supabase.table("user_contexts").select("life_context") \
            .eq("user_id", str(user_id)).limit(1).execute()
    except Exception:  # noqa: BLE001
        logger.warning("life_context_read_failed")
        return DEFAULT_CONTEXT
    if not res.data:
        return DEFAULT_CONTEXT
    # Older rows were stored as plaintext; decrypt_text returns those unchanged.
    return decrypt_text(res.data[0].get("life_context") or "") or DEFAULT_CONTEXT


def set_life_context(supabase, user_id: str, new_context: str, source: str) -> bool:
    """Encrypt and save; keep the previous value in user_context_history when available."""
    new_context = (new_context or "").strip()[:MAX_CONTEXT_CHARS]
    if not new_context:
        return False
    user_id = str(user_id)

    try:
        previous = supabase.table("user_contexts").select("life_context") \
            .eq("user_id", user_id).limit(1).execute().data or []
        if previous and previous[0].get("life_context"):
            old_plain = decrypt_text(previous[0]["life_context"])
            supabase.table("user_context_history").insert({
                "user_id": user_id,
                "life_context": encrypt_text(old_plain),
                "source": source[:40],
            }).execute()
    except Exception:  # noqa: BLE001 - history table is optional (migration 20261212)
        logger.info("life_context_history_unavailable")

    try:
        supabase.table("user_contexts").upsert({
            "user_id": user_id,
            "life_context": encrypt_text(new_context),
            "updated_at": utc_now_iso(),
        }).execute()
        return True
    except Exception:  # noqa: BLE001
        logger.exception("life_context_write_failed")
        return False


def list_history(supabase, user_id: str, limit: int = 10) -> list[dict]:
    rows = supabase.table("user_context_history").select("id, life_context, source, created_at") \
        .eq("user_id", str(user_id)).order("created_at", desc=True).limit(limit).execute().data or []
    return [
        {**row, "life_context": decrypt_text(row.get("life_context") or "")}
        for row in rows
    ]
