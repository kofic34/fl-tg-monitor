"""
Отправка уведомлений FL.ru в Telegram + обработка команд (/start, /stop, /status, /ban_*).
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import time

import requests

from fl_inbox import FlInboxMessage
from fl_parser import FlProject

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org/bot{token}/{method}"
MAX_CAPTION_LEN = 1024
MAX_TEXT_LEN = 4000


def build_caption(project: FlProject, parts_count: int) -> str:
    title = html_lib.escape(project.title)
    category = html_lib.escape(project.category_name)
    price = html_lib.escape(project.price_text)
    ptype = html_lib.escape(project.project_type)

    meta_parts = []
    if project.published_text:
        meta_parts.append(f"🕒 {html_lib.escape(project.published_text)}")
    if project.responses_text:
        meta_parts.append(f"📩 {html_lib.escape(project.responses_text)}")

    lines = [
        f"🟢 <b>{title}</b>",
        "",
        f"💰 <b>Бюджет:</b> <b>{price}</b>",
        f"🆓 <b>Отклик:</b> Для всех (бесплатно) · <b>{ptype}</b>",
        f"📂 <b>Категория:</b> {category}",
    ]
    if meta_parts:
        lines.append(" · ".join(meta_parts))
    if parts_count > 1:
        lines.append(f"🖼 Скриншотов: {parts_count} шт.")
    lines.append("")
    lines.append(f'🔗 <a href="{project.url}">Открыть заказ на FL.ru</a>\n{project.url}')

    caption = "\n".join(lines)
    if len(caption) > MAX_CAPTION_LEN:
        caption = caption[: MAX_CAPTION_LEN - 3] + "..."
    return caption


def _post_with_retry(url: str, data: dict, files: dict | None = None, retries: int = 3) -> dict:
    last_error = ""
    for attempt in range(1, retries + 1):
        resp = requests.post(url, data=data, files=files, timeout=40)
        if resp.status_code == 429:
            retry_after = 5
            try:
                retry_after = int(resp.json().get("parameters", {}).get("retry_after", 5))
            except Exception:
                pass
            time.sleep(retry_after + 1)
            continue

        if resp.ok:
            payload = resp.json()
            if payload.get("ok"):
                return payload
            last_error = str(payload)
        else:
            last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if resp.status_code in (400, 401, 403):
                break

        if attempt < retries:
            time.sleep(2 * attempt)

    raise RuntimeError(f"Ошибка Telegram API: {last_error}")


def send_text_message(
    bot_token: str,
    chat_id: str,
    text: str,
    disable_web_page_preview: bool = True,
) -> None:
    url = TELEGRAM_API_BASE.format(token=bot_token, method="sendMessage")
    if len(text) > MAX_TEXT_LEN:
        text = text[: MAX_TEXT_LEN - 3] + "..."
    data = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true" if disable_web_page_preview else "false",
    }
    _post_with_retry(url, data=data)


def send_project_to_telegram(
    bot_token: str,
    chat_id: str,
    project: FlProject,
    screenshots: list[bytes],
) -> None:
    if not screenshots:
        raise ValueError("Список скриншотов пуст")

    images = screenshots[:10]
    caption = build_caption(project, len(images))

    if len(images) == 1:
        url = TELEGRAM_API_BASE.format(token=bot_token, method="sendPhoto")
        data = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}
        files = {"photo": (f"fl_{project.id}.png", images[0], "image/png")}
        _post_with_retry(url, data=data, files=files)
        return

    url = TELEGRAM_API_BASE.format(token=bot_token, method="sendMediaGroup")
    media = []
    files = {}
    for idx, img_bytes in enumerate(images, start=1):
        attach_key = f"photo_{idx}"
        item: dict[str, str] = {"type": "photo", "media": f"attach://{attach_key}"}
        if idx == 1:
            item["caption"] = caption
            item["parse_mode"] = "HTML"
        media.append(item)
        files[attach_key] = (f"fl_{project.id}_part{idx}.png", img_bytes, "image/png")

    data = {"chat_id": chat_id, "media": json.dumps(media, ensure_ascii=False)}
    _post_with_retry(url, data=data, files=files)


def send_fl_inbox_message(
    bot_token: str,
    chat_id: str,
    msg: FlInboxMessage,
) -> None:
    lines = [
        "💬 <b>Новое личное сообщение на FL.ru!</b>",
        "",
        f"👤 <b>От:</b> {html_lib.escape(msg.sender)}",
    ]
    if msg.project_title:
        lines.append(f"📌 <b>По заказу:</b> {html_lib.escape(msg.project_title)}")
    if msg.text:
        preview = msg.text if len(msg.text) <= 2500 else msg.text[:2497] + "..."
        lines.append("")
        lines.append(f"📝 {html_lib.escape(preview)}")
    lines.append("")
    lines.append(f'🔗 <a href="{msg.url}">Открыть чаты на FL.ru</a>\n{msg.url}')
    send_text_message(bot_token, chat_id, "\n".join(lines), disable_web_page_preview=True)


def register_bot_commands(bot_token: str) -> None:
    url = TELEGRAM_API_BASE.format(token=bot_token, method="setMyCommands")
    commands = [
        {"command": "start", "description": "Включить заказы FL.ru и прислать 5 последних"},
        {"command": "stop", "description": "Приостановить рассылку заказов (чаты остаются)"},
        {"command": "status", "description": "Показать статус FL.ru-бота"},
        {"command": "ban_word", "description": "Добавить стоп-слово (напр. /ban_word битрикс)"},
        {"command": "unban_word", "description": "Убрать стоп-слово из ЧС"},
        {"command": "banlist", "description": "Показать чёрный список слов"},
    ]
    try:
        requests.post(url, data={"commands": json.dumps(commands, ensure_ascii=False)}, timeout=15)
    except requests.RequestException:
        pass


def fetch_tg_commands(
    bot_token: str,
    allowed_chat_id: str,
    last_update_id: int,
) -> tuple[list[tuple[str, str]], int]:
    url = TELEGRAM_API_BASE.format(token=bot_token, method="getUpdates")
    params: dict[str, str | int] = {"timeout": 0, "limit": 50}
    if last_update_id > 0:
        params["offset"] = last_update_id + 1

    try:
        resp = requests.get(url, params=params, timeout=15)
        if not resp.ok:
            return [], last_update_id
        payload = resp.json()
        if not payload.get("ok"):
            return [], last_update_id
    except requests.RequestException:
        return [], last_update_id

    commands: list[tuple[str, str]] = []
    new_last = last_update_id

    for upd in payload.get("result") or []:
        uid = int(upd.get("update_id") or 0)
        if uid > new_last:
            new_last = uid

        msg = upd.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id") or "")
        if chat_id != str(allowed_chat_id):
            continue

        raw_text = str(msg.get("text") or "").strip()
        if not raw_text:
            continue

        parts = raw_text.split(maxsplit=1)
        token = parts[0].lower().split("@")[0]
        arg = parts[1].strip() if len(parts) > 1 else ""

        if token in ("/start", "старт", "start"):
            commands.append(("start", arg))
        elif token in ("/stop", "стоп", "stop"):
            commands.append(("stop", arg))
        elif token in ("/status", "статус", "status"):
            commands.append(("status", arg))
        elif token in ("/ban_word", "/banword"):
            commands.append(("ban_word", arg))
        elif token in ("/unban_word", "/unbanword"):
            commands.append(("unban_word", arg))
        elif token in ("/banlist", "/bans", "чс"):
            commands.append(("banlist", arg))

    return commands, new_last
