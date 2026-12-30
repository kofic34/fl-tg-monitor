"""
Конфигурация монитора биржи FL.ru -> Telegram.
Отслеживает только бесплатные для отклика проекты (метка «Для всех»)
в категориях программирования и IT.
"""

# Категории FL.ru (URL -> человекочитаемое название)
MONITORED_CATEGORIES: list[tuple[str, str]] = [
    ("https://www.fl.ru/projects/category/programmirovanie/", "Программирование"),
    ("https://www.fl.ru/projects/category/saity/", "Сайты"),
    ("https://www.fl.ru/projects/category/ai-iskusstvenniy-intellekt/", "AI — Искусственный интеллект"),
    ("https://www.fl.ru/projects/category/avtomatizaciya-biznesa/", "Автоматизация бизнеса"),
    ("https://www.fl.ru/projects/category/messengers/", "Мессенджеры"),
    ("https://www.fl.ru/projects/category/mobile/", "Mobile"),
]

# True = брать ТОЛЬКО проекты с меткой «Для всех» (бесплатный отклик без пакета откликов)
ONLY_FREE_FOR_ALL: bool = True

# Пропускать закрытые проекты, где уже выбран исполнитель («Исполнитель определён»)
SKIP_ASSIGNED: bool = True

# Сколько страниц проверять на каждую категорию (30 проектов на странице)
PAGES_PER_CATEGORY: int = 1

# Сколько проектов прислать при самом первом запуске
INITIAL_SEND_LIMIT: int = 3

# Сколько последних бесплатных проектов прислать по команде /start
START_SEND_LIMIT: int = 5

# Максимум отправок за один цикл
MAX_SEND_PER_RUN: int = 15

# Интервалы (в секундах)
INBOX_CHECK_INTERVAL_SECONDS: int = 60
TG_POLL_INTERVAL_SECONDS: int = 5

# Настройки скриншотов
VIEWPORT_WIDTH: int = 1280
VIEWPORT_HEIGHT: int = 900
DEVICE_SCALE_FACTOR: int = 2
MAX_SLICE_CSS_HEIGHT: int = 900
HIGHLIGHT_PRICE: bool = True

# Файл состояния
STATE_FILE: str = "data/seen_ids.json"
MAX_SEEN_IDS: int = 2500

USER_AGENT: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
