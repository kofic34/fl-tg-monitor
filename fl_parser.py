"""
Парсер биржи FL.ru (fl.ru/projects/category/...).
Фильтрует строго бесплатные проекты с меткой «Для всех» (не требующие пакета откликов).
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass

import requests
from bs4 import BeautifulSoup

from config import (
    MONITORED_CATEGORIES,
    ONLY_FREE_FOR_ALL,
    PAGES_PER_CATEGORY,
    SKIP_ASSIGNED,
    USER_AGENT,
)

logger = logging.getLogger(__name__)

FL_BASE = "https://www.fl.ru"
PROJECT_ID_RE = re.compile(r"project-item(\d+)")


@dataclass
class FlProject:
    id: int
    title: str
    url: str
    category_name: str
    price_text: str
    description: str
    project_type: str
    is_free_for_all: bool
    published_text: str
    responses_text: str


def _build_session() -> requests.Session:
    session = requests.Session()
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "Referer": "https://www.fl.ru/projects/",
    }
    fl_cookie = os.environ.get("FL_COOKIE", "").strip()
    if fl_cookie:
        headers["Cookie"] = fl_cookie
    session.headers.update(headers)
    return session


def _fetch_html(session: requests.Session, url: str, retries: int = 3) -> str:
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = session.get(url, timeout=25)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as exc:
            last_exc = exc
            logger.warning("Ошибка загрузки %s (попытка %d/%d): %s", url, attempt, retries, exc)
            if attempt < retries:
                time.sleep(2 * attempt)
    logger.error("Не удалось загрузить %s: %s", url, last_exc)
    return ""


def _parse_card(card, category_name: str) -> FlProject | None:
    raw_id = str(card.get("id") or "")
    m = PROJECT_ID_RE.search(raw_id)
    if not m:
        return None
    project_id = int(m.group(1))

    title_a = card.select_one("h2 a[href*='/projects/']") or card.select_one("a[href*='/projects/']")
    if not title_a:
        return None
    title = title_a.get_text(" ", strip=True)
    href = str(title_a.get("href") or "").strip()
    url = href if href.startswith("http") else f"{FL_BASE}{href}"

    full_text = card.get_text(" ", strip=True)
    full_low = full_text.lower()

    if SKIP_ASSIGNED and "исполнитель определён" in full_low:
        return None

    # Проверяем метку «Для всех» (бесплатный отклик без пакета откликов)
    is_free_for_all = False
    for span in card.select("span"):
        stxt = span.get_text(" ", strip=True).lower()
        tip = str(span.get("data-tip-txt") or "").lower()
        if stxt == "для всех" or "для ответа на проекты «для всех»" in tip:
            is_free_for_all = True
            break

    if ONLY_FREE_FOR_ALL and not is_free_for_all:
        return None

    price_el = card.select_one(".b-post__price")
    price_text = re.sub(r"\s+", " ", price_el.get_text(" ", strip=True)) if price_el else "по договорённости"

    desc_el = card.select_one(".b-post__body .b-post__txt")
    description = desc_el.get_text(" ", strip=True) if desc_el else ""

    # Тип (Заказ / Вакансия / Конкурс)
    project_type = "Заказ"
    if "вакансия" in full_low:
        project_type = "Вакансия"
    elif "конкурс" in full_low:
        project_type = "Конкурс"

    # Время публикации и количество ответов
    pub_el = card.select_one(".b-post__foot .text-gray-opacity-4")
    published_text = pub_el.get_text(" ", strip=True) if pub_el else ""

    resp_el = card.select_one("[data-id='fl-view-count-href']")
    responses_text = re.sub(r"\s+", " ", resp_el.get_text(" ", strip=True)) if resp_el else ""

    return FlProject(
        id=project_id,
        title=title,
        url=url,
        category_name=category_name,
        price_text=price_text,
        description=description,
        project_type=project_type,
        is_free_for_all=is_free_for_all,
        published_text=published_text,
        responses_text=responses_text,
    )


def fetch_matching_projects() -> list[FlProject]:
    """
    Проходит по выбранным IT-категориям FL.ru и возвращает уникальные проекты
    с меткой «Для всех», отсортированные от самых новых к старым (по ID).
    """
    session = _build_session()
    by_id: dict[int, FlProject] = {}

    for base_url, cat_name in MONITORED_CATEGORIES:
        for page_num in range(1, PAGES_PER_CATEGORY + 1):
            url = base_url if page_num == 1 else f"{base_url.rstrip('/')}/page-{page_num}/"
            html = _fetch_html(session, url)
            if not html:
                continue

            soup = BeautifulSoup(html, "html.parser")
            cards = soup.select("div.b-post[id^='project-item']")
            matched_in_cat = 0
            for card in cards:
                project = _parse_card(card, cat_name)
                if not project:
                    continue
                matched_in_cat += 1
                if project.id not in by_id:
                    by_id[project.id] = project

            logger.info("FL.ru [%s] стр.%d: всего %d карточек, бесплатных «Для всех»: %d", cat_name, page_num, len(cards), matched_in_cat)
            time.sleep(0.5)

    # Сортируем по ID по убыванию (самые новые сверху)
    result = sorted(by_id.values(), key=lambda p: p.id, reverse=True)
    logger.info("Итого уникальных бесплатных «Для всех» проектов по IT: %d", len(result))
    return result
