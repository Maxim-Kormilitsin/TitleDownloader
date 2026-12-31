import asyncio
import json
import math
import os
import sys
import time
from pathlib import Path

import flet as ft
import flet_video as fv

try:
    from logic import (
        DEFAULT_TOKEN,
        USER_AGENT,
        ApiError,
        DownloadManager,
        PosterCache,
        Storage,
        TitleClient,
        choose_quality,
        format_bytes,
        format_eta,
        format_time,
        get_default_downloads_dir,
        is_android_env,
        make_transfer_filename,
        scan_offline_library,
    )
    from pip_service import TitlePip
except ImportError:
    from src.logic import (
        DEFAULT_TOKEN,
        USER_AGENT,
        ApiError,
        DownloadManager,
        PosterCache,
        Storage,
        TitleClient,
        choose_quality,
        format_bytes,
        format_eta,
        format_time,
        get_default_downloads_dir,
        is_android_env,
        make_transfer_filename,
        scan_offline_library,
    )
    from src.pip_service import TitlePip

THEMES = {
    "dark": {
        "BG": "#0b0e17",
        "BG_ELEV": "#131826",
        "BG_CARD": "#181f31",
        "BG_HOVER": "#212b42",
        "BORDER": "#26314a",
        "TEXT": "#eef2ff",
        "TEXT_DIM": "#94a3b8",
        "ACCENT": "#6366f1",
        "ACCENT_SOFT": "#262b54",
        "ACCENT_TEXT": "#c7d2fe",
        "GREEN": "#22c55e",
        "GREEN_SOFT": "#132920",
        "GREEN_TEXT": "#bbf7d0",
        "GREEN_BTN_FG": "#052e16",
        "AMBER": "#f59e0b",
        "AMBER_SOFT": "#2e2412",
        "RED": "#ef4444",
        "ERR_BG": "#7f1d1d",
        "OK_BG": "#14532d",
        "SEL_BG": "#1e3a5f",
        "SEL_BORDER": "#38bdf8",
        "SEL_TEXT": "#e0f2fe",
    },
    "light": {
        "BG": "#f4f6fb",
        "BG_ELEV": "#ffffff",
        "BG_CARD": "#ffffff",
        "BG_HOVER": "#eef2ff",
        "BORDER": "#d5dce8",
        "TEXT": "#0f172a",
        "TEXT_DIM": "#475569",
        "ACCENT": "#4f46e5",
        "ACCENT_SOFT": "#e0e7ff",
        "ACCENT_TEXT": "#3730a3",
        "GREEN": "#16a34a",
        "GREEN_SOFT": "#dcfce7",
        "GREEN_TEXT": "#166534",
        "GREEN_BTN_FG": "#ffffff",
        "AMBER": "#d97706",
        "AMBER_SOFT": "#fef3c7",
        "RED": "#dc2626",
        "ERR_BG": "#b91c1c",
        "OK_BG": "#15803d",
        "SEL_BG": "#dbeafe",
        "SEL_BORDER": "#2563eb",
        "SEL_TEXT": "#1e40af",
    },
}

THEME_OPTIONS = [
    ("dark", "Тёмная (по умолчанию)"),
    ("light", "Светлая"),
]

BG = THEMES["dark"]["BG"]
BG_ELEV = THEMES["dark"]["BG_ELEV"]
BG_CARD = THEMES["dark"]["BG_CARD"]
BG_HOVER = THEMES["dark"]["BG_HOVER"]
BORDER = THEMES["dark"]["BORDER"]
TEXT = THEMES["dark"]["TEXT"]
TEXT_DIM = THEMES["dark"]["TEXT_DIM"]
ACCENT = THEMES["dark"]["ACCENT"]
ACCENT_SOFT = THEMES["dark"]["ACCENT_SOFT"]
ACCENT_TEXT = THEMES["dark"]["ACCENT_TEXT"]
GREEN = THEMES["dark"]["GREEN"]
GREEN_SOFT = THEMES["dark"]["GREEN_SOFT"]
GREEN_TEXT = THEMES["dark"]["GREEN_TEXT"]
GREEN_BTN_FG = THEMES["dark"]["GREEN_BTN_FG"]
AMBER = THEMES["dark"]["AMBER"]
AMBER_SOFT = THEMES["dark"]["AMBER_SOFT"]
RED = THEMES["dark"]["RED"]
ERR_BG = THEMES["dark"]["ERR_BG"]
OK_BG = THEMES["dark"]["OK_BG"]
SEL_BG = THEMES["dark"]["SEL_BG"]
SEL_BORDER = THEMES["dark"]["SEL_BORDER"]
SEL_TEXT = THEMES["dark"]["SEL_TEXT"]
INPUT_BORDER = {}


def apply_theme_palette(mode: str):
    global BG, BG_ELEV, BG_CARD, BG_HOVER, BORDER, TEXT, TEXT_DIM
    global ACCENT, ACCENT_SOFT, ACCENT_TEXT, GREEN, GREEN_SOFT, GREEN_TEXT, GREEN_BTN_FG
    global AMBER, AMBER_SOFT, RED, ERR_BG, OK_BG, SEL_BG, SEL_BORDER, SEL_TEXT, INPUT_BORDER
    p = THEMES["light" if mode == "light" else "dark"]
    BG = p["BG"]
    BG_ELEV = p["BG_ELEV"]
    BG_CARD = p["BG_CARD"]
    BG_HOVER = p["BG_HOVER"]
    BORDER = p["BORDER"]
    TEXT = p["TEXT"]
    TEXT_DIM = p["TEXT_DIM"]
    ACCENT = p["ACCENT"]
    ACCENT_SOFT = p["ACCENT_SOFT"]
    ACCENT_TEXT = p["ACCENT_TEXT"]
    GREEN = p["GREEN"]
    GREEN_SOFT = p["GREEN_SOFT"]
    GREEN_TEXT = p["GREEN_TEXT"]
    GREEN_BTN_FG = p["GREEN_BTN_FG"]
    AMBER = p["AMBER"]
    AMBER_SOFT = p["AMBER_SOFT"]
    RED = p["RED"]
    ERR_BG = p["ERR_BG"]
    OK_BG = p["OK_BG"]
    SEL_BG = p["SEL_BG"]
    SEL_BORDER = p["SEL_BORDER"]
    SEL_TEXT = p["SEL_TEXT"]
    INPUT_BORDER = {
        ft.ControlState.DEFAULT: ft.OutlineInputBorder(border_radius=10, side=ft.BorderSide(1, BORDER)),
        ft.ControlState.FOCUSED: ft.OutlineInputBorder(border_radius=10, side=ft.BorderSide(1.5, ACCENT)),
    }


apply_theme_palette("dark")

SEARCH_MODES = [
    ("title", "По названию"),
    ("shikimori", "ID каталога"),
    ("kinopoisk", "ID кинобазы"),
    ("imdb", "ID (tt…)"),
    ("url", "Прямая ссылка"),
]

SEARCH_HINTS = {
    "title": "Поиск тайтла по названию...",
    "shikimori": "Числовой ID каталога (напр. 16498)...",
    "kinopoisk": "Числовой ID кинобазы (напр. 301)...",
    "imdb": "Международный ID (напр. tt0903747)...",
    "url": "Вставьте прямую ссылку на плеер...",
}

TYPE_OPTIONS = [
    ("anime-serial,anime", "Основные"),
    ("", "Весь каталог"),
    ("anime-serial", "Многосерийные"),
    ("anime", "Полнометражные"),
    ("foreign-serial,russian-serial,foreign-movie,russian-movie", "Другие"),
    ("cartoon-serial,cartoon", "Мультфильмы"),
]

SORT_OPTIONS = [
    ("updated_at", "Обновление"),
    ("imdb_rating", "Рейтинг (мир)"),
    ("kinopoisk_rating", "Рейтинг (база)"),
    ("shikimori_rating", "Рейтинг (кат.)"),
    ("year", "По году"),
]

TR_TYPE_OPTIONS = [
    ("", "Любой перевод"),
    ("voice", "Только озвучка"),
    ("subtitles", "Только субтитры"),
]

QUALITY_OPTIONS = [
    ("max", "Макс."),
    ("1080", "1080p"),
    ("720", "720p"),
    ("480", "480p"),
    ("360", "360p"),
]

NET_OPTIONS = [
    ("direct", "Прямое соединение"),
    ("system", "Системный прокси"),
    ("proxy", "Свой прокси (HTTP / SOCKS5)"),
]

MIRROR_OPTIONS = [
    ("auto", "Авто (рекомендуется)"),
    ("kodikplayer.com", "Зеркало 1 (основное)"),
    ("kodik.info", "Зеркало 2"),
    ("aniqit.com", "Зеркало 3"),
]

SPEED_OPTIONS = [0.75, 1.0, 1.25, 1.5, 2.0]

STATUS_LABELS = {
    "queued": "В очереди",
    "resolving": "Поиск ссылки...",
    "downloading": "Загрузка",
    "muxing": "Сборка MP4...",
    "completed": "Готово",
    "paused": "Пауза",
    "cancelled": "Отменено",
    "error": "Ошибка",
}

NAV_ITEMS = [
    ("catalog", "Каталог", ft.Icons.EXPLORE_OUTLINED, ft.Icons.EXPLORE),
    ("downloads", "Загрузки", ft.Icons.DOWNLOAD_OUTLINED, ft.Icons.DOWNLOAD),
    ("history", "История", ft.Icons.HISTORY_OUTLINED, ft.Icons.HISTORY),
    ("bookmarks", "Закладки", ft.Icons.BOOKMARK_BORDER, ft.Icons.BOOKMARK),
    ("transfer", "Перенос", ft.Icons.SWAP_HORIZ_OUTLINED, ft.Icons.SWAP_HORIZ),
    ("settings", "Настройки", ft.Icons.SETTINGS_OUTLINED, ft.Icons.SETTINGS),
]


def _card_key(item: dict) -> str:
    return item.get("group_key") or item.get("kodik_id") or item.get("title") or ""


