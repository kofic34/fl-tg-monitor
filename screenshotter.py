"""
Скриншотер проектов FL.ru через Playwright + умная нарезка длинных карточек.
Снимает `.fl-project-content` (заголовок, бюджет, полное описание и карточку заказчика),
убирает всплывашки и кнопку «?», подсвечивает цену и при необходимости режет на 2+ скрина.
"""

from __future__ import annotations

import html as html_lib
import io
import logging
import os
from typing import Iterable

from PIL import Image
from playwright.sync_api import Browser, BrowserContext, Playwright, sync_playwright

from config import (
    DEVICE_SCALE_FACTOR,
    HIGHLIGHT_PRICE,
    MAX_SLICE_CSS_HEIGHT,
    USER_AGENT,
    VIEWPORT_HEIGHT,
    VIEWPORT_WIDTH,
)
from fl_parser import FlProject

logger = logging.getLogger(__name__)


def _row_is_clean_cut(img: Image.Image, y: int) -> bool:
    width = img.width
    margin = max(16, int(width * 0.04))
    sample_xs = range(margin, width - margin, max(2, (width - 2 * margin) // 200))
    pixels = [img.getpixel((x, y)) for x in sample_xs]
    if not pixels:
        return True
    r0, g0, b0 = pixels[0][:3]
    for px in pixels[1:]:
        if abs(px[0] - r0) + abs(px[1] - g0) + abs(px[2] - b0) > 24:
            return False
    return True


def _find_best_cut_y(img: Image.Image, ideal_y: int, min_y: int) -> int:
    search_start = min(ideal_y, img.height - 1)
    search_end = max(min_y, ideal_y - int(220 * DEVICE_SCALE_FACTOR))
    for y in range(search_start, search_end, -2):
        if _row_is_clean_cut(img, y):
            return y
    search_down_end = min(img.height - 1, ideal_y + int(120 * DEVICE_SCALE_FACTOR))
    for y in range(search_start, search_down_end, 2):
        if _row_is_clean_cut(img, y):
            return y
    return ideal_y


def slice_tall_image(png_bytes: bytes) -> list[bytes]:
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    max_slice_px = MAX_SLICE_CSS_HEIGHT * DEVICE_SCALE_FACTOR
    if img.height <= int(max_slice_px * 1.15):
        return [png_bytes]

    cuts: list[int] = [0]
    y = 0
    min_chunk_px = int(280 * DEVICE_SCALE_FACTOR)
    while y + int(max_slice_px * 1.15) < img.height:
        ideal_cut = y + max_slice_px
        cut_y = _find_best_cut_y(img, ideal_cut, y + min_chunk_px)
        if cut_y <= y + 50:
            cut_y = ideal_cut
        cuts.append(cut_y)
        y = cut_y
    cuts.append(img.height)

    if len(cuts) > 2 and (cuts[-1] - cuts[-2]) < int(180 * DEVICE_SCALE_FACTOR):
        cuts.pop(-2)

    slices: list[bytes] = []
    pad = int(12 * DEVICE_SCALE_FACTOR)
    for idx in range(len(cuts) - 1):
        crop = img.crop((0, cuts[idx], img.width, cuts[idx + 1]))
        top_pad = pad if idx > 0 else 0
        bottom_pad = pad if idx < len(cuts) - 2 else 0
        if top_pad or bottom_pad:
            canvas = Image.new("RGB", (crop.width, crop.height + top_pad + bottom_pad), (255, 255, 255))
            canvas.paste(crop, (0, top_pad))
            crop = canvas
        buf = io.BytesIO()
        crop.save(buf, format="PNG", optimize=True)
        slices.append(buf.getvalue())
    return slices


def _render_fallback_html(project: FlProject) -> str:
    title_esc = html_lib.escape(project.title)
    cat_esc = html_lib.escape(project.category_name)
    price_esc = html_lib.escape(project.price_text)
    desc_esc = html_lib.escape(project.description).replace("\n", "<br>")
    return f"""<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8">
<style>
  body {{ margin: 0; padding: 20px; background: #f5f6f8; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; color: #1f2328; }}
  .card {{ width: 900px; background: #fff; border: 1px solid #e2e6ec; border-radius: 10px; padding: 24px 28px; }}
  .header {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; margin-bottom: 14px; }}
  .title {{ font-size: 22px; font-weight: 700; color: #111827; margin: 0 0 8px 0; }}
  .badges {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  .badge {{ font-size: 13px; padding: 3px 10px; border-radius: 6px; background: #f1f5f9; color: #334155; }}
  .badge.free {{ background: #dcfce7; color: #166534; font-weight: 700; }}
  .price {{ flex-shrink: 0; background: #ecfdf3; border: 2px solid #22c55e; border-radius: 8px; padding: 10px 14px; font-size: 20px; font-weight: 800; color: #15803d; }}
  .desc {{ font-size: 15px; line-height: 1.55; color: #24292f; margin: 14px 0; }}
  .foot {{ font-size: 13px; color: #64748b; border-top: 1px solid #f1f5f9; padding-top: 10px; }}
</style></head>
<body>
  <div class="card" id="fallback-card">
    <div class="header">
      <div>
        <h1 class="title">{title_esc}</h1>
        <div class="badges">
          <span class="badge free">Для всех (бесплатный отклик)</span>
          <span class="badge">{html_lib.escape(project.project_type)}</span>
          <span class="badge">{cat_esc}</span>
        </div>
      </div>
      <div class="price">{price_esc}</div>
    </div>
    <div class="desc">{desc_esc}</div>
    <div class="foot">{html_lib.escape(project.published_text)} · {html_lib.escape(project.responses_text)}</div>
  </div>
</body></html>"""


class FlScreenshotter:
    def __init__(self) -> None:
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None

    def __enter__(self) -> FlScreenshotter:
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        self._context = self._browser.new_context(
            viewport={"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
            device_scale_factor=DEVICE_SCALE_FACTOR,
            locale="ru-RU",
            user_agent=USER_AGENT,
        )
        fl_cookie = os.environ.get("FL_COOKIE", "").strip()
        if fl_cookie:
            cookies = []
            for part in fl_cookie.split(";"):
                if "=" in part:
                    name, val = part.strip().split("=", 1)
                    if name:
                        cookies.append({
                            "name": name.strip(),
                            "value": val.strip(),
                            "domain": ".fl.ru",
                            "path": "/",
                        })
            if cookies:
                self._context.add_cookies(cookies)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._context:
            self._context.close()
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    def _capture_live_card(self, project: FlProject) -> bytes | None:
        assert self._context is not None
        page = self._context.new_page()
        try:
            page.goto(project.url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector(".fl-project-content, [id^='projectp']", state="visible", timeout=15000)
            page.wait_for_timeout(1200)

            page.evaluate(
                """(highlightPrice) => {
                    // Убираем верхний sticky/fixed header, плавающую кнопку «?» и cookie-баннеры
                    document.querySelectorAll('header, nav, div, button, a, section').forEach(el => {
                        const style = window.getComputedStyle(el);
                        if (style.position === 'fixed' || style.position === 'sticky') {
                            el.style.setProperty('display', 'none', 'important');
                        }
                    });
                    const content = document.querySelector('.fl-project-content');
                    if (content) {
                        content.style.background = '#ffffff';
                        content.style.padding = '24px 28px';
                        content.style.borderRadius = '8px';

                        // Убираем форму «Ваш отклик» и список чужих откликов внизу, чтобы не раздувать скрин
                        content.querySelectorAll('form, #offers-list, .b-layout__offers, [id*="offer"]').forEach(el => {
                            const txt = el.innerText || '';
                            if (txt.includes('Ваш отклик') || txt.includes('Отправить отклик') || txt.includes('Предложения фрилансеров')) {
                                el.style.setProperty('display', 'none', 'important');
                            }
                        });
                        // Также скрываем обёртку заголовка «Ваш отклик», если она выше <form>
                        content.querySelectorAll('h2, h3, div').forEach(el => {
                            const txt = (el.innerText || '').trim();
                            if (txt === 'Ваш отклик' || txt.startsWith('Ваш отклик\\n')) {
                                el.style.setProperty('display', 'none', 'important');
                            }
                        });

                        // Подсвечиваем цену/оплату
                        if (highlightPrice) {
                            const candidates = content.querySelectorAll('.b-layout__txt_bold, .text-4, .text-3, [class*="price"]');
                            for (const el of candidates) {
                                const txt = (el.innerText || '').trim();
                                if (txt.startsWith('Бюджет:') || txt.startsWith('Оплата:') || txt.includes('₽') || txt.includes('по договоренности')) {
                                    if (txt.length < 80) {
                                        el.style.background = '#ecfdf3';
                                        el.style.border = '2px solid #22c55e';
                                        el.style.borderRadius = '8px';
                                        el.style.padding = '6px 12px';
                                        el.style.display = 'inline-block';
                                        break;
                                    }
                                }
                            }
                        }
                    }
                    window.scrollTo(0, 0);
                }""",
                HIGHLIGHT_PRICE,
            )

            target = page.locator(".fl-project-content").first
            if target.count() == 0:
                target = page.locator("[id^='project_info_']").first
            return target.screenshot(type="png")
        except Exception as exc:
            logger.warning("Не удалось снять живой скриншот %s (%s), использую резервный рендер", project.url, exc)
            return None
        finally:
            page.close()

    def _capture_fallback_card(self, project: FlProject) -> bytes:
        assert self._context is not None
        page = self._context.new_page()
        try:
            page.set_content(_render_fallback_html(project), wait_until="load", timeout=15000)
            page.wait_for_timeout(300)
            return page.locator("#fallback-card").screenshot(type="png")
        finally:
            page.close()

    def capture_project(self, project: FlProject) -> list[bytes]:
        raw_png = self._capture_live_card(project)
        if not raw_png:
            raw_png = self._capture_fallback_card(project)
        return slice_tall_image(raw_png)


def save_debug_slices(slices: Iterable[bytes], prefix: str) -> list[str]:
    paths: list[str] = []
    for idx, data in enumerate(slices, start=1):
        out = f"{prefix}_part{idx}.png"
        with open(out, "wb") as fh:
            fh.write(data)
        paths.append(out)
    return paths
