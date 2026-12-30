"""
Монитор личных сообщений и уведомлений на FL.ru.
Использует официальные JSON-эндпоинты FL.ru:
- https://www.fl.ru/user/cnt-new/chat/
- https://www.fl.ru/projects/offers/?limit=20&dialogues=1&deleted=1&sort=lastMessage&offset=0
- https://www.fl.ru/notifications/count_unread/
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

import requests

from config import USER_AGENT

logger = logging.getLogger(__name__)

CHAT_COUNT_URL = "https://www.fl.ru/user/cnt-new/chat/"
DIALOGUES_URL = "https://www.fl.ru/projects/offers/?limit=20&dialogues=1&deleted=1&sort=lastMessage&offset=0"
NOTIF_COUNT_URL = "https://www.fl.ru/notifications/count_unread/"
FL_MESSAGES_URL = "https://www.fl.ru/messages/"


@dataclass
class FlInboxMessage:
    key: str
    sender: str
    project_title: str
    text: str
    url: str


@dataclass
class FlInboxStatus:
    chat_unread_total: int = 0
    chat_breakdown: dict[str, int] = field(default_factory=dict)
    notif_unread: int = 0
    messages: list[FlInboxMessage] = field(default_factory=list)


def _headers() -> dict[str, str]:
    fl_cookie = os.environ.get("FL_COOKIE", "").strip()
    return {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ru-RU,ru;q=0.9",
        "Referer": FL_MESSAGES_URL,
        "X-Requested-With": "XMLHttpRequest",
        "Cookie": fl_cookie,
    }


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def fetch_fl_inbox_status() -> FlInboxStatus | None:
    fl_cookie = os.environ.get("FL_COOKIE", "").strip()
    if not fl_cookie:
        return None

    headers = _headers()
    status = FlInboxStatus()

    try:
        r_cnt = requests.get(CHAT_COUNT_URL, headers=headers, timeout=20)
        if r_cnt.ok:
            data = r_cnt.json()
            status.chat_unread_total = _safe_int(data.get("total"))
            status.chat_breakdown = {
                "offers": _safe_int(data.get("offers")),
                "orders": _safe_int(data.get("orders")),
                "tservices": _safe_int(data.get("tservices")),
                "fl_team": _safe_int(data.get("fl_team")),
            }
    except Exception as exc:
        logger.warning("Ошибка FL.ru %s: %s", CHAT_COUNT_URL, exc)
        return None

    try:
        r_notif = requests.get(NOTIF_COUNT_URL, headers=headers, timeout=15)
        if r_notif.ok:
            status.notif_unread = _safe_int(r_notif.json().get("count_unread"))
    except Exception as exc:
        logger.debug("Ошибка FL.ru %s: %s", NOTIF_COUNT_URL, exc)

    # Забираем подробности диалогов, если есть чаты по откликам
    try:
        r_dlg = requests.get(DIALOGUES_URL, headers=headers, timeout=20)
        if r_dlg.ok:
            payload = r_dlg.json()
            projects_map: dict[str, str] = {}
            for proj in payload.get("projects") or []:
                if isinstance(proj, dict) and proj.get("id"):
                    projects_map[str(proj["id"])] = str(proj.get("name") or proj.get("title") or "")

            for msg in payload.get("messages") or []:
                if not isinstance(msg, dict):
                    continue
                is_unread = bool(msg.get("is_unread") or msg.get("unread") or _safe_int(msg.get("unread_count")) > 0)
                if not is_unread:
                    continue
                mid = str(msg.get("id") or msg.get("message_id") or "")
                pid = str(msg.get("project_id") or "")
                text = str(msg.get("message") or msg.get("text") or msg.get("msg_text") or "").strip()
                sender = str(
                    msg.get("user_login")
                    or msg.get("sender_name")
                    or msg.get("from_login")
                    or (msg.get("user") or {}).get("login")
                    or "Заказчик FL.ru"
                )
                key = f"msg:{mid or pid}:{hash(text) & 0xFFFFFFFF}"
                status.messages.append(
                    FlInboxMessage(
                        key=key,
                        sender=sender,
                        project_title=projects_map.get(pid, ""),
                        text=text,
                        url=FL_MESSAGES_URL,
                    )
                )
    except Exception as exc:
        logger.debug("Ошибка FL.ru %s: %s", DIALOGUES_URL, exc)

    return status
