"""
Точка входа для монитора FL.ru -> Telegram:
1. Бесплатные заказы с меткой «Для всех» в IT/программировании (скрин + ссылка, раздельно).
2. Личные сообщения и уведомления на FL.ru (/messages/) — проверка каждую минуту (даже при /stop).
3. Команды управления прямо в Telegram: /start, /stop, /status, /ban_word, /unban_word, /banlist.
"""

from __future__ import annotations

import argparse
import html as html_lib
import logging
import os
import sys
import time
from pathlib import Path

from config import (
    INBOX_CHECK_INTERVAL_SECONDS,
    INITIAL_SEND_LIMIT,
    MAX_SEND_PER_RUN,
    START_SEND_LIMIT,
    TG_POLL_INTERVAL_SECONDS,
)
from fl_inbox import FL_MESSAGES_URL, fetch_fl_inbox_status
from fl_parser import FlProject, fetch_matching_projects
from screenshotter import FlScreenshotter, save_debug_slices
from state import BotState, load_state, save_state
from telegram_sender import (
    build_caption,
    fetch_tg_commands,
    register_bot_commands,
    send_fl_inbox_message,
    send_project_to_telegram,
    send_text_message,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("fl_monitor")


def _parse_word_arg(raw: str) -> list[str]:
    items: list[str] = []
    for chunk in raw.split(","):
        phrase = chunk.strip().lower()
        if phrase and phrase not in items:
            items.append(phrase)
    return items


def _is_banned(project: FlProject, state: BotState) -> bool:
    if not state.banned_words:
        return False
    haystack = f"{project.title}\n{project.description}".lower()
    return any(w in haystack for w in state.banned_words if w)


def _send_projects_batch(
    bot_token: str,
    chat_id: str,
    projects_to_send: list[FlProject],
    state: BotState,
) -> int:
    if not projects_to_send:
        return 0

    ordered = list(reversed(projects_to_send))
    sent_count = 0
    with FlScreenshotter() as shotter:
        for idx, project in enumerate(ordered):
            try:
                logger.info("Снимаю скриншот FL.ru #%d: %s", project.id, project.title)
                slices = shotter.capture_project(project)
                logger.info("Отправляю FL.ru #%d в Telegram (%d скрин.)", project.id, len(slices))
                send_project_to_telegram(bot_token, chat_id, project, slices)
                state.seen_ids.append(project.id)
                sent_count += 1
                if idx < len(ordered) - 1:
                    time.sleep(1.5)
            except Exception as exc:
                logger.exception("Ошибка отправки FL.ru #%d: %s", project.id, exc)
    return sent_count


def check_projects(
    bot_token: str,
    chat_id: str,
    state: BotState,
    force_latest_count: int | None = None,
) -> int:
    projects = fetch_matching_projects()
    if not projects:
        return 0

    filtered = [p for p in projects if not _is_banned(p, state)]

    if force_latest_count is not None:
        to_send = filtered[:force_latest_count]
        sent = _send_projects_batch(bot_token, chat_id, to_send, state)
        for p in projects:
            state.seen_ids.append(p.id)
        save_state(state)
        return sent

    seen_set = set(state.seen_ids)
    new_projects = [p for p in filtered if p.id not in seen_set]
    logger.info("Новых бесплатных проектов FL.ru: %d", len(new_projects))
    if not new_projects:
        return 0

    if state.is_first_run:
        to_send = new_projects[:INITIAL_SEND_LIMIT]
        for p in new_projects[INITIAL_SEND_LIMIT:]:
            state.seen_ids.append(p.id)
        state.is_first_run = False
    else:
        to_send = new_projects[:MAX_SEND_PER_RUN]

    sent = _send_projects_batch(bot_token, chat_id, to_send, state)
    save_state(state)
    logger.info("Отправлено проектов FL.ru: %d", sent)
    return sent


def check_inbox(bot_token: str, chat_id: str, state: BotState) -> int:
    """
    Проверяет личные сообщения и уведомления на FL.ru.
    Работает всегда (даже при /stop).
    """
    status = fetch_fl_inbox_status()
    if status is None:
        return 0

    sent = 0
    seen_keys = set(state.seen_msg_keys)

    # 1. Конкретные непрочитанные сообщения из диалогов (если есть текст/отправитель)
    new_msgs = [m for m in status.messages if m.key not in seen_keys]
    for msg in new_msgs:
        try:
            send_fl_inbox_message(bot_token, chat_id, msg)
            state.seen_msg_keys.append(msg.key)
            sent += 1
        except Exception as exc:
            logger.exception("Ошибка отправки ЛС FL.ru: %s", exc)

    # 2. Общий счётчик непрочитанных чатов (ловит также заказы/услуги/поддержку)
    if state.inbox_initialized:
        if status.chat_unread_total > state.last_chat_unread_total and sent == 0:
            bd = status.chat_breakdown
            parts = []
            if bd.get("offers"):
                parts.append(f"по откликам: {bd['offers']}")
            if bd.get("orders"):
                parts.append(f"по заказам: {bd['orders']}")
            if bd.get("tservices"):
                parts.append(f"по услугам: {bd['tservices']}")
            if bd.get("fl_team"):
                parts.append(f"от FL.ru: {bd['fl_team']}")
            detail = f" ({', '.join(parts)})" if parts else ""
            send_text_message(
                bot_token,
                chat_id,
                f"💬 <b>Новое личное сообщение на FL.ru!</b>\n\n"
                f"Непрочитанных чатов: <b>{status.chat_unread_total}</b>{detail}\n\n"
                f'🔗 <a href="{FL_MESSAGES_URL}">Открыть чаты FL.ru</a>\n{FL_MESSAGES_URL}',
            )
            sent += 1

        if status.notif_unread > state.last_notif_unread:
            send_text_message(
                bot_token,
                chat_id,
                f"🔔 <b>Новое уведомление на FL.ru!</b>\n\n"
                f"Непрочитанных уведомлений: <b>{status.notif_unread}</b>\n\n"
                f'🔗 <a href="https://www.fl.ru/notifications/">Открыть уведомления FL.ru</a>',
            )
            sent += 1

    state.last_chat_unread_total = status.chat_unread_total
    state.last_notif_unread = status.notif_unread
    state.inbox_initialized = True
    save_state(state)
    return sent


def process_commands(bot_token: str, chat_id: str, state: BotState) -> bool:
    commands, new_uid = fetch_tg_commands(bot_token, chat_id, state.last_update_id)
    if new_uid != state.last_update_id:
        state.last_update_id = new_uid
        save_state(state)

    if not commands:
        return False

    restarted = False
    for cmd, arg in commands:
        if cmd == "stop":
            state.paused = True
            save_state(state)
            send_text_message(
                bot_token,
                chat_id,
                "⏸ <b>Рассылка заказов FL.ru остановлена.</b>\n"
                "💬 Личные сообщения и уведомления FL.ru продолжают приходить.\n\n"
                "Чтобы включить снова и получить 5 последних бесплатных заказов, отправь /start",
            )
        elif cmd == "start":
            state.paused = False
            save_state(state)
            send_text_message(
                bot_token,
                chat_id,
                f"▶️ <b>Рассылка FL.ru включена!</b> Отправляю {START_SEND_LIMIT} последних заказов «Для всех»...",
            )
            try:
                check_projects(bot_token, chat_id, state, force_latest_count=START_SEND_LIMIT)
            except Exception as exc:
                logger.exception("Ошибка /start на FL.ru: %s", exc)
            restarted = True
        elif cmd == "ban_word":
            words = _parse_word_arg(arg)
            if not words:
                send_text_message(bot_token, chat_id, "ℹ️ Пример: <code>/ban_word битрикс, 1с</code>")
                continue
            added = []
            for w in words:
                if w not in state.banned_words:
                    state.banned_words.append(w)
                    added.append(w)
            save_state(state)
            if added:
                txt = ", ".join(f"<code>{html_lib.escape(w)}</code>" for w in added)
                send_text_message(bot_token, chat_id, f"🚫 Добавлено в стоп-слова FL.ru: {txt}")
            else:
                send_text_message(bot_token, chat_id, "ℹ️ Эти слова уже в ЧС (/banlist).")
        elif cmd == "unban_word":
            words = _parse_word_arg(arg)
            if not words:
                send_text_message(bot_token, chat_id, "ℹ️ Пример: <code>/unban_word битрикс</code>")
                continue
            removed = [w for w in words if w in state.banned_words]
            state.banned_words = [w for w in state.banned_words if w not in set(words)]
            save_state(state)
            if removed:
                txt = ", ".join(f"<code>{html_lib.escape(w)}</code>" for w in removed)
                send_text_message(bot_token, chat_id, f"✅ Убрано из стоп-слов: {txt}")
            else:
                send_text_message(bot_token, chat_id, "ℹ️ Таких слов нет в ЧС (/banlist).")
        elif cmd == "banlist":
            words_str = ", ".join(f"<code>{html_lib.escape(w)}</code>" for w in state.banned_words) if state.banned_words else "<i>пусто</i>"
            send_text_message(
                bot_token,
                chat_id,
                f"🚫 <b>Чёрный список FL.ru ({len(state.banned_words)}):</b>\n{words_str}\n\n"
                f"Добавить: <code>/ban_word фраза</code>\nУбрать: <code>/unban_word фраза</code>",
            )
        elif cmd == "status":
            orders_st = "⏸ на паузе (/start чтобы включить)" if state.paused else "✅ активна (каждые 2 мин)"
            send_text_message(
                bot_token,
                chat_id,
                f"🤖 <b>Статус FL.ru-бота:</b>\n\n"
                f"🟢 Заказы «Для всех» (IT): {orders_st}\n"
                f"💬 Чаты и уведомления FL.ru: ✅ активны всегда (каждую 1 мин)\n"
                f"🚫 Стоп-слов: <b>{len(state.banned_words)}</b> (/banlist)\n"
                f"📦 Отслежено проектов: {len(state.seen_ids)}",
            )

    return restarted


def run_dry(dry_limit: int = 2) -> int:
    projects = fetch_matching_projects()
    if not projects:
        logger.info("Бесплатных проектов FL.ru не найдено.")
        return 0
    out_dir = Path("screenshots")
    out_dir.mkdir(exist_ok=True)
    with FlScreenshotter() as shotter:
        for project in projects[:dry_limit]:
            slices = shotter.capture_project(project)
            saved = save_debug_slices(slices, str(out_dir / f"fl_{project.id}"))
            logger.info("DRY RUN: FL #%d -> %d скрин(ов): %s", project.id, len(saved), saved)
            print("\n--- CAPTION ---")
            print(build_caption(project, len(slices)))
            print("---------------\n")
    return 0


def run(dry_run: bool = False, dry_limit: int = 2, loop_minutes: int = 0, interval_seconds: int = 120) -> int:
    if dry_run:
        return run_dry(dry_limit=dry_limit)

    bot_token = os.environ.get("TG_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    if not bot_token or not chat_id:
        logger.error("Не заданы TG_BOT_TOKEN и/или TG_CHAT_ID.")
        return 1

    register_bot_commands(bot_token)
    state = load_state()
    if state.last_update_id == 0:
        _, initial_uid = fetch_tg_commands(bot_token, chat_id, 0)
        if initial_uid > 0:
            state.last_update_id = initial_uid
            save_state(state)

    if loop_minutes <= 0:
        restarted = process_commands(bot_token, chat_id, state)
        check_inbox(bot_token, chat_id, state)
        if not state.paused and not restarted:
            check_projects(bot_token, chat_id, state)
        return 0

    deadline = time.monotonic() + loop_minutes * 60
    next_projects_at = 0.0
    next_inbox_at = 0.0
    cycle = 0

    while True:
        now = time.monotonic()
        if now >= deadline:
            break

        try:
            restarted = process_commands(bot_token, chat_id, state)
            if restarted:
                next_projects_at = time.monotonic() + interval_seconds
        except Exception as exc:
            logger.exception("Ошибка команд TG: %s", exc)

        now = time.monotonic()
        if now >= next_inbox_at:
            try:
                check_inbox(bot_token, chat_id, state)
            except Exception as exc:
                logger.exception("Ошибка проверки чатов FL.ru: %s", exc)
            next_inbox_at = time.monotonic() + INBOX_CHECK_INTERVAL_SECONDS

        now = time.monotonic()
        if now >= next_projects_at:
            cycle += 1
            if state.paused:
                logger.info("Цикл #%d: заказы FL.ru на паузе (/stop).", cycle)
            else:
                logger.info("=== Цикл проверки FL.ru #%d ===", cycle)
                try:
                    check_projects(bot_token, chat_id, state)
                except Exception as exc:
                    logger.exception("Ошибка проверки FL.ru в цикле #%d: %s", cycle, exc)
            next_projects_at = time.monotonic() + interval_seconds

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(TG_POLL_INTERVAL_SECONDS, remaining))

    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="FL.ru -> Telegram monitor")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=2)
    parser.add_argument("--loop-minutes", type=int, default=0)
    parser.add_argument("--interval-seconds", type=int, default=120)
    args = parser.parse_args()
    sys.exit(
        run(
            dry_run=args.dry_run,
            dry_limit=args.limit,
            loop_minutes=args.loop_minutes,
            interval_seconds=args.interval_seconds,
        )
    )


if __name__ == "__main__":
    main()