class TitleDownloaderApp:
    def __init__(self, page: ft.Page):
        self.page = page
        self.storage = Storage()
        self.theme_mode = "light" if self.storage.get_settings().get("theme_mode") == "light" else "dark"
        apply_theme_palette(self.theme_mode)
        self.client = TitleClient(self.storage)
        self.poster_cache = PosterCache(self.client)
        self.downloader = DownloadManager(self.storage, self.client, on_completed=self._on_download_completed)

        self.active_tab = "catalog"
        self.prev_tab = "catalog"
        self.in_detail = False
        self.dl_subtab = "queue"

        self.query = ""
        self._active_query = ""
        self.search_mode = "title"
        self.filter_types = "anime-serial,anime"
        self.filter_sort = "updated_at"
        self.filter_tr_type = ""
        self.group_results = self.storage.get_settings().get("group_results", True) is not False
        self.filters_open = False
        self.catalog_pool = []
        self.catalog_items = []
        self.catalog_total = 0
        self.catalog_is_search = False
        self.next_page = ""
        self.catalog_loading = False
        self.catalog_status = "Загрузка каталога..."
        self._catalog_task = None
        self._catalog_seq = 0
        self._cat_grid = None
        self._cat_status_txt = None
        self._cat_more_box = None
        self._cat_more_btn = None

        self.current_card = None
        self.current_tr_idx = 0
        self.current_season_idx = 0
        self.current_ep = None
        self.current_qualities = []
        self.current_quality = ""
        self.current_stream_url = ""
        self.current_speed = 1.0
        self.pending_seek_sec = 0
        self.select_mode = False
        self.selected_eps = set()
        self.show_all_translations = False
        self.player_loading = False
        self.detail_loading = False
        self.player_error = ""
        self.player_info_text = ""
        self.last_pos_sec = 0
        self.last_dur_sec = 0
        self.video_started_at = 0.0
        self.in_fullscreen = False
        self.in_pip = False
        self._suppress_resize_until = 0.0
        self.last_history_save_ts = 0.0
        self.video_control = None
        self.play_seq = 0
        self.video_widget_id = 0
        self._ep_switching = False
        self._playlist_swapped_at = 0.0
        self._dur_sync_seq = -1
        self.detail_load_seq = 0
        self._detail_refs = {}
        self._sidebar_ref = None
        self._safe_area_ref = None
        self.pip_service = TitlePip(on_change=self._on_pip_changed)
        self.file_picker = ft.FilePicker()

        self.tr_exp_history = True
        self.tr_exp_bookmarks = True
        self.tr_imp_history = True
        self.tr_imp_bookmarks = True
        self.tr_imp_prefer = False
        self.tr_pending_raw = None
        self.tr_pending_name = ""
        self.tr_pending_preview = None
        self.tr_export_note = ""
        self.tr_import_note = ""
        self.tr_busy = False

        self.range_from_val = "1"
        self.range_to_val = ""
        self.diag_text = ""
        self.diag_running = False
        self.splash_visible = True
        self.alive = True
        self._last_layout_bucket = None
        self._dl_poll_task = None
        self._search_field = None
        self._dl_list_holder = None
        self._dl_listview = None
        self._dl_card_refs = {}
        self._dl_rendered_ids = []
        self._dl_badge_texts = []
        self._ui_gen = 0
        self._pending_posters = []
        self._root_holder = ft.Container(expand=True, bgcolor=BG)
        self._splash_layer = self._build_splash_overlay()
        self._stack = ft.Stack(
            expand=True,
            fit=ft.StackFit.EXPAND,
            controls=[self._root_holder, self._splash_layer],
        )

        self._init_settings_draft()

    def _init_settings_draft(self):
        s = self.storage.get_settings()
        self.set_theme = ft.Dropdown(
            label="Тема оформления",
            value=self.theme_mode,
            options=[ft.DropdownOption(key=k, text=v) for k, v in THEME_OPTIONS],
            dense=True,
            bgcolor=BG,
            fill_color=BG,
            filled=True,
            border=INPUT_BORDER,
            text_size=13,
            width=240,
            on_select=self._on_theme_change,
        )
        self.set_dl_dir = ft.TextField(
            value=s.get("download_dir", ""),
            label="Папка загрузок",
            dense=True,
            bgcolor=BG,
            border=INPUT_BORDER,
            text_size=13,
            expand=True,
        )
        self.set_def_q = ft.Dropdown(
            label="Качество по умолчанию",
            value=s.get("default_quality", "max"),
            options=[ft.DropdownOption(key=k, text=v) for k, v in QUALITY_OPTIONS],
            dense=True,
            bgcolor=BG,
            fill_color=BG,
            filled=True,
            border=INPUT_BORDER,
            text_size=13,
            width=180,
        )
        self.set_max_dl = ft.TextField(
            value=str(s.get("max_concurrent_downloads", 2)),
            label="Одновр. загрузок",
            dense=True,
            bgcolor=BG,
            border=INPUT_BORDER,
            text_size=13,
            width=140,
            keyboard_type=ft.KeyboardType.NUMBER,
        )
        self.set_seg_conc = ft.TextField(
            value=str(s.get("segment_concurrency", 6)),
            label="Потоков на файл",
            dense=True,
            bgcolor=BG,
            border=INPUT_BORDER,
            text_size=13,
            width=140,
            keyboard_type=ft.KeyboardType.NUMBER,
        )
        self.set_remux = ft.Switch(
            label="Собирать HLS в MP4 (без потери качества)",
            value=bool(s.get("remux_mp4", True)),
            active_color=ACCENT,
        )
        self.set_subfolders = ft.Switch(
            label="Создавать подпапки для тайтлов и озвучек",
            value=bool(s.get("create_subfolders", True)),
            active_color=ACCENT,
        )
        self.set_autonext = ft.Switch(
            label="Автопереход на следующую серию",
            value=bool(s.get("auto_next_episode", True)),
            active_color=ACCENT,
        )
        self.set_net_mode = ft.Dropdown(
            label="Режим подключения",
            value=s.get("network_mode", "direct"),
            options=[ft.DropdownOption(key=k, text=v) for k, v in NET_OPTIONS],
            dense=True,
            bgcolor=BG,
            fill_color=BG,
            filled=True,
            border=INPUT_BORDER,
            text_size=13,
            width=260,
            on_select=self._on_net_mode_change,
        )
        self.set_proxy = ft.TextField(
            value=s.get("proxy_url", ""),
            label="Прокси (http://... или socks5://user:pass@host:port)",
            dense=True,
            bgcolor=BG,
            border=INPUT_BORDER,
            text_size=13,
            visible=s.get("network_mode", "direct") == "proxy",
        )
        self.set_mirror = ft.Dropdown(
            label="Зеркало плеера",
            value=s.get("preferred_mirror", "auto"),
            options=[ft.DropdownOption(key=k, text=v) for k, v in MIRROR_OPTIONS],
            dense=True,
            bgcolor=BG,
            fill_color=BG,
            filled=True,
            border=INPUT_BORDER,
            text_size=13,
            width=220,
        )
        tok_hint = "Встроенный токен активен" if DEFAULT_TOKEN else "Введите свой API-токен"
        self.set_token = ft.TextField(
            value=s.get("api_token", ""),
            label="API Токен (опционально)",
            hint_text=tok_hint,
            password=True,
            can_reveal_password=True,
            dense=True,
            bgcolor=BG,
            border=INPUT_BORDER,
            text_size=13,
        )

    def _on_net_mode_change(self, e):
        self.set_proxy.visible = self.set_net_mode.value == "proxy"
        self.page.update()

    def _apply_theme_to_settings_controls(self):
        for fld in (self.set_dl_dir, self.set_max_dl, self.set_seg_conc, self.set_proxy, self.set_token):
            fld.bgcolor = BG
            fld.border = INPUT_BORDER
        for dd in (self.set_theme, self.set_def_q, self.set_net_mode, self.set_mirror):
            dd.bgcolor = BG
            dd.fill_color = BG
            dd.border = INPUT_BORDER
        for sw in (self.set_remux, self.set_subfolders, self.set_autonext):
            sw.active_color = ACCENT

    def _apply_theme_to_page(self):
        self.page.theme_mode = ft.ThemeMode.LIGHT if self.theme_mode == "light" else ft.ThemeMode.DARK
        self.page.bgcolor = BG
        self.page.theme = ft.Theme(
            color_scheme_seed=ACCENT,
            scaffold_bgcolor=BG,
            visual_density=ft.VisualDensity.COMPACT,
            navigation_bar_theme=ft.NavigationBarTheme(
                label_text_style=ft.TextStyle(size=10.5),
            ),
        )
        self._root_holder.bgcolor = BG
        self._apply_theme_to_settings_controls()

    def _on_theme_change(self, e):
        new_mode = "light" if (e.control.value == "light") else "dark"
        if new_mode == self.theme_mode:
            return
        self.theme_mode = new_mode
        self.set_theme.value = self.theme_mode
        apply_theme_palette(self.theme_mode)
        self.storage.update_settings({"theme_mode": self.theme_mode})
        self._apply_theme_to_page()
        self._rebuild_ui()

    def _dims(self) -> tuple:
        w = float(self.page.width or 412)
        h = float(self.page.height or 915)
        return w, h

    def _layout_mode(self) -> tuple:
        w, h = self._dims()
        is_landscape = (w > h) and (w >= 540)
        if not is_landscape:
            return False, "portrait", w, h
        if w >= 900:
            return True, "wide", w, h
        if w >= 680:
            return True, "medium", w, h
        return True, "rail", w, h

    def _build_splash_overlay(self) -> ft.Container:
        return ft.Container(
            expand=True,
            bgcolor=BG,
            alignment=ft.Alignment.CENTER,
            visible=True,
            animate_opacity=350,
            opacity=1.0,
            content=ft.Column(
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
                controls=[
                    ft.Container(
                        width=180,
                        height=180,
                        border_radius=24,
                        border=ft.Border.all(1, BORDER),
                        bgcolor=BG_ELEV,
                        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                        alignment=ft.Alignment.CENTER,
                        content=ft.Image(
                            src="rem_splash.gif",
                            width=176,
                            height=176,
                            fit=ft.BoxFit.CONTAIN,
                            gapless_playback=True,
                        ),
                    ),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=10,
                        controls=[
                            ft.Image(
                                src="logo.png",
                                width=28,
                                height=28,
                                border_radius=8,
                                fit=ft.BoxFit.COVER,
                            ),
                            ft.Text("TitleDownloader", size=22, weight=ft.FontWeight.W_800, color=TEXT),
                        ],
                    ),
                    ft.Text("Подготовка каталога...", size=12, color=TEXT_DIM),
                    ft.Container(
                        width=160,
                        content=ft.ProgressBar(color=ACCENT, bgcolor=BG_CARD, border_radius=4),
                    ),
                ],
            ),
        )

    def _toast(self, msg: str, color: str = None):
        try:
            if color == "error" or color == "#7f1d1d":
                bg, fg = ERR_BG, "#ffffff"
            elif color == "ok" or color == "#14532d":
                bg, fg = OK_BG, "#ffffff"
            elif color:
                bg, fg = color, "#ffffff"
            else:
                bg, fg = BG_CARD, TEXT
            self.page.show_dialog(
                ft.SnackBar(
                    content=ft.Text(msg, color=fg, size=13),
                    bgcolor=bg,
                    duration=ft.Duration(seconds=3),
                )
            )
        except Exception:
            pass

    async def start(self):
        self.page.title = "TitleDownloader"
        self.page.padding = 0
        self.page.spacing = 0
        self._apply_theme_to_page()
        self.page.on_resize = self._on_resize
        self.page.on_app_lifecycle_state_change = self._on_lifecycle
        self.page.on_close = self._on_page_close
        try:
            self.page.services.append(self.pip_service)
        except Exception:
            pass
        try:
            self.page.services.append(self.file_picker)
        except Exception:
            pass
        is_land, _, w, h = self._layout_mode()
        self.filters_open = is_land and w >= 960 and h >= 540
        self.page.add(self._stack)
        self._rebuild_ui()
        self.downloader.start()
        self._dl_poll_task = self.page.run_task(self._downloads_poll_loop)
        self.page.run_task(self._initial_load)

    async def _initial_load(self):
        t0 = time.monotonic()
        cat_task = self._start_catalog_load(reset=True, force_reset_client=False, auto_retry=True)
        try:
            await asyncio.wait_for(asyncio.shield(cat_task), timeout=1.8)
        except Exception:
            pass
        elapsed = time.monotonic() - t0
        if elapsed < 0.55:
            await asyncio.sleep(0.55 - elapsed)
        self._hide_splash()
        try:
            await cat_task
        except Exception:
            pass
        if self.catalog_items:
            try:
                await self.client.warmup()
            except Exception:
                pass

    async def _on_download_completed(self, output_path: str):
        try:
            await self.pip_service.scan_media(output_path)
        except Exception:
            pass
        if self.active_tab == "downloads" and self.dl_subtab == "offline" and not self.in_detail:
            self._rebuild_ui()

    def _hide_splash(self):
        if not self.splash_visible:
            return
        self.splash_visible = False
        self._splash_layer.opacity = 0.0
        self._splash_layer.visible = False
        try:
            self.page.update()
        except Exception:
            pass
        if self._pending_posters:
            gen = self._ui_gen
            batch = list(self._pending_posters)
            self._pending_posters = []
            for holder, ckey, urls in batch:
                self.page.run_task(self._resolve_card_poster, holder, ckey, urls, gen)

    def _on_lifecycle(self, e):
        st = getattr(e, "state", None) or getattr(e, "data", None)
        if st in (ft.AppLifecycleState.PAUSE, ft.AppLifecycleState.HIDE, ft.AppLifecycleState.INACTIVE, ft.AppLifecycleState.DETACH, "pause", "hide", "inactive", "detach"):
            if self.current_card and self.current_ep:
                self._save_current_history()
            if st in (ft.AppLifecycleState.PAUSE, ft.AppLifecycleState.HIDE, "pause", "hide") and self.video_control is not None and not self.in_pip:
                self.page.run_task(self._maybe_pause_on_background)

    async def _maybe_pause_on_background(self):
        await asyncio.sleep(0.25)
        if self.in_pip or self.video_control is None:
            return
        if await self.pip_service.is_in_pip():
            return
        try:
            await self.video_control.pause()
        except Exception:
            pass

    async def _on_page_close(self, e=None):
        self.alive = False
        await self._cleanup_player(save_progress=True)
        await self.downloader.stop()
        await self.client.close()

    def _catalog_grid_metrics(self, is_land: bool, w: float) -> tuple:
        if not is_land:
            avail_w = max(240.0, w - 20.0)
        elif w >= 900:
            avail_w = max(400.0, w - 244.0)
        elif w >= 680:
            avail_w = max(320.0, w - 202.0)
        else:
            avail_w = max(280.0, w - 96.0)
        if avail_w < 460:
            max_ext = 200.0
            ratio = 0.58
        elif avail_w < 720:
            max_ext = 190.0
            ratio = 0.60
        else:
            max_ext = 190.0
            ratio = 0.61
        cols = max(2, int(math.ceil(avail_w / (max_ext + 10.0))))
        return cols, ratio

    def _layout_bucket(self, is_land: bool, bucket: str, w: float, h: float) -> tuple:
        cols, _ = self._catalog_grid_metrics(is_land, w)
        return (is_land, bucket, cols, int(w // 80), int(h // 80))

    def _catalog_item_key(self, item: dict):
        return item.get("group_key") if self.group_results else item.get("flat_key", item.get("kodik_id"))

    def _visible_catalog_count(self, cols: int, allow_zero: bool = False) -> int:
        total = len(self.catalog_pool)
        if not total:
            return 0
        if self.catalog_is_search or (not self.next_page) or cols <= 1:
            return total
        aligned = (total // cols) * cols
        if aligned == 0 and not allow_zero:
            return total
        return aligned

    def _format_catalog_status(self) -> str:
        vis = len(self.catalog_items)
        if self.catalog_is_search:
            return f"Найдено: {vis}"
        tot = self.catalog_total or vis
        return f"Показано {vis} (всего ~{tot})"

    def _on_resize(self, e):
        if self.in_fullscreen or self.in_pip or time.monotonic() < self._suppress_resize_until:
            return
        is_land, bucket, w, h = self._layout_mode()
        cur_bucket = self._layout_bucket(is_land, bucket, w, h)
        if cur_bucket != self._last_layout_bucket:
            prev_land = self._last_layout_bucket[0] if self._last_layout_bucket else is_land
            if prev_land and not is_land:
                self.filters_open = False
            if self.in_detail and self._detail_refs and not self.detail_loading:
                self._sync_detail_layout()
                return
            self._last_layout_bucket = cur_bucket
            self._rebuild_ui()

    async def _downloads_poll_loop(self):
        while self.alive:
            try:
                active = self.downloader.active_count()
                self._update_dl_badges(active)
                if self.active_tab == "downloads" and self.dl_subtab == "queue" and not self.in_detail and self._dl_list_holder is not None:
                    self._sync_downloads_ui()
                await asyncio.sleep(1.0 if (active > 0 or (self.active_tab == "downloads" and self.dl_subtab == "queue")) else 4.0)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(2.0)

    def _update_dl_badges(self, active: int):
        changed = False
        for ctl in list(self._dl_badge_texts):
            want_vis = active > 0
            want_txt = str(active)
            if ctl.visible != want_vis or (isinstance(ctl.content, ft.Text) and ctl.content.value != want_txt):
                ctl.visible = want_vis
                if isinstance(ctl.content, ft.Text):
                    ctl.content.value = want_txt
                changed = True
        if changed:
            try:
                self.page.update()
            except Exception:
                pass

    def _select_tab(self, tab_id: str):
        if self.in_detail:
            self.page.run_task(self._exit_detail_and_switch, tab_id)
            return
        if self.active_tab == tab_id:
            return
        self.active_tab = tab_id
        self._rebuild_ui()

    async def _exit_detail_and_switch(self, tab_id: str):
        await self._cleanup_player(save_progress=True)
        self.in_detail = False
        self.current_card = None
        self.active_tab = tab_id
        self._rebuild_ui()

    async def _go_back_from_detail(self, e=None):
        await self._cleanup_player(save_progress=True)
        self.in_detail = False
        self.current_card = None
        self.active_tab = self.prev_tab
        self._rebuild_ui()

    def _rebuild_ui(self):
        is_land, bucket, w, h = self._layout_mode()
        self._last_layout_bucket = self._layout_bucket(is_land, bucket, w, h)
        self._ui_gen += 1
        self._dl_badge_texts.clear()
        self._pending_posters = []
        self._dl_list_holder = None
        self._dl_listview = None
        self._dl_card_refs = {}
        self._dl_rendered_ids = []
        self._cat_grid = None
        self._cat_status_txt = None
        self._cat_more_box = None
        self._cat_more_btn = None
        self._detail_refs = {}
        self._sidebar_ref = None
        self._safe_area_ref = None

        if self.in_detail and self.current_card:
            main_body = self._build_detail_view(is_land, bucket, w, h)
        elif self.active_tab == "catalog":
            main_body = self._build_catalog_view(is_land, bucket, w, h)
        elif self.active_tab == "downloads":
            main_body = self._build_downloads_view(is_land, w)
        elif self.active_tab == "history":
            main_body = self._build_history_view(is_land, w)
        elif self.active_tab == "bookmarks":
            main_body = self._build_bookmarks_view(is_land, w)
        elif self.active_tab == "transfer":
            main_body = self._build_transfer_view(is_land, w)
        else:
            main_body = self._build_settings_view(is_land, w)

        land_w = max(w, h)
        sb_bucket = bucket if is_land else ("wide" if land_w >= 900 else ("medium" if land_w >= 680 else "rail"))
        sidebar = self._build_sidebar(sb_bucket)
        sidebar.visible = is_land and (not self.in_pip)
        self._sidebar_ref = sidebar

        active_dl = self.downloader.active_count()
        tab_keys = [x[0] for x in NAV_ITEMS]
        sel_idx = tab_keys.index(self.active_tab) if self.active_tab in tab_keys else 0
        destinations = []
        for key, label, ico, sel_ico in NAV_ITEMS:
            badge = str(active_dl) if key == "downloads" and active_dl > 0 else None
            destinations.append(
                ft.NavigationBarDestination(
                    icon=ico,
                    selected_icon=sel_ico,
                    label=label,
                    badge=badge,
                )
            )
        self.page.navigation_bar = ft.NavigationBar(
            selected_index=sel_idx,
            bgcolor=BG_ELEV,
            indicator_color=ACCENT_SOFT,
            height=62,
            label_padding=ft.Padding.symmetric(horizontal=0),
            visible=(not is_land) and (not self.in_pip),
            destinations=destinations,
            on_change=lambda e: self._select_tab(NAV_ITEMS[e.control.selected_index][0]),
        )

        shell = ft.Row(
            expand=True,
            spacing=0,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[
                sidebar,
                ft.Container(
                    expand=True,
                    bgcolor=BG,
                    content=main_body,
                ),
            ],
        )
        safe_area = ft.SafeArea(
            expand=True,
            avoid_intrusions_bottom=is_land,
            content=shell,
        )
        self._safe_area_ref = safe_area
        self._root_holder.bgcolor = BG
        self._root_holder.content = safe_area

        try:
            self.page.update()
        except Exception:
            pass
        if self._pending_posters:
            gen = self._ui_gen
            batch = list(self._pending_posters)
            self._pending_posters = []
            for holder, ckey, urls in batch:
                self.page.run_task(self._resolve_card_poster, holder, ckey, urls, gen)

    def _build_sidebar(self, bucket: str) -> ft.Container:
        compact_rail = bucket == "rail"
        width = 68 if compact_rail else (174 if bucket == "medium" else 216)
        active_dl = self.downloader.active_count()

        if compact_rail:
            brand = ft.Container(
                padding=ft.Padding.only(top=8, bottom=12),
                alignment=ft.Alignment.CENTER,
                content=ft.Image(src="logo.png", width=36, height=36, border_radius=10, fit=ft.BoxFit.COVER),
            )
        else:
            brand = ft.Container(
                padding=ft.Padding.only(left=8, right=8, top=6, bottom=14),
                border=ft.Border.only(bottom=ft.BorderSide(1, BORDER)),
                margin=ft.Margin.only(bottom=10),
                content=ft.Row(
                    spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Image(src="logo.png", width=36, height=36, border_radius=10, fit=ft.BoxFit.COVER),
                        ft.Column(
                            spacing=1,
                            expand=True,
                            controls=[
                                ft.Text("TitleDownloader", size=14, weight=ft.FontWeight.W_700, color=TEXT, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                ft.Text("HD · MP4", size=10, color=TEXT_DIM),
                            ],
                        ),
                    ],
                ),
            )

        nav_controls = []
        for key, label, ico, sel_ico in NAV_ITEMS:
            is_act = (self.active_tab == key) and not self.in_detail
            badge_ctl = ft.Container(
                bgcolor=ACCENT,
                border_radius=10,
                padding=ft.Padding.symmetric(horizontal=6, vertical=1),
                visible=(key == "downloads" and active_dl > 0),
                content=ft.Text(str(active_dl), size=10, weight=ft.FontWeight.W_700, color="#ffffff"),
            )
            if key == "downloads":
                self._dl_badge_texts.append(badge_ctl)

            if compact_rail:
                item_content = ft.Column(
                    spacing=2,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Icon(sel_ico if is_act else ico, size=20, color=ACCENT_TEXT if is_act else TEXT_DIM),
                        badge_ctl if key == "downloads" else ft.Container(height=0),
                    ],
                )
            else:
                row_items = [
                    ft.Icon(sel_ico if is_act else ico, size=18, color=ACCENT_TEXT if is_act else TEXT_DIM),
                    ft.Text(label, size=13, weight=ft.FontWeight.W_600 if is_act else ft.FontWeight.W_500, color=ACCENT_TEXT if is_act else TEXT_DIM, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ]
                if key == "downloads":
                    row_items.append(badge_ctl)
                item_content = ft.Row(spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=row_items)

            nav_controls.append(
                ft.Container(
                    bgcolor=ACCENT_SOFT if is_act else "transparent",
                    border_radius=10,
                    padding=ft.Padding.symmetric(horizontal=10 if not compact_rail else 6, vertical=10),
                    tooltip=label if compact_rail else None,
                    ink=True,
                    on_click=lambda e, k=key: self._select_tab(k),
                    content=item_content,
                )
            )

        return ft.Container(
            width=width,
            bgcolor=BG_ELEV,
            border=ft.Border.only(right=ft.BorderSide(1, BORDER)),
            padding=ft.Padding.symmetric(horizontal=8 if compact_rail else 10, vertical=10),
            content=ft.Column(
                expand=True,
                spacing=4,
                controls=[
                    brand,
                    ft.Column(expand=True, spacing=4, scroll=ft.ScrollMode.AUTO, controls=nav_controls),
                ],
            ),
        )

    def _build_catalog_view(self, is_land: bool, bucket: str, w: float, h: float) -> ft.Control:
        pad = 14 if is_land else 10
        self._search_field = ft.TextField(
            value=self.query,
            hint_text=SEARCH_HINTS.get(self.search_mode, SEARCH_HINTS["title"]),
            dense=True,
            height=42,
            bgcolor=BG_ELEV,
            border=INPUT_BORDER,
            text_size=13,
            content_padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            expand=True,
            on_change=lambda e: setattr(self, "query", e.control.value or ""),
            on_submit=lambda e: self._start_catalog_load(reset=True),
        )

        top_rows = []
        if not is_land:
            top_rows.append(
                ft.Row(
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Image(src="logo.png", width=28, height=28, border_radius=8, fit=ft.BoxFit.COVER),
                        ft.Text("TitleDownloader", size=17, weight=ft.FontWeight.W_800, color=TEXT, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                )
            )

        search_row = ft.Row(
            spacing=6,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                self._search_field,
                ft.IconButton(
                    icon=ft.Icons.SEARCH,
                    bgcolor=ACCENT,
                    icon_color="#ffffff",
                    tooltip="Поиск",
                    on_click=lambda e: self._start_catalog_load(reset=True),
                ),
                ft.IconButton(
                    icon=ft.Icons.TUNE,
                    bgcolor=ACCENT_SOFT if self.filters_open else BG_ELEV,
                    icon_color=ACCENT_TEXT if self.filters_open else TEXT_DIM,
                    tooltip="Фильтры",
                    on_click=self._toggle_filters,
                ),
            ],
        )
        top_rows.append(search_row)

        if self.filters_open:
            dd_w = 166 if is_land else min(172, max(136, int((w - 44) / 2)))
            filters_wrap = ft.Container(
                bgcolor=BG_ELEV,
                border=ft.Border.all(1, BORDER),
                border_radius=10,
                padding=ft.Padding.all(8),
                content=ft.Row(
                    wrap=True,
                    spacing=8,
                    run_spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Dropdown(
                            label="Режим",
                            value=self.search_mode,
                            options=[ft.DropdownOption(key=k, text=v) for k, v in SEARCH_MODES],
                            dense=True,
                            width=dd_w,
                            bgcolor=BG,
                            fill_color=BG,
                            filled=True,
                            text_size=12,
                            on_select=self._on_mode_change,
                        ),
                        ft.Dropdown(
                            label="Категория",
                            value=self.filter_types,
                            options=[ft.DropdownOption(key=k, text=v) for k, v in TYPE_OPTIONS],
                            dense=True,
                            width=dd_w,
                            bgcolor=BG,
                            fill_color=BG,
                            filled=True,
                            text_size=12,
                            on_select=self._on_type_change,
                        ),
                        ft.Dropdown(
                            label="Сортировка",
                            value=self.filter_sort,
                            options=[ft.DropdownOption(key=k, text=v) for k, v in SORT_OPTIONS],
                            dense=True,
                            width=dd_w,
                            bgcolor=BG,
                            fill_color=BG,
                            filled=True,
                            text_size=12,
                            on_select=self._on_sort_change,
                        ),
                        ft.Dropdown(
                            label="Перевод",
                            value=self.filter_tr_type,
                            options=[ft.DropdownOption(key=k, text=v) for k, v in TR_TYPE_OPTIONS],
                            dense=True,
                            width=dd_w,
                            bgcolor=BG,
                            fill_color=BG,
                            filled=True,
                            text_size=12,
                            on_select=self._on_tr_type_change,
                        ),
                        ft.Switch(
                            label="Группировать",
                            value=self.group_results,
                            active_color=ACCENT,
                            on_change=self._on_group_change,
                        ),
                        ft.OutlinedButton(
                            "Сброс",
                            icon=ft.Icons.REFRESH,
                            on_click=self._reset_filters,
                        ),
                    ],
                ),
            )
            top_rows.append(filters_wrap)

        cols, _ = self._catalog_grid_metrics(is_land, w)
        if self.catalog_pool:
            vis_cnt = self._visible_catalog_count(cols, allow_zero=False)
            self.catalog_items = self.catalog_pool[:vis_cnt]
            if not self.catalog_loading and not self.catalog_status.startswith("Ошибка"):
                self.catalog_status = self._format_catalog_status()
            if (
                not self.catalog_is_search
                and self.next_page
                and not self.catalog_loading
                and self._visible_catalog_count(cols, allow_zero=True) == 0
            ):
                self._start_catalog_load(reset=False)

        self._cat_status_txt = ft.Text(
            self.catalog_status,
            size=11 if not is_land else 12,
            color=TEXT_DIM,
            expand=True,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        top_rows.append(
            ft.Row(
                spacing=8,
                controls=[self._cat_status_txt],
            )
        )

        if self.catalog_loading and not self.catalog_items:
            body_area = ft.Container(
                expand=True,
                alignment=ft.Alignment.CENTER,
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=10,
                    controls=[
                        ft.Image(src="rem_card.gif", width=110, height=110, fit=ft.BoxFit.CONTAIN, gapless_playback=True),
                        ft.Text("Загрузка тайтлов...", size=13, color=TEXT_DIM),
                    ],
                ),
            )
        elif not self.catalog_items:
            off_groups = scan_offline_library(self.storage)
            off_total = sum(g["count"] for g in off_groups)
            empty_btns = [
                ft.Button(
                    "Обновить каталог",
                    icon=ft.Icons.REFRESH,
                    bgcolor=ACCENT,
                    color="#ffffff",
                    on_click=lambda e: self._start_catalog_load(reset=True, force_reset_client=True),
                ),
            ]
            if off_total > 0:
                empty_btns.append(
                    ft.Button(
                        f"Смотреть офлайн ({off_total})",
                        icon=ft.Icons.OFFLINE_PIN,
                        bgcolor=GREEN,
                        color=GREEN_BTN_FG,
                        on_click=self._open_offline_tab,
                    )
                )
            err_hint = self.catalog_status if self.catalog_status.startswith("Ошибка") else "Проверьте подключение к интернету или фильтры"
            body_area = ft.Container(
                expand=True,
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.symmetric(horizontal=16),
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=10,
                    controls=[
                        ft.Icon(ft.Icons.CLOUD_OFF if self.catalog_status.startswith("Ошибка") else ft.Icons.SEARCH_OFF, size=44, color=TEXT_DIM),
                        ft.Text("Каталог недоступен" if self.catalog_status.startswith("Ошибка") else "Ничего не найдено", size=15, weight=ft.FontWeight.W_600, color=TEXT),
                        ft.Text(err_hint, size=12, color=TEXT_DIM, text_align=ft.TextAlign.CENTER, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Row(wrap=True, alignment=ft.MainAxisAlignment.CENTER, spacing=8, run_spacing=8, controls=empty_btns),
                    ],
                ),
            )
        else:
            self._cat_grid = self._build_poster_grid(self.catalog_items, is_land, w)
            body_area = self._cat_grid

        self._cat_more_btn = ft.Button(
            "Загрузка..." if self.catalog_loading else "Загрузить ещё",
            icon=ft.Icons.EXPAND_MORE,
            bgcolor=BG_CARD,
            color=TEXT,
            disabled=self.catalog_loading,
            on_click=lambda e: self._start_catalog_load(reset=False),
        )
        self._cat_more_box = ft.Container(
            padding=ft.Padding.only(top=6),
            alignment=ft.Alignment.CENTER,
            visible=bool(self.next_page and self.catalog_items),
            content=self._cat_more_btn,
        )

        controls = [
            ft.Column(spacing=8, controls=top_rows),
            body_area,
            self._cat_more_box,
        ]

        return ft.Container(
            expand=True,
            padding=ft.Padding.all(pad),
            content=ft.Column(expand=True, spacing=8, controls=controls),
        )

    def _build_poster_grid(self, items: list, is_land: bool, w: float) -> ft.GridView:
        cols, ratio = self._catalog_grid_metrics(is_land, w)
        hist_map = {_card_key(h): h for h in self.storage.get_history()}
        cards = [self._build_poster_card(it, hist_map.get(_card_key(it))) for it in items]
        return ft.GridView(
            key="catalog_grid",
            expand=True,
            runs_count=cols,
            child_aspect_ratio=ratio,
            spacing=10,
            run_spacing=10,
            controls=cards,
        )

    def _poster_candidates(self, card: dict) -> list:
        out = []
        p = card.get("poster") or ""
        if p:
            out.append(p)
        for u in card.get("posters") or []:
            if u and u not in out:
                out.append(u)
        return out

    def _make_fallback_art(self) -> ft.Container:
        return ft.Container(
            bgcolor=BG_ELEV,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=6,
                controls=[
                    ft.Image(src="logo.png", width=44, height=44, border_radius=10, fit=ft.BoxFit.COVER, opacity=0.75),
                    ft.Text("TitleDownloader", size=10, color=TEXT_DIM),
                ],
            ),
        )

    async def _resolve_card_poster(self, holder: ft.Container, cache_key: str, urls: list, gen: int):
        path = await self.poster_cache.fetch_poster(cache_key, urls)
        if gen != self._ui_gen or not self.alive:
            return
        if path:
            holder.content = ft.Image(
                src=path,
                fit=ft.BoxFit.COVER,
                cache_width=320,
                gapless_playback=True,
                error_content=self._make_fallback_art(),
            )
        else:
            holder.content = self._make_fallback_art()
        for _ in range(5):
            if gen != self._ui_gen or not self.alive:
                return
            try:
                holder.update()
                return
            except Exception:
                await asyncio.sleep(0.08)

    def _build_poster_card(self, card: dict, hist: dict = None) -> ft.Container:
        rating = card.get("rating_shiki") or card.get("rating_kp") or card.get("rating_imdb") or 0
        urls = self._poster_candidates(card)
        eps = card.get("max_episodes") or 0
        tr_cnt = card.get("translations_count") or len(card.get("translations") or [])
        year = card.get("year") or ""
        ckey = _card_key(card) or (urls[0] if urls else "")
        cached_path = self.poster_cache.get_cached(ckey) if urls else ""

        if cached_path:
            img_inner = ft.Image(
                src=cached_path,
                fit=ft.BoxFit.COVER,
                cache_width=320,
                gapless_playback=True,
                error_content=self._make_fallback_art(),
            )
        elif urls:
            img_inner = ft.Container(
                bgcolor=BG_ELEV,
                alignment=ft.Alignment.CENTER,
                content=ft.Image(
                    src="rem_card.gif",
                    width=88,
                    height=88,
                    fit=ft.BoxFit.CONTAIN,
                    gapless_playback=True,
                ),
            )
        else:
            img_inner = self._make_fallback_art()

        img_holder = ft.Container(bgcolor=BG_ELEV, content=img_inner)
        if urls and not cached_path:
            self._pending_posters.append((img_holder, ckey, urls))

        stack_items = [img_holder]
        if rating:
            stack_items.append(
                ft.Container(
                    left=6,
                    top=6,
                    bgcolor="#cc0b0e17",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                    content=ft.Text(f"★ {float(rating):.1f}", size=10, weight=ft.FontWeight.W_700, color="#fbbf24"),
                )
            )
        if eps:
            stack_items.append(
                ft.Container(
                    right=6,
                    top=6,
                    bgcolor="#cc0b0e17",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                    content=ft.Text(f"{eps} сер.", size=10, weight=ft.FontWeight.W_600, color="#eef2ff"),
                )
            )
        if hist and hist.get("episode"):
            ep_lbl = f"E{hist['episode']}" if not hist.get("season") else f"S{hist['season']}E{hist['episode']}"
            stack_items.append(
                ft.Container(
                    left=6,
                    bottom=6,
                    bgcolor="#dd16a34a",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                    content=ft.Text(ep_lbl, size=10, weight=ft.FontWeight.W_700, color="#ffffff"),
                )
            )

        sub_parts = []
        if year:
            sub_parts.append(str(year))
        if tr_cnt:
            sub_parts.append(f"{tr_cnt} озв.")
        if card.get("quality"):
            sub_parts.append(card["quality"])

        return ft.Container(
            bgcolor=BG_CARD,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            ink=True,
            on_click=lambda e, c=card: self.page.run_task(self._open_detail, c, None),
            content=ft.Column(
                spacing=0,
                expand=True,
                controls=[
                    ft.Container(
                        expand=True,
                        bgcolor=BG_ELEV,
                        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                        content=ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=stack_items),
                    ),
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=8, vertical=6),
                        content=ft.Column(
                            spacing=2,
                            controls=[
                                ft.Text(
                                    card.get("title") or "Без названия",
                                    size=12,
                                    weight=ft.FontWeight.W_600,
                                    color=TEXT,
                                    max_lines=2,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                ft.Text(
                                    " · ".join(sub_parts) if sub_parts else "Тайтл",
                                    size=10,
                                    color=TEXT_DIM,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                            ],
                        ),
                    ),
                ],
            ),
        )

    def _toggle_filters(self, e):
        self.filters_open = not self.filters_open
        self._rebuild_ui()

    def _on_mode_change(self, e):
        self.search_mode = e.control.value or "title"
        if self._search_field:
            self._search_field.hint_text = SEARCH_HINTS.get(self.search_mode, SEARCH_HINTS["title"])
        self.page.update()

    def _open_offline_tab(self, e=None):
        self.dl_subtab = "offline"
        if self.in_detail:
            self.page.run_task(self._exit_detail_and_switch, "downloads")
            return
        self.active_tab = "downloads"
        self._rebuild_ui()

    def _on_type_change(self, e):
        self.filter_types = e.control.value if e.control.value is not None else "anime-serial,anime"
        self._start_catalog_load(reset=True)

    def _on_sort_change(self, e):
        self.filter_sort = e.control.value or "updated_at"
        self._start_catalog_load(reset=True)

    def _on_tr_type_change(self, e):
        self.filter_tr_type = e.control.value or ""
        self._start_catalog_load(reset=True)

    def _on_group_change(self, e):
        self.group_results = bool(e.control.value)
        self.storage.update_settings({"group_results": self.group_results})
        self._start_catalog_load(reset=True)

    def _reset_filters(self, e):
        self.query = ""
        self.search_mode = "title"
        self.filter_types = "anime-serial,anime"
        self.filter_sort = "updated_at"
        self.filter_tr_type = ""
        self._start_catalog_load(reset=True, force_reset_client=True)

    def _start_catalog_load(self, reset: bool = True, force_reset_client: bool = False, auto_retry: bool = False):
        self._catalog_seq += 1
        seq = self._catalog_seq
        prev = self._catalog_task
        if prev is not None and not prev.done():
            prev.cancel()
        task = self.page.run_task(self._load_catalog, reset, force_reset_client, auto_retry, seq)
        self._catalog_task = task
        return task

    async def _fetch_catalog_page(self, reset: bool) -> dict:
        q = self._active_query if self.catalog_is_search else ""
        if q:
            sort_val = "imdb_rating" if self.filter_sort == "updated_at" else self.filter_sort
            return await self.client.search(
                query=q,
                mode=self.search_mode,
                types=self.filter_types if self.search_mode == "title" else "",
                translation_type=self.filter_tr_type,
                sort=sort_val,
                limit=48,
                next_page="" if reset else self.next_page,
                group=self.group_results,
            )
        return await self.client.catalog(
            types=self.filter_types,
            sort=self.filter_sort,
            translation_type=self.filter_tr_type,
            limit=36,
            next_page="" if reset else self.next_page,
            group=self.group_results,
        )

    async def _load_catalog(self, reset: bool = True, force_reset_client: bool = False, auto_retry: bool = False, seq: int = 0):
        if seq == 0:
            self._catalog_seq += 1
            seq = self._catalog_seq
        self.catalog_loading = True
        added_items = []
        is_land_pre, _, w_pre, _ = self._layout_mode()
        cols_now, _ = self._catalog_grid_metrics(is_land_pre, w_pre)
        prev_vis = 0 if reset else len(self.catalog_items)
        in_place = (
            (not reset)
            and self.active_tab == "catalog"
            and not self.in_detail
            and self._cat_grid is not None
            and getattr(self._cat_grid, "runs_count", None) == cols_now
            and len(self._cat_grid.controls) == prev_vis
        )
        if reset:
            q = self.query.strip()
            self._active_query = q
            self.catalog_is_search = bool(q)
            self.next_page = ""
            self.catalog_pool = []
            self.catalog_items = []
            self.catalog_total = 0
            self.catalog_status = "Поиск..." if self.catalog_is_search else "Загрузка каталога..."
            if self.active_tab == "catalog" and not self.in_detail:
                self._rebuild_ui()
        elif in_place:
            if self._cat_more_btn is not None:
                self._cat_more_btn.content = "Загрузка..."
                self._cat_more_btn.disabled = True
                try:
                    self._cat_more_btn.update()
                except Exception:
                    pass
        elif self.active_tab == "catalog" and not self.in_detail:
            self._rebuild_ui()

        try:
            if force_reset_client:
                await self.client.reset_client()
            try:
                data = await asyncio.wait_for(self._fetch_catalog_page(reset), timeout=11.0)
            except asyncio.CancelledError:
                raise
            except Exception:
                if not auto_retry or seq != self._catalog_seq:
                    raise
                await self.client.reset_client()
                await asyncio.sleep(0.55)
                if seq != self._catalog_seq:
                    return
                data = await asyncio.wait_for(self._fetch_catalog_page(reset), timeout=9.0)

            if seq != self._catalog_seq:
                return
            seen = {self._catalog_item_key(x) for x in self.catalog_pool}
            for it in data.get("items") or []:
                k = self._catalog_item_key(it)
                if k not in seen:
                    self.catalog_pool.append(it)
                    seen.add(k)
            self.next_page = data.get("next_page") or ""
            self.catalog_total = data.get("total", len(self.catalog_pool))

            is_land_now, _, w_now, _ = self._layout_mode()
            cols_now, _ = self._catalog_grid_metrics(is_land_now, w_now)
            extra = 0
            while (not self.catalog_is_search) and self.next_page and extra < 3:
                if self._visible_catalog_count(cols_now, allow_zero=True) > prev_vis:
                    break
                extra += 1
                more_data = await asyncio.wait_for(self._fetch_catalog_page(False), timeout=9.0)
                if seq != self._catalog_seq:
                    return
                for it in more_data.get("items") or []:
                    k = self._catalog_item_key(it)
                    if k not in seen:
                        self.catalog_pool.append(it)
                        seen.add(k)
                self.next_page = more_data.get("next_page") or ""
                if more_data.get("total"):
                    self.catalog_total = more_data["total"]
                is_land_now, _, w_now, _ = self._layout_mode()
                cols_now, _ = self._catalog_grid_metrics(is_land_now, w_now)

            vis_cnt = self._visible_catalog_count(cols_now, allow_zero=False)
            if reset:
                self.catalog_items = self.catalog_pool[:vis_cnt]
            else:
                added_items = self.catalog_pool[prev_vis:vis_cnt]
                self.catalog_items = self.catalog_pool[:vis_cnt]
            self.catalog_status = self._format_catalog_status()
        except asyncio.CancelledError:
            return
        except asyncio.TimeoutError:
            if seq != self._catalog_seq:
                return
            self.catalog_status = "Ошибка: сервер каталога не ответил вовремя"
            self._toast("Сервер каталога не ответил. Нажмите «Обновить каталог» или перейдите в офлайн.", "#7f1d1d")
        except Exception as e:
            if seq != self._catalog_seq:
                return
            self.catalog_status = f"Ошибка: {e}"
            self._toast(str(e), "#7f1d1d")
        finally:
            if seq == self._catalog_seq:
                self.catalog_loading = False
                if self.active_tab == "catalog" and not self.in_detail:
                    can_in_place = (
                        (not reset)
                        and self._cat_grid is not None
                        and getattr(self._cat_grid, "runs_count", None) == cols_now
                        and len(self._cat_grid.controls) == prev_vis
                    )
                    if can_in_place:
                        if added_items:
                            hist_map = {_card_key(h): h for h in self.storage.get_history()}
                            self._pending_posters = []
                            new_cards = [self._build_poster_card(it, hist_map.get(_card_key(it))) for it in added_items]
                            self._cat_grid.controls.extend(new_cards)
                            batch = list(self._pending_posters)
                            self._pending_posters = []
                        else:
                            batch = []
                        if self._cat_status_txt is not None:
                            self._cat_status_txt.value = self.catalog_status
                        if self._cat_more_btn is not None:
                            self._cat_more_btn.content = "Загрузить ещё"
                            self._cat_more_btn.disabled = False
                        if self._cat_more_box is not None:
                            self._cat_more_box.visible = bool(self.next_page and self.catalog_items)
                        try:
                            self.page.update()
                        except Exception:
                            pass
                        if batch:
                            gen = self._ui_gen
                            for holder, ckey, urls in batch:
                                self.page.run_task(self._resolve_card_poster, holder, ckey, urls, gen)
                    else:
                        self._rebuild_ui()

    def _find_history_for_card(self, card: dict):
        if not card:
            return None
        ck = _card_key(card)
        for h in self.storage.get_history():
            if _card_key(h) == ck:
                return h
            if card.get("shikimori_id") and h.get("shikimori_id") == card.get("shikimori_id"):
                return h
            if card.get("kinopoisk_id") and h.get("kinopoisk_id") == card.get("kinopoisk_id"):
                return h
            if card.get("imdb_id") and h.get("imdb_id") == card.get("imdb_id"):
                return h
        return None

    def _saved_ep_time(self, card: dict, season: int, episode: int) -> int:
        h = self._find_history_for_card(card)
        if not h:
            return 0
        t = 0
        dur = 0
        prog = h.get("episodes_progress")
        key = f"{int(season or 0)}:{int(episode or 1)}"
        if isinstance(prog, dict) and key in prog:
            rec = prog[key] or {}
            t = int(rec.get("time") or 0)
            dur = int(rec.get("duration") or 0)
        elif int(h.get("season") or 0) == int(season or 0) and int(h.get("episode") or 1) == int(episode or 1):
            t = int(h.get("time") or 0)
            dur = int(h.get("duration") or 0)
        if t <= 5:
            return 0
        if dur > 30 and t >= max(dur - 30, int(dur * 0.96)):
            return 0
        return t

    def _current_tr(self):
        if not self.current_card:
            return None
        trs = self.current_card.get("translations") or []
        if not trs:
            return None
        idx = min(max(self.current_tr_idx, 0), len(trs) - 1)
        return trs[idx]

    def _current_season(self):
        tr = self._current_tr()
        if not tr:
            return None
        seasons = tr.get("seasons") or []
        if not seasons:
            return None
        idx = min(max(self.current_season_idx, 0), len(seasons) - 1)
        return seasons[idx]

    async def _open_detail(self, card: dict, resume_opts: dict = None):
        await self._cleanup_player(save_progress=True)
        self.prev_tab = self.active_tab
        self.in_detail = True
        self.current_card = dict(card)
        self.current_tr_idx = 0
        self.current_season_idx = 0
        self.current_ep = None
        self.current_qualities = []
        self.current_quality = ""
        self.current_stream_url = ""
        self.pending_seek_sec = 0
        self.select_mode = False
        self.selected_eps.clear()
        self.show_all_translations = False
        self.player_loading = False
        self.player_error = ""
        self.player_info_text = ""
        self.detail_load_seq += 1
        my_seq = self.detail_load_seq

        saved_hist = self._find_history_for_card(self.current_card)
        pref_kodik_id = (resume_opts or {}).get("kodik_id") or (saved_hist or {}).get("kodik_id") or ""
        pref_tr_id = (resume_opts or {}).get("translation_id") or (saved_hist or {}).get("translation_id") or 0

        needs_load = not self.current_card.get("translations_loaded") or not (
            (self.current_card.get("translations") or [{}])[0].get("seasons")
            if self.current_card.get("is_serial")
            else True
        )
        self.detail_loading = bool(needs_load and self.current_card.get("type") != "direct")
        self._rebuild_ui()

        if self.detail_loading:
            try:
                res = await self.client.get_all_translations(
                    shikimori_id=self.current_card.get("shikimori_id", ""),
                    kinopoisk_id=self.current_card.get("kinopoisk_id", ""),
                    imdb_id=self.current_card.get("imdb_id", ""),
                    mdl_id=self.current_card.get("mdl_id", ""),
                    title=self.current_card.get("title", ""),
                    year=int(self.current_card.get("year") or 0),
                )
                if my_seq != self.detail_load_seq or not self.in_detail:
                    return
                if res.get("card"):
                    merged = dict(self.current_card)
                    merged.update(res["card"])
                    if not merged.get("poster") and card.get("poster"):
                        merged["poster"] = card["poster"]
                    self.current_card = merged
            except Exception as e:
                self._toast(f"Не удалось загрузить все озвучки: {e}", "#7f1d1d")
            finally:
                if my_seq == self.detail_load_seq:
                    self.detail_loading = False

        if my_seq != self.detail_load_seq or not self.in_detail:
            return

        trs = self.current_card.get("translations") or []
        if pref_kodik_id or pref_tr_id:
            for idx, tr in enumerate(trs):
                if (pref_kodik_id and tr.get("kodik_id") == pref_kodik_id) or (pref_tr_id and tr.get("translation_id") == pref_tr_id):
                    self.current_tr_idx = idx
                    break

        tr = self._current_tr()
        if tr:
            seasons = tr.get("seasons") or []
            if seasons:
                target_s = (resume_opts or {}).get("season") or (saved_hist or {}).get("season") or 0
                if target_s:
                    for i, s in enumerate(seasons):
                        if s["season"] == target_s:
                            self.current_season_idx = i
                            break
                cur_s = self._current_season()
                if cur_s and cur_s["episodes"]:
                    eps = cur_s["episodes"]
                    self.range_from_val = str(eps[0]["episode"])
                    self.range_to_val = str(eps[-1]["episode"])
                    target_ep_num = (resume_opts or {}).get("episode") or (saved_hist or {}).get("episode") or eps[0]["episode"]
                    pref_ep = next((x for x in eps if x["episode"] == int(target_ep_num)), eps[0])
                    self.client.prefetch_video(pref_ep["url"])
            elif tr.get("link"):
                self.client.prefetch_video(tr["link"])

        self._rebuild_ui()

        if resume_opts:
            tr = self._current_tr()
            if tr:
                seasons = tr.get("seasons") or []
                if seasons:
                    cur_s = self._current_season()
                    eps = cur_s["episodes"] if cur_s else []
                    target_ep_num = resume_opts.get("episode") or 1
                    ep = next((x for x in eps if x["episode"] == target_ep_num), eps[0] if eps else None)
                    if ep:
                        seek = int(resume_opts.get("time") or self._saved_ep_time(self.current_card, cur_s["season"], ep["episode"]))
                        await self._play_episode(cur_s["season"], ep["episode"], ep["url"], seek)
                elif tr.get("link"):
                    seek = int(resume_opts.get("time") or self._saved_ep_time(self.current_card, 0, 1))
                    await self._play_episode(0, 1, tr["link"], seek)

    def _build_detail_view(self, is_land: bool, bucket: str, w: float, h: float) -> ft.Control:
        card = self.current_card
        tr = self._current_tr()
        season = self._current_season()
        is_offline = bool(card.get("is_offline"))
        bookmarked = False if is_offline else self.storage.is_bookmarked(card)
        pad = 12 if is_land else 10

        header_controls = [
            ft.IconButton(
                icon=ft.Icons.ARROW_BACK,
                icon_color=TEXT,
                tooltip="Назад",
                on_click=lambda e: self.page.run_task(self._go_back_from_detail),
            ),
            ft.Column(
                spacing=1,
                expand=True,
                controls=[
                    ft.Text(card.get("title") or "Тайтл", size=15 if is_land else 14, weight=ft.FontWeight.W_700, color=TEXT, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(
                        card.get("title_orig") or "",
                        size=11,
                        color=TEXT_DIM,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                        visible=bool(card.get("title_orig")),
                    ),
                ],
            ),
        ]
        if is_offline:
            header_controls.append(
                ft.Container(
                    bgcolor=GREEN_SOFT,
                    border=ft.Border.all(1, GREEN),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                    content=ft.Text("Офлайн", size=11, weight=ft.FontWeight.W_600, color=GREEN_TEXT),
                )
            )
        else:
            header_controls.append(
                ft.IconButton(
                    icon=ft.Icons.BOOKMARK if bookmarked else ft.Icons.BOOKMARK_BORDER,
                    icon_color=AMBER if bookmarked else TEXT_DIM,
                    tooltip="В закладки",
                    on_click=self._toggle_bookmark,
                )
            )

        header = ft.Row(
            spacing=6,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            visible=not self.in_pip,
            controls=header_controls,
        )

        if self.detail_loading:
            loading_box = ft.Container(
                expand=True,
                alignment=ft.Alignment.CENTER,
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=12,
                    controls=[
                        ft.Container(
                            width=150,
                            height=150,
                            border_radius=20,
                            border=ft.Border.all(1, BORDER),
                            bgcolor=BG_ELEV,
                            alignment=ft.Alignment.CENTER,
                            content=ft.Image(src="rem_card.gif", width=136, height=136, fit=ft.BoxFit.CONTAIN, gapless_playback=True),
                        ),
                        ft.Text(card.get("title") or "Тайтл", size=16, weight=ft.FontWeight.W_700, color=TEXT, text_align=ft.TextAlign.CENTER, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text("Загрузка озвучек и списка серий...", size=12, color=TEXT_DIM),
                        ft.Container(width=150, content=ft.ProgressBar(color=ACCENT, bgcolor=BG_CARD, border_radius=4)),
                    ],
                ),
            )
            return ft.Container(
                expand=True,
                padding=ft.Padding.all(pad),
                content=ft.Column(expand=True, spacing=8, controls=[header, loading_box]),
            )

        player_box = self._build_player_box(card, tr, season)
        controls_bar_slot = ft.Container(content=self._build_player_toolbar(card, tr, season))
        meta_block = self._build_meta_block(card)
        tr_portrait_slot = ft.Container(
            visible=(not is_land) and (not is_offline),
            content=ft.Container() if is_offline else self._build_translations_section(card, False),
        )
        ep_portrait_slot = ft.Container(
            visible=not is_land,
            content=self._build_episodes_section(card, tr, season, False),
        )
        tr_land_slot = ft.Container(
            visible=not is_offline,
            content=ft.Container() if is_offline else self._build_translations_section(card, True),
        )
        ep_land_slot = ft.Container(
            content=self._build_episodes_section(card, tr, season, True),
        )
        bottom_spacer = ft.Container(height=16, visible=not is_land)

        left_below = ft.Column(
            expand=2 if is_land else 5,
            scroll=ft.ScrollMode.AUTO,
            spacing=10 if is_land else 12,
            visible=not self.in_pip,
            controls=[controls_bar_slot, tr_portrait_slot, ep_portrait_slot, meta_block, bottom_spacer],
        )
        left_col = ft.Column(
            expand=3,
            spacing=0 if self.in_pip else 8,
            controls=[player_box, left_below],
        )
        right_col = ft.Container(
            expand=2,
            visible=is_land and (not self.in_pip),
            bgcolor=BG_ELEV,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.all(10),
            content=ft.Column(
                expand=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=12,
                controls=[tr_land_slot, ep_land_slot],
            ),
        )
        body_row = ft.Row(
            expand=True,
            spacing=12 if (is_land and not self.in_pip) else 0,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[left_col, right_col],
        )
        outer_col = ft.Column(
            expand=True,
            spacing=0 if self.in_pip else 8,
            controls=[header, body_row],
        )
        detail_pad = ft.Container(
            expand=True,
            padding=ft.Padding.all(0 if self.in_pip else pad),
            content=outer_col,
        )
        self._detail_refs = {
            "is_offline": is_offline,
            "detail_pad": detail_pad,
            "outer_col": outer_col,
            "header": header,
            "body_row": body_row,
            "left_col": left_col,
            "left_below": left_below,
            "right_col": right_col,
            "player_box": player_box,
            "controls_bar_slot": controls_bar_slot,
            "tr_portrait_slot": tr_portrait_slot,
            "ep_portrait_slot": ep_portrait_slot,
            "tr_land_slot": tr_land_slot,
            "ep_land_slot": ep_land_slot,
            "bottom_spacer": bottom_spacer,
        }
        return detail_pad

    def _refresh_detail_panels(self, include_player_box: bool = False):
        refs = self._detail_refs
        if not refs or not self.current_card:
            self._rebuild_ui()
            return
        card = self.current_card
        tr = self._current_tr()
        season = self._current_season()
        is_offline = bool(card.get("is_offline"))
        if include_player_box and refs.get("player_box") is not None:
            refs["player_box"].content = self._build_player_inner(card, tr, season)
        if refs.get("controls_bar_slot") is not None:
            refs["controls_bar_slot"].content = self._build_player_toolbar(card, tr, season)
        if not is_offline:
            refs["tr_portrait_slot"].content = self._build_translations_section(card, False)
            refs["tr_land_slot"].content = self._build_translations_section(card, True)
        refs["ep_portrait_slot"].content = self._build_episodes_section(card, tr, season, False)
        refs["ep_land_slot"].content = self._build_episodes_section(card, tr, season, True)
        try:
            self.page.update()
        except Exception:
            pass

    def _build_player_inner(self, card: dict, tr: dict, season: dict) -> ft.Control:
        if self.video_control is not None and not self.player_loading:
            return self.video_control
        if self.player_loading:
            return ft.Container(
                expand=True,
                bgcolor="#06080f",
                alignment=ft.Alignment.CENTER,
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                    controls=[
                        ft.Image(src="rem_card.gif", width=88, height=88, fit=ft.BoxFit.CONTAIN, gapless_playback=True),
                        ft.Text("Загрузка видеопотока...", size=13, color="#cbd5e1"),
                    ],
                ),
            )
        if self.player_error:
            return ft.Container(
                expand=True,
                bgcolor="#0a0d16",
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.all(14),
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.ERROR_OUTLINE, color=RED, size=34),
                        ft.Text(self.player_error, size=12, color="#eef2ff", text_align=ft.TextAlign.CENTER, max_lines=4, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Button(
                            "Повторить",
                            icon=ft.Icons.REFRESH,
                            bgcolor=ACCENT,
                            color="#ffffff",
                            on_click=lambda e: self.page.run_task(self._retry_current_ep),
                        ),
                    ],
                ),
            )
        saved_hist = self._find_history_for_card(card)
        btn_lbl = "Смотреть"
        if saved_hist and saved_hist.get("episode"):
            t_sec = self._saved_ep_time(card, saved_hist.get("season", 0), saved_hist.get("episode", 1))
            if t_sec > 5:
                btn_lbl = f"Продолжить (E{saved_hist['episode']} · {format_time(t_sec)})"
            else:
                btn_lbl = f"Смотреть (E{saved_hist['episode']})"
        elif season and season.get("episodes"):
            btn_lbl = f"Смотреть (E{season['episodes'][0]['episode']})"
        poster_bg = self.poster_cache.get_cached(_card_key(card)) or card.get("poster") or ""
        bg_layers = []
        if poster_bg:
            bg_layers.append(
                ft.Image(
                    src=poster_bg,
                    fit=ft.BoxFit.COVER,
                    opacity=0.28,
                )
            )
        bg_layers.append(
            ft.Container(
                alignment=ft.Alignment.CENTER,
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=10,
                    controls=[
                        ft.Button(
                            btn_lbl,
                            icon=ft.Icons.PLAY_ARROW_ROUNDED,
                            bgcolor=ACCENT,
                            color="#ffffff",
                            on_click=lambda e: self.page.run_task(self._play_default_or_resume),
                        ),
                        ft.Text(
                            "Нажмите на кнопку или выберите серию",
                            size=11,
                            color="#cbd5e1",
                            text_align=ft.TextAlign.CENTER,
                        ),
                    ],
                ),
            )
        )
        return ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=bg_layers)

    def _build_player_box(self, card: dict, tr: dict, season: dict) -> ft.Container:
        return ft.Container(
            expand=3,
            bgcolor="#000000",
            border_radius=ft.BorderRadius.all(0 if self.in_pip else 12),
            border=ft.Border.all(0, "#000000") if self.in_pip else ft.Border.all(1, BORDER),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=self._build_player_inner(card, tr, season),
        )

    def _build_player_toolbar(self, card: dict, tr: dict, season: dict) -> ft.Control:
        is_offline = bool(card.get("is_offline"))
        items = []
        if season and season.get("episodes") and self.current_ep:
            items.append(
                ft.OutlinedButton(
                    "Пред.",
                    icon=ft.Icons.SKIP_PREVIOUS,
                    on_click=lambda e: self.page.run_task(self._step_episode, -1),
                )
            )
            items.append(
                ft.OutlinedButton(
                    "След.",
                    icon=ft.Icons.SKIP_NEXT,
                    on_click=lambda e: self.page.run_task(self._step_episode, 1),
                )
            )

        for q in self.current_qualities:
            is_sel = q["quality"] == self.current_quality
            items.append(
                ft.Container(
                    bgcolor=ACCENT if is_sel else BG_CARD,
                    border=ft.Border.all(1, ACCENT if is_sel else BORDER),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=9, vertical=6),
                    ink=True,
                    on_click=lambda e, qobj=q: self.page.run_task(self._switch_quality, qobj),
                    content=ft.Text(q["label"], size=11, weight=ft.FontWeight.W_600, color="#ffffff" if is_sel else TEXT_DIM),
                )
            )

        if self.video_control is not None:
            items.append(
                ft.Container(
                    bgcolor=BG_CARD,
                    border=ft.Border.all(1, BORDER),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=9, vertical=6),
                    ink=True,
                    on_click=self._cycle_speed,
                    content=ft.Text(f"{self.current_speed:g}x", size=11, weight=ft.FontWeight.W_600, color=TEXT),
                )
            )
            items.append(
                ft.IconButton(
                    icon=ft.Icons.PICTURE_IN_PICTURE_ALT,
                    icon_color=TEXT,
                    bgcolor=BG_CARD,
                    tooltip="Картинка в картинке",
                    on_click=lambda e: self.page.run_task(self._enter_pip),
                )
            )
            items.append(
                ft.IconButton(
                    icon=ft.Icons.FULLSCREEN,
                    icon_color=TEXT,
                    bgcolor=BG_CARD,
                    tooltip="На весь экран",
                    on_click=self._enter_fullscreen,
                )
            )

        if not is_offline:
            if self.current_ep:
                items.append(
                    ft.Button(
                        "Скачать MP4",
                        icon=ft.Icons.DOWNLOAD,
                        bgcolor=GREEN,
                        color=GREEN_BTN_FG,
                        on_click=lambda e: self._download_current_ep(),
                    )
                )
            elif tr and not (tr.get("seasons") or []) and tr.get("link"):
                items.append(
                    ft.Button(
                        "Скачать MP4",
                        icon=ft.Icons.DOWNLOAD,
                        bgcolor=GREEN,
                        color=GREEN_BTN_FG,
                        on_click=lambda e: self._enqueue_episodes([{"season": 0, "episode": 1, "url": tr["link"]}]),
                    )
                )

            if self.current_stream_url:
                items.append(
                    ft.OutlinedButton(
                        "Копировать M3U8",
                        icon=ft.Icons.LINK,
                        on_click=lambda e: self.page.run_task(self._copy_text, self.current_stream_url, "Ссылка M3U8 скопирована"),
                    )
                )

        rows = []
        if self.player_info_text:
            rows.append(ft.Text(self.player_info_text, size=11, color=TEXT_DIM, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS))
        if items:
            rows.append(ft.Row(wrap=True, spacing=6, run_spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=items))
        return ft.Column(spacing=6, controls=rows)

    def _build_meta_block(self, card: dict) -> ft.Container:
        chips = []
        if card.get("year"):
            chips.append(self._meta_chip(str(card["year"]), BG_CARD, TEXT))
        if card.get("rating_shiki"):
            chips.append(self._meta_chip(f"★ {float(card['rating_shiki']):.2f}", AMBER_SOFT, AMBER))
        elif card.get("rating_kp"):
            chips.append(self._meta_chip(f"★ {float(card['rating_kp']):.1f}", AMBER_SOFT, AMBER))
        elif card.get("rating_imdb"):
            chips.append(self._meta_chip(f"★ {float(card['rating_imdb']):.1f}", AMBER_SOFT, AMBER))
        if card.get("quality"):
            chips.append(self._meta_chip(card["quality"], BG_CARD, TEXT_DIM))
        if card.get("status"):
            chips.append(self._meta_chip(card["status"], BG_CARD, TEXT_DIM))
        for g in (card.get("genres") or [])[:6]:
            chips.append(self._meta_chip(g, BG_ELEV, TEXT_DIM))

        controls = []
        if chips:
            controls.append(ft.Row(wrap=True, spacing=6, run_spacing=6, controls=chips))
        if card.get("description"):
            controls.append(ft.Text(card["description"], size=12, color=TEXT_DIM))
        return ft.Container(
            bgcolor=BG_ELEV,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.all(10),
            visible=bool(controls),
            content=ft.Column(spacing=8, controls=controls),
        )

    def _meta_chip(self, label: str, bg: str, fg: str) -> ft.Container:
        return ft.Container(
            bgcolor=bg,
            border=ft.Border.all(1, BORDER),
            border_radius=8,
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
            content=ft.Text(label, size=11, color=fg),
        )

    def _build_translations_section(self, card: dict, is_land: bool) -> ft.Control:
        trs = card.get("translations") or []
        max_collapsed = 10 if is_land else 6
        visible_trs = trs if (self.show_all_translations or len(trs) <= max_collapsed) else trs[:max_collapsed]
        if self.current_tr_idx >= len(visible_trs) and self.current_tr_idx < len(trs):
            visible_trs = list(visible_trs) + [trs[self.current_tr_idx]]

        chips = []
        for tr in visible_trs:
            idx = trs.index(tr)
            is_sel = idx == self.current_tr_idx
            ep_part = f" ({tr['episodes_count']})" if tr.get("episodes_count") else ""
            sub_mark = " [Sub]" if tr.get("translation_type") == "subtitles" else ""
            lbl = f"{tr.get('translation_title', 'Озвучка')}{sub_mark}{ep_part}"
            chips.append(
                ft.Container(
                    bgcolor=ACCENT if is_sel else BG_CARD,
                    border=ft.Border.all(1, ACCENT if is_sel else BORDER),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    ink=True,
                    on_click=lambda e, i=idx: self._select_translation(i),
                    content=ft.Text(lbl, size=12, weight=ft.FontWeight.W_600 if is_sel else ft.FontWeight.W_400, color="#ffffff" if is_sel else TEXT),
                )
            )

        header_row = [
            ft.Text(f"Озвучки и субтитры ({len(trs)})", size=13, weight=ft.FontWeight.W_700, color=TEXT, expand=True),
        ]
        if len(trs) > max_collapsed:
            header_row.append(
                ft.TextButton(
                    "Свернуть" if self.show_all_translations else f"Показать все ({len(trs)})",
                    on_click=self._toggle_all_translations,
                )
            )

        return ft.Column(
            spacing=8,
            controls=[
                ft.Row(vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=header_row),
                ft.Row(wrap=True, spacing=6, run_spacing=6, controls=chips) if chips else ft.Text("Загрузка озвучек...", size=12, color=TEXT_DIM),
            ],
        )

    def _build_episodes_section(self, card: dict, tr: dict, season: dict, is_land: bool) -> ft.Control:
        if not tr:
            return ft.Container()
        seasons = tr.get("seasons") or []
        if not seasons:
            return ft.Container(
                bgcolor=BG_CARD,
                border_radius=10,
                padding=ft.Padding.all(10),
                content=ft.Row(
                    wrap=True,
                    spacing=8,
                    run_spacing=8,
                    controls=[
                        ft.Button(
                            "Смотреть",
                            icon=ft.Icons.PLAY_ARROW,
                            bgcolor=ACCENT,
                            color="#ffffff",
                            on_click=lambda e: self.page.run_task(self._play_default_or_resume),
                        ),
                        ft.Button(
                            "Скачать MP4",
                            icon=ft.Icons.DOWNLOAD,
                            bgcolor=GREEN,
                            color=GREEN_BTN_FG,
                            on_click=lambda e: self._enqueue_episodes([{"season": 0, "episode": 1, "url": tr["link"]}]),
                        ),
                        ft.OutlinedButton(
                            "Экспорт M3U8",
                            icon=ft.Icons.LINK,
                            on_click=lambda e: self.page.run_task(self._export_links, [{"season": 0, "episode": 1, "url": tr["link"]}]),
                        ),
                    ],
                ),
            )

        controls = []
        if len(seasons) > 1:
            s_chips = []
            for idx, s in enumerate(seasons):
                is_sel = idx == self.current_season_idx
                s_chips.append(
                    ft.Container(
                        bgcolor=ACCENT_SOFT if is_sel else BG_CARD,
                        border=ft.Border.all(1, ACCENT if is_sel else BORDER),
                        border_radius=8,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=5),
                        ink=True,
                        on_click=lambda e, i=idx: self._select_season(i),
                        content=ft.Text(s.get("title") or f"Сезон {s['season']}", size=12, color=ACCENT_TEXT if is_sel else TEXT_DIM),
                    )
                )
            controls.append(ft.Row(wrap=True, spacing=6, run_spacing=6, controls=s_chips))

        eps = season.get("episodes") if season else []
        s_num = season["season"] if season else 0
        is_offline = bool(card.get("is_offline"))
        saved_hist = self._find_history_for_card(card)
        prog_map = (saved_hist or {}).get("episodes_progress") or {}

        ep_head_controls = [
            ft.Text(f"Скачанные серии ({len(eps)})" if is_offline else f"Серии ({len(eps)})", size=13, weight=ft.FontWeight.W_700, color=TEXT),
        ]
        if not is_offline:
            ep_head_controls.append(
                ft.Container(
                    bgcolor=ACCENT_SOFT if self.select_mode else BG_CARD,
                    border=ft.Border.all(1, ACCENT if self.select_mode else BORDER),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                    ink=True,
                    on_click=self._toggle_select_mode,
                    content=ft.Text("Режим выбора: ВКЛ" if self.select_mode else "Выбрать для скачивания", size=11, color=ACCENT_TEXT if self.select_mode else TEXT_DIM),
                )
            )

        controls.append(
            ft.Row(
                wrap=True,
                spacing=6,
                run_spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=ep_head_controls,
            )
        )

        if self.select_mode and not is_offline:
            rf = ft.TextField(value=self.range_from_val, label="От", width=64, dense=True, bgcolor=BG, border=INPUT_BORDER, text_size=12, keyboard_type=ft.KeyboardType.NUMBER, on_change=lambda e: setattr(self, "range_from_val", e.control.value or ""))
            rt = ft.TextField(value=self.range_to_val, label="До", width=64, dense=True, bgcolor=BG, border=INPUT_BORDER, text_size=12, keyboard_type=ft.KeyboardType.NUMBER, on_change=lambda e: setattr(self, "range_to_val", e.control.value or ""))
            controls.append(
                ft.Row(
                    wrap=True,
                    spacing=6,
                    run_spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        rf,
                        rt,
                        ft.OutlinedButton("Диапазон", on_click=self._select_range),
                        ft.OutlinedButton("Все", on_click=self._select_all_eps),
                        ft.OutlinedButton("Снять", on_click=self._clear_selected_eps),
                    ],
                )
            )

        ep_pills = []
        for ep in eps:
            ep_num = ep["episode"]
            sel_key = f"{s_num}:{ep_num}"
            is_playing = bool(self.current_ep and self.current_ep["season"] == s_num and self.current_ep["episode"] == ep_num)
            is_selected = sel_key in self.selected_eps
            ep_prog = prog_map.get(sel_key)
            has_progress = bool(ep_prog and int(ep_prog.get("time") or 0) > 5)

            if is_playing:
                bg = ACCENT
                brd = ACCENT
                fg = "#ffffff"
            elif is_selected:
                bg = SEL_BG
                brd = SEL_BORDER
                fg = SEL_TEXT
            elif has_progress:
                bg = GREEN_SOFT
                brd = GREEN
                fg = GREEN_TEXT
            else:
                bg = BG_CARD
                brd = BORDER
                fg = TEXT

            if is_offline and ep.get("label"):
                ep_pills.append(
                    ft.Container(
                        bgcolor=bg,
                        border=ft.Border.all(1, brd),
                        border_radius=8,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                        ink=True,
                        on_click=lambda e, sn=s_num, ep_obj=ep: self._on_episode_tap(sn, ep_obj),
                        content=ft.Text(ep["label"], size=12, weight=ft.FontWeight.W_600, color=fg, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    )
                )
            else:
                ep_pills.append(
                    ft.Container(
                        width=54,
                        height=38,
                        bgcolor=bg,
                        border=ft.Border.all(1, brd),
                        border_radius=8,
                        alignment=ft.Alignment.CENTER,
                        ink=True,
                        on_click=lambda e, sn=s_num, ep_obj=ep: self._on_episode_tap(sn, ep_obj),
                        content=ft.Text(str(ep_num), size=12, weight=ft.FontWeight.W_600, color=fg),
                    )
                )

        controls.append(ft.Row(wrap=True, spacing=6, run_spacing=6, controls=ep_pills))

        if not is_offline:
            batch_btns = [
                ft.Button(
                    f"Скачать выбранные ({len(self.selected_eps)})" if self.selected_eps else "Скачать сезон",
                    icon=ft.Icons.DOWNLOAD,
                    bgcolor=GREEN,
                    color=GREEN_BTN_FG,
                    on_click=self._download_selected_or_season,
                ),
                ft.OutlinedButton(
                    "Экспорт M3U8",
                    icon=ft.Icons.LINK,
                    on_click=lambda e: self.page.run_task(self._export_selected_or_season),
                ),
            ]
            controls.append(ft.Row(wrap=True, spacing=8, run_spacing=8, controls=batch_btns))
        return ft.Column(spacing=8, controls=controls)

    def _toggle_all_translations(self, e):
        self.show_all_translations = not self.show_all_translations
        self._refresh_detail_panels()

    def _select_translation(self, idx: int):
        if idx == self.current_tr_idx:
            return
        was_ep = dict(self.current_ep) if self.current_ep else None
        keep_time = self.last_pos_sec if self.last_pos_sec > 2 else self.pending_seek_sec
        if self.last_dur_sec > 30 and keep_time >= max(self.last_dur_sec - 30, int(self.last_dur_sec * 0.96)):
            keep_time = 0
        self.current_tr_idx = idx
        self.current_season_idx = 0
        self.selected_eps.clear()
        tr = self._current_tr()
        if tr and was_ep and (tr.get("seasons") or []):
            for si, s in enumerate(tr["seasons"]):
                if s["season"] == was_ep["season"]:
                    self.current_season_idx = si
                    break
        cur_s = self._current_season()
        if cur_s and cur_s.get("episodes"):
            self.range_from_val = str(cur_s["episodes"][0]["episode"])
            self.range_to_val = str(cur_s["episodes"][-1]["episode"])
        self._refresh_detail_panels()

        if was_ep and tr:
            if cur_s and cur_s.get("episodes"):
                eps = cur_s["episodes"]
                same_ep = next((x for x in eps if x["episode"] == was_ep["episode"]), None)
                if same_ep:
                    self.page.run_task(self._play_episode, cur_s["season"], same_ep["episode"], same_ep["url"], keep_time, False, False)
                else:
                    fallback = eps[0]
                    self._toast(f"В этой озвучке нет серии {was_ep['episode']} — открыта серия {fallback['episode']}")
                    self.page.run_task(self._play_episode, cur_s["season"], fallback["episode"], fallback["url"], 0, False, False)
            elif tr.get("link"):
                self.page.run_task(self._play_episode, 0, 1, tr["link"], keep_time, False, False)
        elif cur_s and cur_s.get("episodes"):
            self.client.prefetch_video(cur_s["episodes"][0]["url"])
        elif tr and tr.get("link"):
            self.client.prefetch_video(tr["link"])

    def _select_season(self, idx: int):
        if idx == self.current_season_idx:
            return
        self.current_season_idx = idx
        self.selected_eps.clear()
        cur_s = self._current_season()
        if cur_s and cur_s.get("episodes"):
            self.range_from_val = str(cur_s["episodes"][0]["episode"])
            self.range_to_val = str(cur_s["episodes"][-1]["episode"])
        self._refresh_detail_panels()

    def _toggle_select_mode(self, e):
        self.select_mode = not self.select_mode
        if not self.select_mode:
            self.selected_eps.clear()
        self._refresh_detail_panels()

    def _select_range(self, e):
        season = self._current_season()
        if not season:
            return
        try:
            a = int(self.range_from_val or 1)
        except ValueError:
            a = 1
        try:
            b = int(self.range_to_val or 99999)
        except ValueError:
            b = 99999
        for ep in season["episodes"]:
            if a <= ep["episode"] <= b:
                self.selected_eps.add(f"{season['season']}:{ep['episode']}")
        self._refresh_detail_panels()

    def _select_all_eps(self, e):
        season = self._current_season()
        if not season:
            return
        for ep in season["episodes"]:
            self.selected_eps.add(f"{season['season']}:{ep['episode']}")
        self._refresh_detail_panels()

    def _clear_selected_eps(self, e):
        self.selected_eps.clear()
        self._refresh_detail_panels()

    def _on_episode_tap(self, s_num: int, ep_obj: dict):
        key = f"{s_num}:{ep_obj['episode']}"
        if self.select_mode:
            if key in self.selected_eps:
                self.selected_eps.remove(key)
            else:
                self.selected_eps.add(key)
            self._refresh_detail_panels()
            return
        seek = self._saved_ep_time(self.current_card, s_num, ep_obj["episode"])
        self.page.run_task(self._play_episode, s_num, ep_obj["episode"], ep_obj["url"], seek)

    async def _play_default_or_resume(self):
        tr = self._current_tr()
        if not tr:
            return
        seasons = tr.get("seasons") or []
        if seasons:
            cur_s = self._current_season()
            eps = cur_s["episodes"] if cur_s else []
            if not eps:
                return
            saved_hist = self._find_history_for_card(self.current_card)
            target_ep = None
            if saved_hist and int(saved_hist.get("season") or 0) == cur_s["season"]:
                target_ep = next((x for x in eps if x["episode"] == int(saved_hist.get("episode") or 1)), None)
            ep = target_ep or eps[0]
            seek = self._saved_ep_time(self.current_card, cur_s["season"], ep["episode"])
            await self._play_episode(cur_s["season"], ep["episode"], ep["url"], seek)
        elif tr.get("link"):
            seek = self._saved_ep_time(self.current_card, 0, 1)
            await self._play_episode(0, 1, tr["link"], seek)

    async def _retry_current_ep(self):
        if self.current_ep:
            await self._play_episode(
                self.current_ep["season"],
                self.current_ep["episode"],
                self.current_ep["url"],
                self.pending_seek_sec,
                force_refresh=True,
            )
        else:
            await self._play_default_or_resume()

    async def _play_episode(
        self,
        season: int,
        episode: int,
        embed_url: str,
        seek_sec: int = 0,
        force_refresh: bool = False,
        save_prev: bool = True,
    ):
        reuse_player = (
            self.video_control is not None
            and not force_refresh
            and bool(self._detail_refs)
        )
        if reuse_player:
            if save_prev and self.current_card and self.current_ep:
                self._save_current_history()
            self._ep_switching = True
            try:
                await self.video_control.pause()
            except Exception:
                pass
        else:
            await self._cleanup_player(save_progress=save_prev)

        self.play_seq += 1
        my_seq = self.play_seq
        self.current_ep = {"season": season, "episode": episode, "url": embed_url}
        self.pending_seek_sec = int(seek_sec or 0)
        self.last_pos_sec = 0
        self.last_dur_sec = 0
        self._dur_sync_seq = -1
        self.video_started_at = time.monotonic()
        self.player_error = ""
        self.current_qualities = []
        self.current_stream_url = ""

        if reuse_player:
            tr = self._current_tr()
            tr_name = tr.get("translation_title", "") if tr else ""
            ep_tag = f"S{season:02d}E{episode:02d}" if season else f"E{episode:02d}"
            self.player_info_text = f"Загрузка: {tr_name} · {ep_tag}..." if tr_name else f"Загрузка: {ep_tag}..."
            self._refresh_detail_panels(include_player_box=False)
        else:
            self.player_loading = True
            if self._detail_refs:
                self._refresh_detail_panels(include_player_box=True)
            else:
                self._rebuild_ui()

        try:
            is_offline = bool(self.current_card and self.current_card.get("is_offline")) or os.path.exists(embed_url)
            if is_offline:
                if not os.path.exists(embed_url):
                    raise ApiError("Локальный файл не найден на устройстве")
                self.current_quality = "local"
                cur_s = self._current_season()
                ep_meta = next((x for x in (cur_s.get("episodes") if cur_s else []) if x["episode"] == episode), None)
                ep_tag = (ep_meta or {}).get("label") or (f"S{season:02d}E{episode:02d}" if season else f"E{episode:02d}")
                q_part = f" · {ep_meta['quality']}" if (ep_meta and ep_meta.get("quality")) else ""
                resume_note = f" · с {format_time(self.pending_seek_sec)}" if self.pending_seek_sec > 5 else ""
                self.player_info_text = f"Офлайн · {ep_tag}{q_part}{resume_note}"
                self.player_loading = False
                self._mount_or_swap_video(embed_url, force_recreate=not reuse_player)
                self._save_current_history(force_time=self.pending_seek_sec)
            else:
                info = await self.client.extract_video_links(embed_url, force_refresh=force_refresh)
                if my_seq != self.play_seq or not self.in_detail:
                    return
                self.current_qualities = info.get("qualities") or []
                def_q = self.storage.get_settings().get("default_quality", "max")
                chosen = choose_quality(self.current_qualities, def_q)
                if not chosen:
                    raise ApiError("Не найдено доступного качества видео")
                self.current_quality = chosen["quality"]
                self.current_stream_url = chosen["url"]
                tr = self._current_tr()
                tr_name = tr.get("translation_title", "") if tr else ""
                ep_tag = f"S{season:02d}E{episode:02d}" if season else f"E{episode:02d}"
                resume_note = f" · с {format_time(self.pending_seek_sec)}" if self.pending_seek_sec > 5 else ""
                self.player_info_text = f"{tr_name} · {ep_tag} · {chosen['label']}{resume_note}"
                self.player_loading = False
                self._mount_or_swap_video(chosen["url"], force_recreate=not reuse_player)
                self._save_current_history(force_time=self.pending_seek_sec)
                self._prefetch_next_episode()
        except Exception as e:
            if my_seq != self.play_seq:
                return
            self._ep_switching = False
            self.player_loading = False
            self.player_error = str(e)
            self._toast(str(e), "#7f1d1d")
            if reuse_player and not self.in_fullscreen and not self.in_pip:
                await self._cleanup_player(save_progress=False)
                if self._detail_refs:
                    self._refresh_detail_panels(include_player_box=True)
                else:
                    self._rebuild_ui()
            elif not reuse_player:
                if self._detail_refs:
                    self._refresh_detail_panels(include_player_box=True)
                else:
                    self._rebuild_ui()

    def _make_video_controls(self):
        return fv.MaterialVideoControls(
            seek_on_double_tap=True,
            speed_up_on_long_press=True,
            volume_gesture=True,
            brightness_gesture=True,
            padding=None,
            bottom_button_bar_margin=ft.Padding.only(left=18, right=12, bottom=14),
            seek_bar_margin=ft.Padding.only(left=18, right=18, bottom=14),
            seek_bar_alignment=ft.Alignment.BOTTOM_CENTER,
            seek_bar_height=3.5,
            seek_bar_thumb_size=14.0,
            seek_bar_container_height=36.0,
            seek_bar_position_color=ACCENT,
            seek_bar_thumb_color="#818cf8",
        )

    def _mount_or_swap_video(self, media_url: str, force_recreate: bool = False):
        is_local = os.path.exists(media_url)
        headers = None if is_local else {"User-Agent": USER_AGENT}
        self.video_started_at = time.monotonic()
        self._playlist_swapped_at = self.video_started_at
        self._ep_switching = True
        self.last_pos_sec = 0
        self.last_dur_sec = 0
        self._dur_sync_seq = -1

        if self.video_control is not None and not force_recreate:
            self.video_control.playlist = [fv.VideoMedia(media_url, http_headers=headers)]
            self.video_control.playback_rate = self.current_speed
            try:
                self.video_control.update()
            except Exception:
                pass
            if self._detail_refs:
                self._refresh_detail_panels(include_player_box=False)
            return

        self._mount_video_widget(media_url)
        if self._detail_refs:
            self._refresh_detail_panels(include_player_box=True)
        else:
            self._rebuild_ui()

    def _mount_video_widget(self, media_url: str, seq_id: int = 0):
        is_local = os.path.exists(media_url)
        settings = self.storage.get_settings()
        mpv_props = {}
        if not is_local and settings.get("network_mode") == "proxy" and (settings.get("proxy_url") or "").strip():
            mpv_props["http-proxy"] = settings["proxy_url"].strip()
        cfg = fv.VideoConfiguration(
            enable_hardware_acceleration=True,
            mpv_properties=mpv_props or None,
        )
        headers = None if is_local else {"User-Agent": USER_AGENT}
        self.video_started_at = time.monotonic()
        self._playlist_swapped_at = self.video_started_at
        self._ep_switching = False
        self.in_fullscreen = False
        self.video_widget_id += 1
        wid = self.video_widget_id
        self.video_control = fv.Video(
            playlist=[fv.VideoMedia(media_url, http_headers=headers)],
            title="TitleDownloader",
            fit=ft.BoxFit.CONTAIN,
            fill_color="#000000",
            wakelock=True,
            autoplay=True,
            playback_rate=self.current_speed,
            filter_quality=ft.FilterQuality.MEDIUM,
            pause_upon_entering_background_mode=False,
            configuration=cfg,
            controls=self._make_video_controls(),
            expand=True,
            on_load=lambda e, w=wid: self.page.run_task(self._on_video_loaded, w),
            on_enter_fullscreen=lambda e, w=wid: self._on_enter_fullscreen(w),
            on_exit_fullscreen=lambda e, w=wid: self._on_exit_fullscreen(w),
            on_position_change=lambda e, w=wid: self._on_video_pos(e, w),
            on_duration_change=lambda e, w=wid: self._on_video_dur(e, w),
            on_complete=lambda e, w=wid: self.page.run_task(self._on_video_complete, e, w),
            on_error=lambda e, w=wid: self._on_video_error(e, w),
        )

    @staticmethod
    def _parse_duration_sec(val) -> int:
        if isinstance(val, ft.Duration):
            return int(val.in_seconds)
        if isinstance(val, (int, float)):
            return int(val / 1000) if val > 100000 else int(val)
        return 0

    def _on_enter_fullscreen(self, wid: int):
        if wid != self.video_widget_id:
            return
        self.in_fullscreen = True

    def _on_exit_fullscreen(self, wid: int):
        if wid != self.video_widget_id:
            return
        self.in_fullscreen = False
        self._suppress_resize_until = time.monotonic() + 1.4
        self.page.run_task(self._post_fullscreen_check, wid)

    async def _post_fullscreen_check(self, wid: int):
        await asyncio.sleep(1.1)
        if wid != self.video_widget_id or self.in_fullscreen or self.in_pip or not self.alive:
            return
        if self.in_detail and self._detail_refs and not self.detail_loading:
            self._sync_detail_layout()
            return
        is_land, bucket, w, h = self._layout_mode()
        self._last_layout_bucket = self._layout_bucket(is_land, bucket, w, h)

    async def _sync_video_duration(self, wid: int, ep_seq: int):
        if wid != self.video_widget_id or ep_seq != self.play_seq or self.video_control is None:
            return
        try:
            d = await self.video_control.get_duration()
            sec = self._parse_duration_sec(d)
            if wid == self.video_widget_id and ep_seq == self.play_seq and sec > 0:
                self.last_dur_sec = sec
                if self.pending_seek_sec > 3:
                    await self._apply_pending_seek(wid, ep_seq)
        except Exception:
            pass

    async def _apply_pending_seek(self, wid: int, ep_seq: int = 0):
        if wid != self.video_widget_id or self.video_control is None or self.pending_seek_sec <= 3:
            return
        if ep_seq and ep_seq != self.play_seq:
            return
        cur_seq = self.play_seq
        target = self.pending_seek_sec
        self.pending_seek_sec = 0
        try:
            if self.last_dur_sec <= 0:
                d = await self.video_control.get_duration()
                sec = self._parse_duration_sec(d)
                if wid == self.video_widget_id and cur_seq == self.play_seq and sec > 0:
                    self.last_dur_sec = sec
            if self.last_dur_sec > 30 and target >= max(self.last_dur_sec - 30, int(self.last_dur_sec * 0.96)):
                return
            await asyncio.sleep(0.15)
            if wid == self.video_widget_id and cur_seq == self.play_seq and self.video_control is not None:
                await self.video_control.seek(ft.Duration(seconds=target))
        except Exception:
            pass

    async def _on_video_loaded(self, wid: int):
        if wid != self.video_widget_id or self.video_control is None:
            return
        if self.pending_seek_sec > 3 and self.last_dur_sec > 0:
            await self._apply_pending_seek(wid, self.play_seq)

    def _on_video_pos(self, e, wid: int):
        if wid != self.video_widget_id:
            return
        sec = self._parse_duration_sec(e.data)
        if self._ep_switching:
            if sec < 5:
                self._ep_switching = False
            elif (time.monotonic() - self._playlist_swapped_at) > 2.5:
                self._ep_switching = False
            else:
                return
        self.last_pos_sec = sec
        if sec >= 1 and self.last_dur_sec == 0 and self._dur_sync_seq != self.play_seq:
            self._dur_sync_seq = self.play_seq
            self.page.run_task(self._sync_video_duration, wid, self.play_seq)
        if self.pending_seek_sec > 3 and sec < 4 and (self.last_dur_sec > 0 or sec >= 1):
            self.page.run_task(self._apply_pending_seek, wid, self.play_seq)
        now = time.monotonic()
        if sec > 2 and now - self.last_history_save_ts >= 8.0:
            self.last_history_save_ts = now
            self._save_current_history()

    def _on_video_dur(self, e, wid: int):
        if wid != self.video_widget_id:
            return
        sec = self._parse_duration_sec(e.data)
        if self._ep_switching and sec <= 0:
            return
        self.last_dur_sec = sec
        if sec > 0 and self._ep_switching and (time.monotonic() - self._playlist_swapped_at) >= 0.05:
            self._ep_switching = False
        if self.last_dur_sec > 0 and self.pending_seek_sec > 3:
            self.page.run_task(self._apply_pending_seek, wid, self.play_seq)

    async def _on_video_complete(self, e, wid: int):
        if wid != self.video_widget_id or e.data is not True or self._ep_switching:
            return
        if (time.monotonic() - self.video_started_at) < 5.0:
            return
        cur_seq = self.play_seq
        if self.last_dur_sec < 15 and self.video_control is not None:
            try:
                d = await self.video_control.get_duration()
                self.last_dur_sec = self._parse_duration_sec(d)
            except Exception:
                pass
        if wid != self.video_widget_id or cur_seq != self.play_seq or self._ep_switching:
            return
        if self.last_dur_sec < 15 or self.last_pos_sec < max(10, self.last_dur_sec - 25):
            return
        self._save_current_history(force_time=self.last_dur_sec or self.last_pos_sec)
        if self.storage.get_settings().get("auto_next_episode", True):
            await self._step_episode(1)

    def _on_video_error(self, e, wid: int):
        if wid != self.video_widget_id:
            return
        msg = str(e.data or "Ошибка воспроизведения потока")
        self._toast(f"Плеер: {msg}", "#7f1d1d")

    async def _switch_quality(self, q_obj: dict):
        if q_obj["quality"] == self.current_quality:
            return
        cur_sec = self.last_pos_sec if self.last_pos_sec > 2 else self.pending_seek_sec
        self.play_seq += 1
        self.current_quality = q_obj["quality"]
        self.current_stream_url = q_obj["url"]
        self.pending_seek_sec = cur_sec
        tr = self._current_tr()
        tr_name = tr.get("translation_title", "") if tr else ""
        ep = self.current_ep or {"season": 0, "episode": 1}
        ep_tag = f"S{ep['season']:02d}E{ep['episode']:02d}" if ep["season"] else f"E{ep['episode']:02d}"
        self.player_info_text = f"{tr_name} · {ep_tag} · {q_obj['label']}"
        self._mount_or_swap_video(q_obj["url"], force_recreate=False)

    def _cycle_speed(self, e):
        idx = SPEED_OPTIONS.index(self.current_speed) if self.current_speed in SPEED_OPTIONS else 1
        self.current_speed = SPEED_OPTIONS[(idx + 1) % len(SPEED_OPTIONS)]
        if self.video_control is not None:
            self.video_control.playback_rate = self.current_speed
            try:
                self.video_control.update()
            except Exception:
                pass
        if isinstance(e.control, ft.Container) and isinstance(e.control.content, ft.Text):
            e.control.content.value = f"{self.current_speed:g}x"
            try:
                e.control.update()
            except Exception:
                pass

    def _enter_fullscreen(self, e):
        if self.video_control is not None:
            self.in_fullscreen = True
            self.video_control.fullscreen = True
            try:
                self.video_control.update()
            except Exception:
                self.page.update()

    def _sync_detail_layout(self):
        refs = self._detail_refs
        if not refs:
            return
        is_land, bucket, w, h = self._layout_mode()
        active_pip = self.in_pip
        is_offline = refs.get("is_offline", False)
        pad = 12 if is_land else 10

        if self._sidebar_ref is not None:
            self._sidebar_ref.visible = is_land and (not active_pip)
            if is_land and self._sidebar_ref.width != 68:
                self._sidebar_ref.width = 216 if bucket == "wide" else 174
        if self.page.navigation_bar is not None:
            self.page.navigation_bar.visible = (not is_land) and (not active_pip)
        if self._safe_area_ref is not None:
            self._safe_area_ref.avoid_intrusions_bottom = is_land

        refs["header"].visible = not active_pip
        refs["left_below"].visible = not active_pip
        refs["left_below"].expand = 2 if is_land else 5
        refs["left_below"].spacing = 10 if is_land else 12
        refs["tr_portrait_slot"].visible = (not is_land) and (not is_offline)
        refs["ep_portrait_slot"].visible = not is_land
        refs["bottom_spacer"].visible = not is_land
        refs["right_col"].visible = is_land and (not active_pip)

        refs["detail_pad"].padding = ft.Padding.all(0 if active_pip else pad)
        refs["outer_col"].spacing = 0 if active_pip else 8
        refs["body_row"].spacing = 12 if (is_land and not active_pip) else 0
        refs["left_col"].spacing = 0 if active_pip else 8
        pbox = refs["player_box"]
        pbox.border_radius = ft.BorderRadius.all(0 if active_pip else 12)
        pbox.border = ft.Border.all(0, "#000000") if active_pip else ft.Border.all(1, BORDER)

        self._last_layout_bucket = self._layout_bucket(is_land, bucket, w, h)
        try:
            self.page.update()
        except Exception:
            pass

    def _apply_pip_visual(self, active: bool):
        self._sync_detail_layout()

    async def _enter_pip(self):
        if self.video_control is None or self.in_pip:
            return
        if self.in_fullscreen:
            self.in_fullscreen = False
            self.video_control.fullscreen = False
            try:
                self.video_control.update()
            except Exception:
                pass
            await asyncio.sleep(0.25)
        self.in_pip = True
        self._sync_detail_layout()
        await asyncio.sleep(0.08)
        entered = await self.pip_service.enter_pip(16, 9)
        if not entered:
            self.in_pip = False
            self._sync_detail_layout()
            if is_android_env():
                self._toast("Включите «Картинка в картинке» для TitleDownloader в настройках Android", "#7f1d1d")
            else:
                self._toast("Системный PiP доступен на Android 8+")

    def _on_pip_changed(self, e):
        active = bool(e.data)
        if active:
            if not self.in_pip:
                self.in_pip = True
                self._sync_detail_layout()
        else:
            if self.in_pip:
                self.in_pip = False
                self._suppress_resize_until = time.monotonic() + 1.2
                self._sync_detail_layout()
                self.page.run_task(self._post_fullscreen_check, self.video_widget_id)

    async def _step_episode(self, delta: int):
        season = self._current_season()
        if not season or not self.current_ep:
            return
        eps = season.get("episodes") or []
        idx = next((i for i, x in enumerate(eps) if x["episode"] == self.current_ep["episode"]), -1)
        nxt = idx + delta
        if 0 <= nxt < len(eps):
            ep = eps[nxt]
            seek = self._saved_ep_time(self.current_card, season["season"], ep["episode"])
            await self._play_episode(season["season"], ep["episode"], ep["url"], seek)

    def _prefetch_next_episode(self):
        season = self._current_season()
        if not season or not self.current_ep:
            return
        eps = season.get("episodes") or []
        idx = next((i for i, x in enumerate(eps) if x["episode"] == self.current_ep["episode"]), -1)
        if 0 <= idx + 1 < len(eps):
            self.client.prefetch_video(eps[idx + 1]["url"])

    async def _cleanup_player(self, save_progress: bool = True):
        if save_progress and self.current_card and self.current_ep:
            self._save_current_history()
        self.in_fullscreen = False
        self.in_pip = False
        self._ep_switching = False
        v = self.video_control
        self.video_control = None
        self.video_widget_id += 1
        self.play_seq += 1
        if v is not None:
            try:
                await v.stop()
            except Exception:
                pass

    def _save_current_history(self, force_time: int = None):
        if not self.current_card or not self.current_ep:
            return
        tr = self._current_tr()
        if not tr:
            return
        is_offline = bool(self.current_card.get("is_offline"))
        t_val = int(force_time if force_time is not None else self.last_pos_sec)
        entry = {
            "group_key": self.current_card.get("group_key"),
            "kodik_id": tr.get("kodik_id"),
            "title": self.current_card.get("title"),
            "poster": self.current_card.get("poster"),
            "year": self.current_card.get("year"),
            "shikimori_id": self.current_card.get("shikimori_id", ""),
            "kinopoisk_id": self.current_card.get("kinopoisk_id", ""),
            "imdb_id": self.current_card.get("imdb_id", ""),
            "mdl_id": self.current_card.get("mdl_id", ""),
            "translation_id": tr.get("translation_id"),
            "translation_title": tr.get("translation_title"),
            "season": int(self.current_ep.get("season") or 0),
            "episode": int(self.current_ep.get("episode") or 1),
            "time": t_val,
            "duration": int(self.last_dur_sec or 0),
            "is_offline": is_offline,
            "offline_path": self.current_ep.get("url", "") if is_offline else "",
        }
        self.storage.save_history_entry(entry)

    def _toggle_bookmark(self, e):
        if not self.current_card:
            return
        res = self.storage.toggle_bookmark(self.current_card)
        saved = bool(res["saved"])
        self._toast("Добавлено в закладки" if saved else "Удалено из закладок")
        if isinstance(e.control, ft.IconButton):
            e.control.icon = ft.Icons.BOOKMARK if saved else ft.Icons.BOOKMARK_BORDER
            e.control.icon_color = AMBER if saved else TEXT_DIM
            try:
                e.control.update()
                return
            except Exception:
                pass
        self._rebuild_ui()

    def _enqueue_episodes(self, eps: list):
        if not self.current_card or not eps:
            return
        tr = self._current_tr()
        tr_title = tr.get("translation_title", "") if tr else ""
        is_serial = bool(tr.get("is_serial")) if tr else False
        q_pref = self.current_quality or self.storage.get_settings().get("default_quality", "max")
        payload = []
        for ep in eps:
            payload.append(
                {
                    "title": self.current_card.get("title", "Видео"),
                    "translation": tr_title,
                    "embed_url": ep["url"],
                    "quality": q_pref,
                    "season": ep.get("season", 0),
                    "episode": ep.get("episode", 1),
                    "is_serial": is_serial,
                }
            )
        self.downloader.add_downloads(payload)
        self._update_dl_badges(self.downloader.active_count())
        self._toast(f"Добавлено в загрузки: {len(payload)}", "#14532d")

    def _download_current_ep(self):
        if self.current_ep:
            self._enqueue_episodes([self.current_ep])

    def _download_selected_or_season(self, e):
        season = self._current_season()
        if not season:
            return
        eps = season.get("episodes") or []
        if self.selected_eps:
            chosen = [
                {"season": season["season"], "episode": ep["episode"], "url": ep["url"]}
                for ep in eps
                if f"{season['season']}:{ep['episode']}" in self.selected_eps
            ]
        else:
            chosen = [{"season": season["season"], "episode": ep["episode"], "url": ep["url"]} for ep in eps]
        self._enqueue_episodes(chosen)

    async def _export_selected_or_season(self):
        season = self._current_season()
        if not season:
            return
        eps = season.get("episodes") or []
        if self.selected_eps:
            chosen = [
                {"season": season["season"], "episode": ep["episode"], "url": ep["url"]}
                for ep in eps
                if f"{season['season']}:{ep['episode']}" in self.selected_eps
            ]
        else:
            chosen = [{"season": season["season"], "episode": ep["episode"], "url": ep["url"]} for ep in eps]
        await self._export_links(chosen)

    async def _export_links(self, eps: list):
        if not eps:
            return
        self._toast(f"Извлечение ссылок ({len(eps)})...")
        q_pref = self.storage.get_settings().get("default_quality", "max")
        lines = []
        for ep in eps:
            try:
                info = await self.client.extract_video_links(ep["url"])
                chosen = choose_quality(info["qualities"], q_pref)
                if chosen:
                    tag = f"S{ep['season']:02d}E{ep['episode']:02d}" if ep.get("season") else f"E{ep['episode']:02d}"
                    lines.append(f"{tag} [{chosen['label']}]: {chosen['url']}")
            except Exception as ex:
                lines.append(f"E{ep.get('episode', 1)}: Ошибка ({ex})")
        result_text = "\n".join(lines)
        txt_box = ft.TextField(
            value=result_text,
            multiline=True,
            min_lines=6,
            max_lines=14,
            read_only=True,
            text_size=11,
            bgcolor=BG,
            border=INPUT_BORDER,
        )
        dlg = ft.AlertDialog(
            modal=False,
            bgcolor=BG_ELEV,
            title=ft.Text("Прямые ссылки M3U8", size=16, weight=ft.FontWeight.W_700, color=TEXT),
            content=ft.Container(width=460, content=txt_box),
            actions=[
                ft.Button(
                    "Копировать всё",
                    bgcolor=ACCENT,
                    color="#ffffff",
                    on_click=lambda e: self.page.run_task(self._copy_text, result_text, "Ссылки скопированы"),
                ),
                ft.TextButton("Закрыть", on_click=lambda e: self.page.pop_dialog()),
            ],
        )
        self.page.show_dialog(dlg)

    async def _copy_text(self, text: str, ok_msg: str):
        try:
            await ft.Clipboard().set(text)
            self._toast(ok_msg, "#14532d")
        except Exception as e:
            self._toast(f"Не удалось скопировать: {e}", "#7f1d1d")

    def _set_dl_subtab(self, subtab: str):
        if self.dl_subtab == subtab:
            return
        self.dl_subtab = subtab
        self._rebuild_ui()

    def _build_downloads_view(self, is_land: bool, w: float) -> ft.Control:
        pad = 14 if is_land else 10
        dl_dir = self.storage.get_settings().get("download_dir", "")
        off_groups = scan_offline_library(self.storage)
        off_total = sum(g["count"] for g in off_groups)
        active_cnt = self.downloader.active_count()
        q_lbl = f"Очередь ({active_cnt})" if active_cnt > 0 else "Очередь"
        off_lbl = f"Офлайн ({off_total})" if off_total > 0 else "Офлайн"

        is_q = self.dl_subtab == "queue"
        seg_row = ft.Row(
            spacing=8,
            controls=[
                ft.Container(
                    bgcolor=ACCENT if is_q else BG_CARD,
                    border=ft.Border.all(1, ACCENT if is_q else BORDER),
                    border_radius=10,
                    padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                    ink=True,
                    on_click=lambda e: self._set_dl_subtab("queue"),
                    content=ft.Row(
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.DOWNLOADING, size=16, color="#ffffff" if is_q else TEXT_DIM),
                            ft.Text(q_lbl, size=12, weight=ft.FontWeight.W_600, color="#ffffff" if is_q else TEXT_DIM),
                        ],
                    ),
                ),
                ft.Container(
                    bgcolor=ACCENT if not is_q else BG_CARD,
                    border=ft.Border.all(1, ACCENT if not is_q else BORDER),
                    border_radius=10,
                    padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                    ink=True,
                    on_click=lambda e: self._set_dl_subtab("offline"),
                    content=ft.Row(
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.OFFLINE_PIN, size=16, color="#ffffff" if not is_q else GREEN),
                            ft.Text(off_lbl, size=12, weight=ft.FontWeight.W_600, color="#ffffff" if not is_q else TEXT),
                        ],
                    ),
                ),
            ],
        )

        if is_q:
            action_btns = [
                ft.OutlinedButton(
                    "Копировать путь",
                    icon=ft.Icons.FOLDER_COPY_OUTLINED,
                    on_click=lambda e: self.page.run_task(self._copy_text, dl_dir, "Путь скопирован"),
                ),
                ft.OutlinedButton(
                    "Очистить заверш.",
                    icon=ft.Icons.CLEANING_SERVICES,
                    on_click=self._clear_downloads,
                ),
            ]
        else:
            action_btns = [
                ft.OutlinedButton(
                    "Обновить список",
                    icon=ft.Icons.REFRESH,
                    on_click=lambda e: self._rebuild_ui(),
                ),
                ft.OutlinedButton(
                    "Копировать путь",
                    icon=ft.Icons.FOLDER_COPY_OUTLINED,
                    on_click=lambda e: self.page.run_task(self._copy_text, dl_dir, "Путь скопирован"),
                ),
            ]

        header = ft.Row(
            wrap=True,
            spacing=8,
            run_spacing=6,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Column(
                    spacing=2,
                    controls=[
                        ft.Text("Загрузки и офлайн", size=18, weight=ft.FontWeight.W_700, color=TEXT),
                        ft.Text(dl_dir, size=11, color=TEXT_DIM, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                ),
                ft.Row(wrap=True, spacing=6, run_spacing=6, controls=action_btns),
            ],
        )

        if is_q:
            self._dl_list_holder = ft.Container(
                expand=True,
                content=self._build_downloads_list_inner(),
            )
            body = self._dl_list_holder
        else:
            self._dl_list_holder = None
            body = self._build_offline_library_inner(off_groups)

        return ft.Container(
            expand=True,
            padding=ft.Padding.all(pad),
            content=ft.Column(expand=True, spacing=10, controls=[header, seg_row, body]),
        )

    def _build_offline_library_inner(self, groups: list) -> ft.Control:
        if not groups:
            return ft.Container(
                expand=True,
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.symmetric(horizontal=16),
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.OFFLINE_PIN_OUTLINED, size=48, color=TEXT_DIM),
                        ft.Text("Нет скачанных серий", size=15, weight=ft.FontWeight.W_600, color=TEXT),
                        ft.Text(
                            "Скачанные серии сохраняются в галерею и автоматически появляются здесь для просмотра без интернета",
                            size=12,
                            color=TEXT_DIM,
                            text_align=ft.TextAlign.CENTER,
                        ),
                    ],
                ),
            )

        hist_map = {h.get("group_key"): h for h in self.storage.get_history()}
        cards = []
        for grp in groups:
            g_key = f"offline:{grp['group_title']}"
            saved_h = hist_map.get(g_key)
            prog_map = (saved_h or {}).get("episodes_progress") or {}
            ep_rows = []
            for f in grp["files"]:
                ep_key = f"{int(f.get('season') or 0)}:{int(f.get('episode') or 0)}"
                ep_prog = prog_map.get(ep_key) or {}
                t_sec = int(ep_prog.get("time") or 0)
                sub_parts = [format_bytes(f["size"])]
                if f.get("quality"):
                    sub_parts.append(f["quality"])
                if t_sec > 5:
                    sub_parts.append(f"остановлено на {format_time(t_sec)}")
                ep_rows.append(
                    ft.Container(
                        bgcolor=BG_ELEV,
                        border=ft.Border.all(1, GREEN if t_sec > 5 else BORDER),
                        border_radius=8,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                        ink=True,
                        on_click=lambda e, g=grp, fe=f: self.page.run_task(self._open_offline_player, g, fe),
                        content=ft.Row(
                            spacing=8,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Icon(ft.Icons.PLAY_CIRCLE_FILLED, size=22, color=ACCENT),
                                ft.Column(
                                    expand=True,
                                    spacing=1,
                                    controls=[
                                        ft.Text(f["ep_label"], size=13, weight=ft.FontWeight.W_600, color=TEXT, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                        ft.Text(" · ".join(sub_parts), size=11, color=TEXT_DIM, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                    ],
                                ),
                                ft.IconButton(
                                    icon=ft.Icons.DELETE_OUTLINE,
                                    icon_color=RED,
                                    icon_size=19,
                                    tooltip="Удалить файл с устройства",
                                    on_click=lambda e, fe=f: self._confirm_delete_offline(fe),
                                ),
                            ],
                        ),
                    )
                )

            cards.append(
                ft.Container(
                    bgcolor=BG_CARD,
                    border=ft.Border.all(1, BORDER),
                    border_radius=12,
                    padding=ft.Padding.all(10),
                    content=ft.Column(
                        spacing=8,
                        controls=[
                            ft.Row(
                                spacing=8,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Icon(ft.Icons.FOLDER_OUTLINED, size=22, color=GREEN),
                                    ft.Column(
                                        expand=True,
                                        spacing=1,
                                        controls=[
                                            ft.Text(grp["group_title"], size=14, weight=ft.FontWeight.W_700, color=TEXT, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                                            ft.Text(f"{grp['count']} сер. · {format_bytes(grp['total_size'])}", size=11, color=TEXT_DIM),
                                        ],
                                    ),
                                    ft.Button(
                                        "Смотреть",
                                        icon=ft.Icons.PLAY_ARROW,
                                        bgcolor=ACCENT,
                                        color="#ffffff",
                                        on_click=lambda e, g=grp: self.page.run_task(self._open_offline_player, g, None),
                                    ),
                                ],
                            ),
                            ft.Column(spacing=6, controls=ep_rows),
                        ],
                    ),
                )
            )
        return ft.ListView(expand=True, spacing=10, controls=cards)

    def _confirm_delete_offline(self, file_entry: dict):
        def _do_delete(e):
            self.page.pop_dialog()
            path = file_entry.get("path") or ""
            try:
                if path and os.path.exists(path):
                    os.remove(path)
                    parent = Path(path).parent
                    try:
                        if parent.is_dir() and not any(parent.iterdir()):
                            parent.rmdir()
                    except OSError:
                        pass
                self._toast("Файл удалён")
            except OSError as ex:
                self._toast(f"Не удалось удалить: {ex}", "#7f1d1d")
            self._rebuild_ui()

        dlg = ft.AlertDialog(
            modal=True,
            bgcolor=BG_ELEV,
            title=ft.Text("Удалить скачанный файл?", size=15, weight=ft.FontWeight.W_700, color=TEXT),
            content=ft.Text(
                f"{file_entry.get('ep_label', '')}\n{file_entry.get('filename', '')} ({format_bytes(file_entry.get('size', 0))})",
                size=12,
                color=TEXT_DIM,
            ),
            actions=[
                ft.TextButton("Отмена", on_click=lambda e: self.page.pop_dialog()),
                ft.Button("Удалить", bgcolor=RED, color="#ffffff", on_click=_do_delete),
            ],
        )
        self.page.show_dialog(dlg)

    async def _open_offline_player(self, group: dict, file_entry: dict = None, seek_override: int = None):
        files = group.get("files") or []
        if not files:
            self._toast("Файлы не найдены", "#7f1d1d")
            return
        await self._cleanup_player(save_progress=True)
        self.prev_tab = self.active_tab
        self.in_detail = True
        self.detail_loading = False
        self.select_mode = False
        self.selected_eps.clear()
        self.show_all_translations = False
        self.player_loading = False
        self.player_error = ""
        self.player_info_text = ""

        by_season = {}
        for f in files:
            by_season.setdefault(int(f.get("season") or 0), []).append(f)
        seasons = []
        path_to_loc = {}
        for s_idx, s_num in enumerate(sorted(by_season.keys())):
            used = set()
            s_eps = []
            for idx, f in enumerate(by_season[s_num], start=1):
                ep_n = int(f.get("episode") or 0)
                if ep_n <= 0 or ep_n in used:
                    ep_n = idx
                    while ep_n in used:
                        ep_n += 1
                used.add(ep_n)
                ep_obj = {
                    "episode": ep_n,
                    "url": f["path"],
                    "label": f["ep_label"],
                    "size": f["size"],
                    "quality": f.get("quality") or "",
                    "filename": f.get("filename") or "",
                }
                s_eps.append(ep_obj)
                path_to_loc[os.path.normpath(f["path"])] = (s_idx, s_num, ep_obj)
            seasons.append(
                {
                    "season": s_num,
                    "title": f"Сезон {s_num}" if s_num > 0 else "Скачанные серии",
                    "episodes": s_eps,
                }
            )

        grp_title = group.get("group_title") or "Офлайн"
        self.current_card = {
            "group_key": f"offline:{grp_title}",
            "kodik_id": f"offline:{grp_title}",
            "title": grp_title,
            "title_orig": f"Офлайн · {len(files)} файл. · {format_bytes(group.get('total_size', 0))}",
            "poster": "",
            "year": 0,
            "is_serial": True,
            "is_offline": True,
            "translations_loaded": True,
            "translations": [
                {
                    "kodik_id": f"offline:{grp_title}",
                    "translation_id": 0,
                    "translation_title": "Офлайн",
                    "translation_type": "voice",
                    "episodes_count": len(files),
                    "is_serial": True,
                    "seasons": seasons,
                }
            ],
        }
        self.current_tr_idx = 0
        self.current_season_idx = 0
        self.current_ep = None

        target_loc = None
        if file_entry and file_entry.get("path"):
            target_loc = path_to_loc.get(os.path.normpath(file_entry["path"]))
        if target_loc is None:
            saved_h = self._find_history_for_card(self.current_card)
            if saved_h and saved_h.get("offline_path"):
                target_loc = path_to_loc.get(os.path.normpath(saved_h["offline_path"]))
            if target_loc is None and saved_h:
                for si, s in enumerate(seasons):
                    if s["season"] == int(saved_h.get("season") or 0):
                        ep_m = next((x for x in s["episodes"] if x["episode"] == int(saved_h.get("episode") or 1)), None)
                        if ep_m:
                            target_loc = (si, s["season"], ep_m)
                            break
        if target_loc is None:
            target_loc = (0, seasons[0]["season"], seasons[0]["episodes"][0])

        s_idx, s_num, ep_obj = target_loc
        self.current_season_idx = s_idx
        seek = int(seek_override) if seek_override is not None else self._saved_ep_time(self.current_card, s_num, ep_obj["episode"])
        await self._play_episode(s_num, ep_obj["episode"], ep_obj["url"], seek)

    async def _play_completed_download(self, file_path: str, fallback_title: str):
        norm = os.path.normpath(file_path)
        for grp in scan_offline_library(self.storage):
            for f in grp["files"]:
                if os.path.normpath(f["path"]) == norm:
                    await self._open_offline_player(grp, f)
                    return
        if os.path.exists(file_path):
            st = os.stat(file_path)
            entry = {
                "path": norm,
                "filename": os.path.basename(norm),
                "title": fallback_title,
                "group_title": fallback_title,
                "translation": "",
                "quality": "",
                "season": 0,
                "episode": 1,
                "ep_label": fallback_title,
                "size": st.st_size,
                "mtime": int(st.st_mtime),
            }
            grp = {
                "group_title": fallback_title,
                "count": 1,
                "total_size": st.st_size,
                "latest_mtime": int(st.st_mtime),
                "files": [entry],
            }
            await self._open_offline_player(grp, entry)
        else:
            self._toast("Файл не найден на устройстве", "#7f1d1d")

    def _dl_task_actions(self, t: dict, ep_part: str) -> list:
        st = t["status"]
        acts = []
        if st in ("downloading", "queued", "resolving"):
            acts.append(ft.OutlinedButton("Пауза", on_click=lambda e, tid=t["id"]: self._dl_action(tid, "pause")))
            acts.append(ft.OutlinedButton("Отмена", on_click=lambda e, tid=t["id"]: self._dl_action(tid, "cancel")))
        elif st == "paused":
            acts.append(ft.Button("Продолжить", bgcolor=ACCENT, color="#ffffff", on_click=lambda e, tid=t["id"]: self._dl_action(tid, "resume")))
            acts.append(ft.OutlinedButton("Отмена", on_click=lambda e, tid=t["id"]: self._dl_action(tid, "cancel")))
        elif st == "completed":
            if t.get("output_path") and os.path.exists(t["output_path"]):
                acts.append(
                    ft.Button(
                        "Смотреть",
                        icon=ft.Icons.PLAY_ARROW,
                        bgcolor=ACCENT,
                        color="#ffffff",
                        on_click=lambda e, path=t["output_path"], name=t["title"] + ep_part: self.page.run_task(self._play_completed_download, path, name),
                    )
                )
            acts.append(ft.IconButton(icon=ft.Icons.CLOSE, icon_color=TEXT_DIM, tooltip="Убрать из списка", on_click=lambda e, tid=t["id"]: self._dl_action(tid, "remove")))
        else:
            acts.append(ft.Button("Повторить", bgcolor=ACCENT, color="#ffffff", on_click=lambda e, tid=t["id"]: self._dl_action(tid, "retry")))
            acts.append(ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_color=RED, on_click=lambda e, tid=t["id"]: self._dl_action(tid, "remove")))
        return acts

    def _dl_format_meta(self, t: dict) -> str:
        st = t["status"]
        meta = [t.get("translation", ""), t.get("resolved_quality") or t.get("requested_quality", "")]
        if t.get("segments_total") and st != "completed":
            meta.append(f"{t['segments_done']}/{t['segments_total']} сегм.")
        if t.get("bytes_downloaded"):
            meta.append(format_bytes(t["bytes_downloaded"]))
        if t.get("speed_bps"):
            meta.append(f"{format_bytes(t['speed_bps'])}/с")
        eta = format_eta(t.get("eta_sec", 0))
        if eta:
            meta.append(eta)
        return " · ".join(x for x in meta if x)

    def _make_dl_card_entry(self, t: dict) -> dict:
        st = t["status"]
        ep_part = f" · S{t['season']:02d}E{t['episode']:02d}" if (t["is_serial"] and t["episode"]) else ""
        st_color = GREEN if st == "completed" else (RED if st == "error" else (AMBER if st == "paused" else ACCENT))
        status_txt = ft.Text(f"{STATUS_LABELS.get(st, st)} · {t['progress']}%", size=11, weight=ft.FontWeight.W_600, color=st_color)
        bar = ft.ProgressBar(value=max(0.0, min(1.0, float(t["progress"]) / 100.0)), color=st_color, bgcolor=BG, border_radius=4)
        meta_txt = ft.Text(self._dl_format_meta(t), size=11, color=TEXT_DIM, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
        err_txt = ft.Text(t.get("error") or "", size=11, color=RED, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS, visible=bool(t.get("error")))
        path_txt = ft.Text(t.get("output_path") or "", size=10, color=TEXT_DIM, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, visible=bool(t.get("output_path") and st == "completed"))
        acts_row = ft.Row(wrap=True, spacing=6, run_spacing=6, controls=self._dl_task_actions(t, ep_part))
        card = ft.Container(
            key=f"dl_{t['id']}",
            bgcolor=BG_CARD,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.all(10),
            content=ft.Column(
                spacing=6,
                controls=[
                    ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text(t["title"] + ep_part, size=13, weight=ft.FontWeight.W_600, color=TEXT, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                            status_txt,
                        ],
                    ),
                    bar,
                    meta_txt,
                    err_txt,
                    path_txt,
                    acts_row,
                ],
            ),
        )
        return {
            "card": card,
            "ep_part": ep_part,
            "status_txt": status_txt,
            "bar": bar,
            "meta_txt": meta_txt,
            "err_txt": err_txt,
            "path_txt": path_txt,
            "acts_row": acts_row,
            "last_sig": (st, t["progress"], meta_txt.value, t.get("error") or "", t.get("output_path") or ""),
            "last_status": st,
        }

    def _make_empty_downloads_box(self) -> ft.Container:
        return ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.DOWNLOAD_DONE, size=44, color=TEXT_DIM),
                    ft.Text("Очередь загрузок пуста", size=14, color=TEXT_DIM),
                    ft.Text("Откройте тайтл и нажмите «Скачать MP4»", size=12, color=TEXT_DIM),
                ],
            ),
        )

    def _build_downloads_list_inner(self) -> ft.Control:
        tasks = self.downloader.list_tasks()
        self._dl_card_refs = {}
        self._dl_rendered_ids = []
        if not tasks:
            self._dl_listview = None
            return self._make_empty_downloads_box()
        cards = []
        for t in tasks:
            entry = self._make_dl_card_entry(t)
            self._dl_card_refs[t["id"]] = entry
            self._dl_rendered_ids.append(t["id"])
            cards.append(entry["card"])
        self._dl_listview = ft.ListView(key="dl_listview", expand=True, spacing=8, controls=cards)
        return self._dl_listview

    def _sync_downloads_ui(self):
        if self._dl_list_holder is None:
            return
        tasks = self.downloader.list_tasks()
        ids = [t["id"] for t in tasks]
        if not tasks:
            if self._dl_listview is not None or self._dl_rendered_ids:
                self._dl_listview = None
                self._dl_card_refs = {}
                self._dl_rendered_ids = []
                self._dl_list_holder.content = self._make_empty_downloads_box()
                try:
                    self._dl_list_holder.update()
                except Exception:
                    pass
            return

        if self._dl_listview is None:
            self._dl_list_holder.content = self._build_downloads_list_inner()
            try:
                self._dl_list_holder.update()
            except Exception:
                pass
            return

        if ids != self._dl_rendered_ids:
            new_controls = []
            new_refs = {}
            for t in tasks:
                tid = t["id"]
                if tid in self._dl_card_refs:
                    new_refs[tid] = self._dl_card_refs[tid]
                else:
                    new_refs[tid] = self._make_dl_card_entry(t)
                new_controls.append(new_refs[tid]["card"])
            self._dl_card_refs = new_refs
            self._dl_rendered_ids = ids
            self._dl_listview.controls = new_controls
            try:
                self._dl_listview.update()
            except Exception:
                pass

        for t in tasks:
            ref = self._dl_card_refs.get(t["id"])
            if not ref:
                continue
            st = t["status"]
            meta_str = self._dl_format_meta(t)
            err_str = t.get("error") or ""
            path_str = t.get("output_path") or ""
            sig = (st, t["progress"], meta_str, err_str, path_str)
            if sig == ref["last_sig"]:
                continue
            st_color = GREEN if st == "completed" else (RED if st == "error" else (AMBER if st == "paused" else ACCENT))
            ref["status_txt"].value = f"{STATUS_LABELS.get(st, st)} · {t['progress']}%"
            ref["status_txt"].color = st_color
            ref["bar"].value = max(0.0, min(1.0, float(t["progress"]) / 100.0))
            ref["bar"].color = st_color
            ref["meta_txt"].value = meta_str
            ref["err_txt"].value = err_str
            ref["err_txt"].visible = bool(err_str)
            ref["path_txt"].value = path_str
            ref["path_txt"].visible = bool(path_str and st == "completed")
            if st != ref["last_status"]:
                ref["acts_row"].controls = self._dl_task_actions(t, ref["ep_part"])
                ref["last_status"] = st
            ref["last_sig"] = sig
            try:
                ref["card"].update()
            except Exception:
                pass

    def _dl_action(self, task_id: str, action: str):
        fn = getattr(self.downloader, action, None)
        if fn:
            fn(task_id)
        self._update_dl_badges(self.downloader.active_count())
        self._sync_downloads_ui()

    def _clear_downloads(self, e):
        self.downloader.clear_finished()
        self._update_dl_badges(self.downloader.active_count())
        self._sync_downloads_ui()

    def _build_history_view(self, is_land: bool, w: float) -> ft.Control:
        pad = 14 if is_land else 10
        items = self.storage.get_history()
        header = ft.Row(
            wrap=True,
            spacing=8,
            run_spacing=6,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Text(f"История просмотров ({len(items)})", size=18, weight=ft.FontWeight.W_700, color=TEXT),
                ft.OutlinedButton("Очистить всё", icon=ft.Icons.DELETE_SWEEP, on_click=self._clear_history, visible=bool(items)),
            ],
        )

        if not items:
            body = ft.Container(
                expand=True,
                alignment=ft.Alignment.CENTER,
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.HISTORY, size=44, color=TEXT_DIM),
                        ft.Text("История пуста", size=14, color=TEXT_DIM),
                    ],
                ),
            )
        else:
            rows = []
            for h in items:
                s_num = int(h.get("season") or 0)
                ep_num = int(h.get("episode") or 1)
                ep_lbl = f"S{s_num:02d}E{ep_num:02d}" if s_num else f"Серия {ep_num}"
                t_sec = int(h.get("time") or 0)
                d_sec = int(h.get("duration") or 0)
                time_lbl = f"{format_time(t_sec)} / {format_time(d_sec)}" if d_sec else (format_time(t_sec) if t_sec else "")
                pct = (t_sec / d_sec) if d_sec > 0 else 0.0
                poster_cached = self.poster_cache.get_cached(_card_key(h))
                poster = poster_cached or h.get("poster") or ""
                thumb_img = (
                    ft.Image(
                        src=poster,
                        fit=ft.BoxFit.COVER,
                        cache_width=120,
                        error_content=ft.Image(src="logo.png", fit=ft.BoxFit.COVER),
                    )
                    if poster
                    else ft.Image(src="logo.png", fit=ft.BoxFit.COVER)
                )
                thumb = ft.Container(
                    width=54,
                    height=76,
                    bgcolor=BG_ELEV,
                    border_radius=8,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                    content=thumb_img,
                )
                if not poster_cached and h.get("poster"):
                    self._pending_posters.append((thumb, _card_key(h), [h["poster"]]))
                sub_txt = " · ".join(x for x in (h.get("translation_title", ""), ep_lbl, time_lbl) if x)
                rows.append(
                    ft.Container(
                        bgcolor=BG_CARD,
                        border=ft.Border.all(1, BORDER),
                        border_radius=12,
                        padding=ft.Padding.all(8),
                        ink=True,
                        on_click=lambda e, item=h: self.page.run_task(self._resume_from_history, item),
                        content=ft.Row(
                            spacing=10,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                thumb,
                                ft.Column(
                                    expand=True,
                                    spacing=4,
                                    controls=[
                                        ft.Text(h.get("title") or "Тайтл", size=13, weight=ft.FontWeight.W_600, color=TEXT, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                                        ft.Text(sub_txt, size=11, color=TEXT_DIM, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                        ft.ProgressBar(value=max(0.0, min(1.0, pct)), color=ACCENT, bgcolor=BG, border_radius=3, visible=d_sec > 0),
                                    ],
                                ),
                                ft.IconButton(
                                    icon=ft.Icons.DELETE_OUTLINE,
                                    icon_color=RED,
                                    tooltip="Удалить из истории (вместе с таймкодами)",
                                    on_click=lambda e, k=_card_key(h): self._remove_history(k),
                                ),
                            ],
                        ),
                    )
                )
            body = ft.ListView(expand=True, spacing=8, controls=rows)

        return ft.Container(
            expand=True,
            padding=ft.Padding.all(pad),
            content=ft.Column(expand=True, spacing=10, controls=[header, body]),
        )

    async def _resume_from_history(self, h: dict):
        if h.get("is_offline") or (h.get("group_key") or "").startswith("offline:"):
            off_path = h.get("offline_path") or ""
            g_title = (h.get("title") or "").strip()
            for grp in scan_offline_library(self.storage):
                if off_path:
                    for f in grp["files"]:
                        if os.path.normpath(f["path"]) == os.path.normpath(off_path):
                            await self._open_offline_player(grp, f, seek_override=int(h.get("time") or 0))
                            return
                if grp["group_title"] == g_title:
                    await self._open_offline_player(grp, None, seek_override=int(h.get("time") or 0))
                    return
            if off_path and os.path.exists(off_path):
                await self._play_completed_download(off_path, g_title or "Офлайн")
                return
            self._toast("Локальный файл больше не найден на устройстве", "#7f1d1d")
            return
        card = {
            "group_key": h.get("group_key"),
            "kodik_id": h.get("kodik_id"),
            "title": h.get("title"),
            "poster": h.get("poster"),
            "year": h.get("year"),
            "shikimori_id": h.get("shikimori_id", ""),
            "kinopoisk_id": h.get("kinopoisk_id", ""),
            "imdb_id": h.get("imdb_id", ""),
            "mdl_id": h.get("mdl_id", ""),
            "is_serial": True,
            "translations": [],
            "translations_loaded": False,
        }
        resume = {
            "kodik_id": h.get("kodik_id"),
            "translation_id": h.get("translation_id"),
            "season": int(h.get("season") or 0),
            "episode": int(h.get("episode") or 1),
            "time": int(h.get("time") or 0),
        }
        await self._open_detail(card, resume_opts=resume)

    def _remove_history(self, key: str):
        self.storage.remove_history_entry(key)
        self._rebuild_ui()

    def _clear_history(self, e):
        self.storage.clear_history()
        self._rebuild_ui()

    def _build_bookmarks_view(self, is_land: bool, w: float) -> ft.Control:
        pad = 14 if is_land else 10
        items = self.storage.get_bookmarks()
        header = ft.Text(f"Закладки ({len(items)})", size=18, weight=ft.FontWeight.W_700, color=TEXT)
        if not items:
            body = ft.Container(
                expand=True,
                alignment=ft.Alignment.CENTER,
                content=ft.Column(
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.BOOKMARK_BORDER, size=44, color=TEXT_DIM),
                        ft.Text("Закладок пока нет", size=14, color=TEXT_DIM),
                    ],
                ),
            )
        else:
            body = self._build_poster_grid(items, is_land, w)
        return ft.Container(
            expand=True,
            padding=ft.Padding.all(pad),
            content=ft.Column(expand=True, spacing=10, controls=[header, body]),
        )

    def _build_transfer_view(self, is_land: bool, w: float) -> ft.Control:
        pad = 14 if is_land else 10
        counts = self.storage.get_transfer_counts()

        stats_banner = ft.Container(
            bgcolor=BG_ELEV,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            content=ft.Text(
                f"Сейчас на устройстве: {counts['history_count']} в истории · {counts['bookmarks_count']} в закладках",
                size=13,
                weight=ft.FontWeight.W_600,
                color=TEXT,
            ),
        )

        def _toggle_exp_h(e):
            self.tr_exp_history = bool(e.control.value)

        def _toggle_exp_b(e):
            self.tr_exp_bookmarks = bool(e.control.value)

        def _toggle_imp_h(e):
            self.tr_imp_history = bool(e.control.value)
            if self.tr_pending_raw is not None:
                self._refresh_transfer_preview()

        def _toggle_imp_b(e):
            self.tr_imp_bookmarks = bool(e.control.value)
            if self.tr_pending_raw is not None:
                self._refresh_transfer_preview()

        def _toggle_imp_prefer(e):
            self.tr_imp_prefer = bool(e.control.value)
            if self.tr_pending_raw is not None:
                self._refresh_transfer_preview()

        exp_controls = [
            ft.Text("Экспорт в JSON", size=15, weight=ft.FontWeight.W_700, color=TEXT),
            ft.Text(
                "Сохраняет историю (тайтлы, озвучки и таймкоды серий) и закладки в файл TitleDownloader_ГГГГММДД_ЧЧММСС.json. Настройки и локальные файлы не выгружаются.",
                size=12,
                color=TEXT_DIM,
            ),
            ft.Switch(
                label="История просмотров (тайтлы, озвучки, таймкоды)",
                value=self.tr_exp_history,
                active_color=ACCENT,
                on_change=_toggle_exp_h,
            ),
            ft.Switch(
                label="Закладки (избранное)",
                value=self.tr_exp_bookmarks,
                active_color=ACCENT,
                on_change=_toggle_exp_b,
            ),
            ft.Row(
                wrap=True,
                spacing=8,
                run_spacing=8,
                controls=[
                    ft.Button(
                        "Сохранить JSON-файл...",
                        icon=ft.Icons.UPLOAD_FILE,
                        bgcolor=ACCENT,
                        color="#ffffff",
                        disabled=self.tr_busy,
                        on_click=lambda e: self.page.run_task(self._export_transfer_dialog),
                    ),
                    ft.OutlinedButton(
                        "В папку загрузок",
                        icon=ft.Icons.DOWNLOAD,
                        disabled=self.tr_busy,
                        on_click=lambda e: self.page.run_task(self._export_transfer_quick),
                    ),
                ],
            ),
        ]
        if self.tr_export_note:
            exp_controls.append(
                ft.Container(
                    bgcolor=GREEN_SOFT,
                    border=ft.Border.all(1, GREEN),
                    border_radius=10,
                    padding=ft.Padding.all(10),
                    content=ft.Text(self.tr_export_note, size=12, color=TEXT, selectable=True),
                )
            )

        p_exp = ft.Container(
            bgcolor=BG_ELEV,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.all(14),
            expand=is_land and w >= 900,
            content=ft.Column(spacing=10, controls=exp_controls),
        )

        imp_controls = [
            ft.Text("Импорт из JSON", size=15, weight=ft.FontWeight.W_700, color=TEXT),
            ft.Text(
                "Существующие тайтлы на этом устройстве не удаляются. При совпадении тайтла по умолчанию побеждает больший прогресс (новая серия и озвучка перекрывают старую).",
                size=12,
                color=TEXT_DIM,
            ),
            ft.Button(
                "Выбрать JSON-файл",
                icon=ft.Icons.FOLDER_OPEN,
                bgcolor=BG_CARD,
                color=TEXT,
                disabled=self.tr_busy,
                on_click=lambda e: self.page.run_task(self._pick_transfer_file),
            ),
            ft.Switch(
                label="Применить историю просмотров",
                value=self.tr_imp_history,
                active_color=ACCENT,
                on_change=_toggle_imp_h,
            ),
            ft.Switch(
                label="Применить закладки",
                value=self.tr_imp_bookmarks,
                active_color=ACCENT,
                on_change=_toggle_imp_b,
            ),
            ft.Switch(
                label="При совпадении всегда брать серию и озвучку из файла",
                value=self.tr_imp_prefer,
                active_color=ACCENT,
                on_change=_toggle_imp_prefer,
            ),
        ]

        if self.tr_pending_preview is not None:
            p = self.tr_pending_preview
            exp_ts = int(p.get("exported_at") or 0)
            dt_part = f" (от {time.strftime('%d.%m.%Y %H:%M', time.localtime(exp_ts))})" if exp_ts > 0 else ""
            det_lines = []
            if self.tr_imp_history:
                det_lines.append(
                    f"История в файле: {p['file_history_count']} · новых: +{p['history_added']}, обновится: {p['history_updated']}, без изменений: {p['history_unchanged']} (итого: {p['total_history_after']})"
                )
            else:
                det_lines.append(f"История в файле: {p['file_history_count']} (пропущена)")
            if self.tr_imp_bookmarks:
                det_lines.append(
                    f"Закладки в файле: {p['file_bookmarks_count']} · новых: +{p['bookmarks_added']}, уже есть: {p['bookmarks_existing']} (итого: {p['total_bookmarks_after']})"
                )
            else:
                det_lines.append(f"Закладки в файле: {p['file_bookmarks_count']} (пропущены)")

            imp_controls.append(
                ft.Container(
                    bgcolor=BG,
                    border=ft.Border.all(1, BORDER),
                    border_radius=10,
                    padding=ft.Padding.all(12),
                    content=ft.Column(
                        spacing=8,
                        controls=[
                            ft.Text(f"Файл: {self.tr_pending_name}{dt_part}", size=13, weight=ft.FontWeight.W_700, color=TEXT),
                            ft.Text("\n".join(det_lines), size=12, color=TEXT_DIM),
                            ft.Container(
                                bgcolor=GREEN_SOFT,
                                border=ft.Border.all(1, GREEN),
                                border_radius=8,
                                padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                                content=ft.Text("Ни один существующий тайтл не будет удалён", size=12, weight=ft.FontWeight.W_600, color=TEXT),
                            ),
                            ft.Row(
                                wrap=True,
                                spacing=8,
                                run_spacing=8,
                                controls=[
                                    ft.Button(
                                        "Применить перенос",
                                        icon=ft.Icons.CHECK,
                                        bgcolor=GREEN,
                                        color=GREEN_BTN_FG,
                                        disabled=self.tr_busy or (not self.tr_imp_history and not self.tr_imp_bookmarks),
                                        on_click=lambda e: self._apply_transfer_import(),
                                    ),
                                    ft.OutlinedButton(
                                        "Отмена",
                                        disabled=self.tr_busy,
                                        on_click=lambda e: self._cancel_transfer_pending(),
                                    ),
                                ],
                            ),
                        ],
                    ),
                )
            )

        if self.tr_import_note:
            imp_controls.append(
                ft.Container(
                    bgcolor=GREEN_SOFT,
                    border=ft.Border.all(1, GREEN),
                    border_radius=10,
                    padding=ft.Padding.all(10),
                    content=ft.Text(self.tr_import_note, size=12, color=TEXT),
                )
            )

        p_imp = ft.Container(
            bgcolor=BG_ELEV,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.all(14),
            expand=is_land and w >= 900,
            content=ft.Column(spacing=10, controls=imp_controls),
        )

        if is_land and w >= 900:
            panels = ft.Row(spacing=12, vertical_alignment=ft.CrossAxisAlignment.START, controls=[p_exp, p_imp])
        else:
            panels = ft.Column(spacing=12, controls=[p_exp, p_imp])

        return ft.Container(
            expand=True,
            padding=ft.Padding.all(pad),
            content=ft.Column(
                expand=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=12,
                controls=[
                    ft.Text("Перенос данных (JSON)", size=18, weight=ft.FontWeight.W_700, color=TEXT),
                    stats_banner,
                    panels,
                    ft.Container(height=16),
                ],
            ),
        )

    def _build_transfer_export_bytes(self) -> tuple:
        payload = self.storage.export_transfer_data(
            include_history=self.tr_exp_history,
            include_bookmarks=self.tr_exp_bookmarks,
        )
        fname = make_transfer_filename(payload.get("exported_at"))
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        return payload, fname, raw

    async def _export_transfer_dialog(self):
        if not self.tr_exp_history and not self.tr_exp_bookmarks:
            self._toast("Выберите хотя бы историю или закладки", "#7f1d1d")
            return
        self.tr_busy = True
        self._rebuild_ui()
        try:
            payload, fname, raw = self._build_transfer_export_bytes()
            saved = await self.file_picker.save_file(
                dialog_title="Сохранить перенос TitleDownloader",
                file_name=fname,
                file_type=ft.FilePickerFileType.ANY,
                src_bytes=raw,
            )
            if saved:
                h_cnt = len(payload.get("history") or [])
                b_cnt = len(payload.get("bookmarks") or [])
                self.tr_export_note = f"Файл сохранён: {fname}\nВыгружено: история — {h_cnt}, закладки — {b_cnt}"
                self._toast(f"Экспорт сохранён: {fname}", "#14532d")
        except Exception:
            await self._export_transfer_quick(from_fallback=True)
            return
        finally:
            self.tr_busy = False
            self._rebuild_ui()

    async def _export_transfer_quick(self, from_fallback: bool = False):
        if not self.tr_exp_history and not self.tr_exp_bookmarks:
            self._toast("Выберите хотя бы историю или закладки", "#7f1d1d")
            return
        if not from_fallback:
            self.tr_busy = True
            self._rebuild_ui()
        try:
            payload, fname, raw = self._build_transfer_export_bytes()
            dl_dir = Path(self.storage.get_settings().get("download_dir") or get_default_downloads_dir())
            try:
                dl_dir.mkdir(parents=True, exist_ok=True)
                target = dl_dir / fname
                target.write_bytes(raw)
            except OSError:
                fallback_dir = Path(get_default_downloads_dir())
                fallback_dir.mkdir(parents=True, exist_ok=True)
                target = fallback_dir / fname
                target.write_bytes(raw)
            try:
                await self.pip_service.scan_media(str(target))
            except Exception:
                pass
            h_cnt = len(payload.get("history") or [])
            b_cnt = len(payload.get("bookmarks") or [])
            self.tr_export_note = f"Файл сохранён: {target.name}\nПуть: {target}\nВыгружено: история — {h_cnt}, закладки — {b_cnt}"
            self._toast(f"Сохранено: {target.name}", "#14532d")
        except Exception as e:
            self._toast(f"Ошибка сохранения: {e}", "#7f1d1d")
        finally:
            self.tr_busy = False
            self._rebuild_ui()

    async def _pick_transfer_file(self):
        self.tr_busy = True
        self._rebuild_ui()
        try:
            files = await self.file_picker.pick_files(
                dialog_title="Выберите JSON-файл переноса",
                file_type=ft.FilePickerFileType.ANY,
                allow_multiple=False,
                with_data=True,
            )
            if not files:
                return
            picked = files[0]
            raw_bytes = picked.bytes
            if raw_bytes is None and picked.path:
                raw_bytes = Path(picked.path).read_bytes()
            if not raw_bytes:
                raise ValueError("Не удалось прочитать содержимое файла")
            text = raw_bytes.decode("utf-8-sig")
            preview = self.storage.preview_transfer_data(
                text,
                include_history=self.tr_imp_history,
                include_bookmarks=self.tr_imp_bookmarks,
                prefer_import=self.tr_imp_prefer,
            )
            self.tr_pending_raw = text
            self.tr_pending_name = picked.name or "backup.json"
            self.tr_pending_preview = preview
            self.tr_import_note = ""
        except Exception as e:
            self.tr_pending_raw = None
            self.tr_pending_name = ""
            self.tr_pending_preview = None
            self._toast(str(e), "#7f1d1d")
        finally:
            self.tr_busy = False
            self._rebuild_ui()

    def _refresh_transfer_preview(self):
        if self.tr_pending_raw is None:
            return
        try:
            self.tr_pending_preview = self.storage.preview_transfer_data(
                self.tr_pending_raw,
                include_history=self.tr_imp_history,
                include_bookmarks=self.tr_imp_bookmarks,
                prefer_import=self.tr_imp_prefer,
            )
        except Exception as e:
            self.tr_pending_raw = None
            self.tr_pending_name = ""
            self.tr_pending_preview = None
            self._toast(str(e), "#7f1d1d")
        self._rebuild_ui()

    def _cancel_transfer_pending(self):
        self.tr_pending_raw = None
        self.tr_pending_name = ""
        self.tr_pending_preview = None
        self._rebuild_ui()

    def _apply_transfer_import(self):
        if self.tr_pending_raw is None:
            return
        if not self.tr_imp_history and not self.tr_imp_bookmarks:
            self._toast("Выберите хотя бы историю или закладки", "#7f1d1d")
            return
        try:
            res = self.storage.import_transfer_data(
                self.tr_pending_raw,
                include_history=self.tr_imp_history,
                include_bookmarks=self.tr_imp_bookmarks,
                prefer_import=self.tr_imp_prefer,
            )
            lines = [f"Перенос применён ({self.tr_pending_name}):"]
            if self.tr_imp_history:
                lines.append(f"• История: +{res['history_added']} новых, обновлено: {res['history_updated']}, сохранено уникальных: {res['history_kept']}")
            if self.tr_imp_bookmarks:
                lines.append(f"• Закладки: +{res['bookmarks_added']} новых, уже было: {res['bookmarks_existing']}, сохранено уникальных: {res['bookmarks_kept']}")
            self.tr_import_note = "\n".join(lines)
            self.tr_pending_raw = None
            self.tr_pending_name = ""
            self.tr_pending_preview = None
            self._toast("Перенос данных завершён", "#14532d")
        except Exception as e:
            self._toast(f"Ошибка импорта: {e}", "#7f1d1d")
        self._rebuild_ui()

    def _build_settings_view(self, is_land: bool, w: float) -> ft.Control:
        pad = 14 if is_land else 10
        p1 = ft.Container(
            bgcolor=BG_ELEV,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.all(14),
            expand=is_land and w >= 900,
            content=ft.Column(
                spacing=10,
                controls=[
                    ft.Text("Оформление, загрузки и воспроизведение", size=15, weight=ft.FontWeight.W_700, color=TEXT),
                    self.set_theme,
                    ft.Row(
                        spacing=6,
                        controls=[
                            self.set_dl_dir,
                            ft.IconButton(
                                icon=ft.Icons.RESTORE,
                                tooltip="Путь по умолчанию",
                                on_click=self._reset_dl_dir,
                            ),
                        ],
                    ),
                    ft.Row(wrap=True, spacing=8, run_spacing=8, controls=[self.set_def_q, self.set_max_dl, self.set_seg_conc]),
                    self.set_remux,
                    self.set_subfolders,
                    self.set_autonext,
                ],
            ),
        )

        p2 = ft.Container(
            bgcolor=BG_ELEV,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.all(14),
            expand=is_land and w >= 900,
            content=ft.Column(
                spacing=10,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                controls=[
                    ft.Text("Сеть и подключение", size=15, weight=ft.FontWeight.W_700, color=TEXT),
                    ft.Row(wrap=True, spacing=8, run_spacing=8, controls=[self.set_net_mode, self.set_mirror]),
                    self.set_proxy,
                    self.set_token,
                    ft.Row(
                        wrap=True,
                        spacing=8,
                        run_spacing=8,
                        controls=[
                            ft.Button(
                                "Сохранить настройки",
                                icon=ft.Icons.SAVE,
                                bgcolor=ACCENT,
                                color="#ffffff",
                                on_click=self._save_settings,
                            ),
                            ft.OutlinedButton(
                                "Проверка..." if self.diag_running else "Проверить подключение",
                                icon=ft.Icons.NETWORK_CHECK,
                                disabled=self.diag_running,
                                on_click=lambda e: self.page.run_task(self._run_diagnostics),
                            ),
                        ],
                    ),
                    ft.Container(
                        bgcolor=BG,
                        border=ft.Border.all(1, BORDER),
                        border_radius=8,
                        padding=ft.Padding.all(10),
                        visible=bool(self.diag_text),
                        content=ft.Text(self.diag_text, size=12, color=TEXT_DIM),
                    ),
                ],
            ),
        )

        if is_land and w >= 900:
            panels = ft.Row(
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.START,
                controls=[p1, p2],
            )
        else:
            panels = ft.Column(spacing=12, controls=[p1, p2])

        return ft.Container(
            expand=True,
            padding=ft.Padding.all(pad),
            content=ft.Column(
                expand=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=12,
                controls=[
                    ft.Text("Настройки", size=18, weight=ft.FontWeight.W_700, color=TEXT),
                    panels,
                    ft.Container(height=16),
                ],
            ),
        )

    def _reset_dl_dir(self, e):
        self.set_dl_dir.value = get_default_downloads_dir()
        self.page.update()

    def _save_settings(self, e=None):
        try:
            max_dl = max(1, min(4, int(self.set_max_dl.value or 2)))
        except ValueError:
            max_dl = 2
        try:
            seg_c = max(1, min(12, int(self.set_seg_conc.value or 6)))
        except ValueError:
            seg_c = 6
        patch = {
            "download_dir": (self.set_dl_dir.value or "").strip() or get_default_downloads_dir(),
            "default_quality": self.set_def_q.value or "max",
            "max_concurrent_downloads": max_dl,
            "segment_concurrency": seg_c,
            "remux_mp4": bool(self.set_remux.value),
            "create_subfolders": bool(self.set_subfolders.value),
            "auto_next_episode": bool(self.set_autonext.value),
            "network_mode": self.set_net_mode.value or "direct",
            "proxy_url": (self.set_proxy.value or "").strip(),
            "preferred_mirror": self.set_mirror.value or "auto",
            "api_token": (self.set_token.value or "").strip(),
            "theme_mode": "light" if self.set_theme.value == "light" else "dark",
        }
        self.theme_mode = patch["theme_mode"]
        apply_theme_palette(self.theme_mode)
        self.storage.update_settings(patch)
        self.client.clear_caches()
        self._apply_theme_to_page()
        self._toast("Настройки сохранены", "#14532d")

    async def _run_diagnostics(self):
        self._save_settings()
        self.diag_running = True
        self.diag_text = "Проверка подключения..."
        self._rebuild_ui()
        try:
            r = await self.client.test_connection()
            lines = [
                f"Режим сети: {r['network_mode']}",
                f"Каталог: {'OK' if r['api_ok'] else 'ОШИБКА: ' + r['api_error']}",
                f"Видеопоток: {'OK' if r['stream_ok'] else 'ОШИБКА: ' + r['stream_error']}",
                f"Качества: {', '.join(r['qualities_found'])}" if r.get("qualities_found") else "",
                f"Внешний IP: {r['detected_ip']}" if r.get("detected_ip") else "",
                f"Отклик: {r['latency_ms']} мс",
            ]
            self.diag_text = "\n".join(x for x in lines if x)
        except Exception as e:
            self.diag_text = f"Ошибка диагностики: {e}"
        finally:
            self.diag_running = False
            self._rebuild_ui()


async def main(page: ft.Page):
    app = TitleDownloaderApp(page)
    await app.start()


if __name__ == "__main__":
    ft.run(main, assets_dir="assets")
