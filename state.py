"""
Хранилище состояния FL.ru-монитора (data/seen_ids.json).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from config import MAX_SEEN_IDS, STATE_FILE


@dataclass
class BotState:
    seen_ids: list[int] = field(default_factory=list)
    seen_msg_keys: list[str] = field(default_factory=list)
    last_chat_unread_total: int = 0
    last_notif_unread: int = 0
    inbox_initialized: bool = False
    banned_words: list[str] = field(default_factory=list)
    banned_users: list[str] = field(default_factory=list)
    paused: bool = False
    last_update_id: int = 0
    is_first_run: bool = False


def _dedupe_int_tail(ids: list[int], limit: int) -> list[int]:
    deduped: list[int] = []
    seen: set[int] = set()
    for x in ids:
        xi = int(x)
        if xi not in seen:
            seen.add(xi)
            deduped.append(xi)
    return deduped[-limit:]


def _dedupe_strings(items: list[str], limit: int = 2000, strip_at: bool = False, lower: bool = True) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for raw in items:
        clean = str(raw).strip()
        if lower:
            clean = clean.lower()
        if strip_at:
            clean = clean.lstrip("@")
        if clean and clean not in seen:
            seen.add(clean)
            deduped.append(clean)
    return deduped[-limit:]


def load_state(path: str = STATE_FILE) -> BotState:
    file_path = Path(path)
    if not file_path.exists():
        return BotState(is_first_run=True)

    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
        seen_ids = [int(x) for x in data.get("seen_ids", [])]
        seen_msgs = _dedupe_strings(data.get("seen_msg_keys", []), limit=MAX_SEEN_IDS, lower=False)
        banned_words = _dedupe_strings(data.get("banned_words", []), limit=500)
        banned_users = _dedupe_strings(data.get("banned_users", []), limit=500, strip_at=True)
        return BotState(
            seen_ids=seen_ids,
            seen_msg_keys=seen_msgs,
            last_chat_unread_total=int(data.get("last_chat_unread_total", 0)),
            last_notif_unread=int(data.get("last_notif_unread", 0)),
            inbox_initialized=bool(data.get("inbox_initialized", False)),
            banned_words=banned_words,
            banned_users=banned_users,
            paused=bool(data.get("paused", False)),
            last_update_id=int(data.get("last_update_id", 0)),
            is_first_run=len(seen_ids) == 0,
        )
    except (json.JSONDecodeError, ValueError, TypeError):
        return BotState(is_first_run=True)


def save_state(state: BotState, path: str = STATE_FILE) -> None:
    payload = {
        "seen_ids": _dedupe_int_tail(state.seen_ids, MAX_SEEN_IDS),
        "seen_msg_keys": _dedupe_strings(state.seen_msg_keys, limit=MAX_SEEN_IDS, lower=False),
        "last_chat_unread_total": state.last_chat_unread_total,
        "last_notif_unread": state.last_notif_unread,
        "inbox_initialized": state.inbox_initialized,
        "banned_words": _dedupe_strings(state.banned_words, limit=500),
        "banned_users": _dedupe_strings(state.banned_users, limit=500, strip_at=True),
        "paused": state.paused,
        "last_update_id": state.last_update_id,
    }
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def merge_states(remote: BotState, local: BotState) -> BotState:
    local_newer = local.last_update_id >= remote.last_update_id
    return BotState(
        seen_ids=_dedupe_int_tail(remote.seen_ids + local.seen_ids, MAX_SEEN_IDS),
        seen_msg_keys=_dedupe_strings(remote.seen_msg_keys + local.seen_msg_keys, limit=MAX_SEEN_IDS, lower=False),
        last_chat_unread_total=local.last_chat_unread_total,
        last_notif_unread=local.last_notif_unread,
        inbox_initialized=remote.inbox_initialized or local.inbox_initialized,
        banned_words=_dedupe_strings(local.banned_words if local_newer else remote.banned_words, limit=500),
        banned_users=_dedupe_strings(local.banned_users if local_newer else remote.banned_users, limit=500, strip_at=True),
        paused=local.paused if local_newer else remote.paused,
        last_update_id=max(remote.last_update_id, local.last_update_id),
        is_first_run=False,
    )
