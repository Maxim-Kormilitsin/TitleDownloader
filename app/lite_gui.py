import asyncio
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import quote

from app.config import DEFAULT_TOKEN, Storage, get_resource_path
from app.downloader import DownloadManager, choose_quality, get_ffmpeg_path
from app.kodik import KodikClient

TYPES_OPTIONS = [
    ("Аниме", "anime-serial,anime"),
    ("Все", ""),
    ("Аниме-сериалы", "anime-serial"),
    ("Аниме-фильмы", "anime"),
    ("Сериалы", "foreign-serial,russian-serial"),
    ("Фильмы", "foreign-movie,russian-movie"),
    ("Мультфильмы", "cartoon-serial,cartoon"),
]

MODE_OPTIONS = [
    ("Название", "title"),
    ("Shikimori ID", "shikimori"),
    ("Кинопоиск ID", "kinopoisk"),
    ("IMDb ID", "imdb"),
    ("Прямая ссылка", "url"),
]

SORT_OPTIONS = [
    ("По обновлению", "updated_at"),
    ("Рейтинг IMDb", "imdb_rating"),
    ("Рейтинг Кинопоиска", "kinopoisk_rating"),
    ("Рейтинг Shikimori", "shikimori_rating"),
    ("По году", "year"),
]

TR_TYPE_OPTIONS = [
    ("Любой перевод", ""),
    ("Только озвучка", "voice"),
    ("Только субтитры", "subtitles"),
]

QUALITY_OPTIONS = [
    ("Макс.", "max"),
    ("1080p", "1080"),
    ("720p", "720"),
    ("480p", "480"),
    ("360p", "360"),
]

NET_OPTIONS = [
    ("Прямое соединение (без системного прокси)", "direct"),
    ("Системный прокси Windows", "system"),
    ("Свой прокси (HTTP / SOCKS5)", "proxy"),
]

MIRROR_OPTIONS = [
    ("Авто (рекомендуется)", "auto"),
    ("Зеркало 1 (основное)", "kodikplayer.com"),
    ("Зеркало 2", "kodik.info"),
    ("Зеркало 3", "aniqit.com"),
]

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


def format_bytes(b: int) -> str:
    v = float(b or 0)
    if v < 1024:
        return f"{int(v)} Б"
    if v < 1024 * 1024:
        return f"{v / 1024:.1f} КБ"
    if v < 1024 * 1024 * 1024:
        return f"{v / (1024 * 1024):.1f} МБ"
    return f"{v / (1024 * 1024 * 1024):.2f} ГБ"


def format_eta(sec: int) -> str:
    s = max(0, int(sec or 0))
    if not s:
        return ""
    if s < 60:
        return f"~{s}с"
    return f"~{s // 60}м {s % 60}с"


def detect_external_player() -> str:
    candidates = [
        shutil.which("mpv"),
        shutil.which("vlc"),
        shutil.which("mpc-hc64"),
        shutil.which("mpc-hc"),
        shutil.which("PotPlayerMini64"),
        shutil.which("PotPlayerMini"),
        r"C:\Program Files\mpv\mpv.exe",
        r"C:\Program Files\VideoLAN\VLC\vlc.exe",
        r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe",
        r"C:\Program Files\MPC-HC\mpc-hc64.exe",
        r"C:\Program Files (x86)\MPC-HC\mpc-hc.exe",
        r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
        r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


class AsyncWorker:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.storage = Storage()
        self.kodik = KodikClient(self.storage)
        self.downloader = DownloadManager(self.storage, self.kodik)
        self._mini_server_port = 0
        self._mini_runner = None
        self.thread.start()
        self.submit(self._init_async())

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    async def _init_async(self):
        self.downloader.start()
        asyncio.create_task(self.kodik.warmup())

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    async def _ensure_mini_player_server(self) -> int:
        if self._mini_server_port:
            return self._mini_server_port
        from aiohttp import web
        from app.server import AppServer, find_free_port

        port = find_free_port(18820)
        srv = AppServer()
        srv.storage = self.storage
        srv.kodik = self.kodik
        srv.downloader = self.downloader
        runner = web.AppRunner(srv.app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        self._mini_runner = runner
        self._mini_server_port = port
        return port

    async def prepare_browser_play_url(self, stream_url: str, title: str, use_proxy: bool) -> str:
        port = await self._ensure_mini_player_server()
        play_src = f"http://127.0.0.1:{port}/api/hls/playlist?url={quote(stream_url, safe='')}" if use_proxy else stream_url
        html = (
            "<!DOCTYPE html><html lang='ru'><head><meta charset='utf-8'>"
            f"<title>{title}</title>"
            "<style>html,body{margin:0;height:100%;background:#000;overflow:hidden;display:flex;flex-direction:column}"
            "video{width:100%;height:100%;background:#000}</style></head><body>"
            "<video id='v' controls autoplay></video>"
            f"<script src='http://127.0.0.1:{port}/static/hls.min.js'></script>"
            "<script>"
            f"const s={play_src!r},fb='http://127.0.0.1:{port}/api/hls/playlist?url='+encodeURIComponent({stream_url!r});"
            "const v=document.getElementById('v');"
            "function go(u,isFb){if(window.Hls&&Hls.isSupported()){const h=new Hls({maxBufferLength:15,maxMaxBufferLength:30,backBufferLength:10});"
            "h.loadSource(u);h.attachMedia(v);h.on(Hls.Events.MANIFEST_PARSED,()=>v.play().catch(()=>{}));"
            "h.on(Hls.Events.ERROR,(_,d)=>{if(d.fatal&&!isFb){h.destroy();go(fb,true);}});}else{v.src=u;}}"
            "go(s,false);</script></body></html>"
        )
        tmp = Path(tempfile.gettempdir()) / "td_lite_player.html"
        tmp.write_text(html, encoding="utf-8")
        return tmp.as_uri()

    def stop(self):
        async def _shutdown():
            await self.downloader.stop()
            await self.kodik.close()
            if self._mini_runner:
                await self._mini_runner.cleanup()
        try:
            self.submit(_shutdown()).result(timeout=3)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)


class TitleDownloaderLiteApp:
    def __init__(self):
        if sys.platform == "win32":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TitleDownloader.Lite.1")
            except Exception:
                pass
        self.worker = AsyncWorker()
        self.root = tk.Tk()
        self.root.title("TitleDownloader Lite")
        self.root.geometry("1200x760")
        self.root.minsize(880, 560)
        self.root.configure(bg="#0b0e17")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._icon_photo = None
        self._brand_photo = None
        self._apply_window_icon()

        self.items = []
        self.next_page = ""
        self.catalog_mode = "list"
        self.current_card = None
        self.filtered_translations = []
        self.current_tr_index = 0
        self.current_season_index = 0
        self.current_episodes = []
        self.dl_tasks = []
        self.history_items = []
        self.bookmark_items = []
        self.search_seq = 0
        self.tr_seq = 0
        self.sort_manual = False

        self._setup_style()
        self._build_ui()
        self._load_settings_into_ui()
        self._refresh_history_bookmarks()
        self._fetch_catalog(append=False)
        self._poll_downloads()

    def _setup_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        bg = "#0b0e17"
        elev = "#131826"
        card = "#181f31"
        border = "#26314a"
        fg = "#eef2ff"
        dim = "#94a3b8"
        accent = "#6366f1"

        style.configure(".", background=bg, foreground=fg, fieldbackground=elev, bordercolor=border, font=("Segoe UI", 9))
        style.configure("TFrame", background=bg)
        style.configure("Panel.TFrame", background=elev)
        style.configure("TLabel", background=bg, foreground=fg)
        style.configure("Panel.TLabel", background=elev, foreground=fg)
        style.configure("Dim.TLabel", background=elev, foreground=dim)
        style.configure("Title.TLabel", background=elev, foreground=fg, font=("Segoe UI", 12, "bold"))
        style.configure("Header.TLabel", background=elev, foreground=fg, font=("Segoe UI", 10, "bold"))
        style.configure("TButton", background=card, foreground=fg, borderwidth=1, focusthickness=0, padding=(10, 5))
        style.map("TButton", background=[("active", "#232e48"), ("disabled", "#111624")], foreground=[("disabled", "#64748b")])
        style.configure("Primary.TButton", background=accent, foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=(12, 5))
        style.map("Primary.TButton", background=[("active", "#4f46e5"), ("disabled", "#312e81")])
        style.configure("TEntry", fieldbackground=elev, foreground=fg, insertcolor=fg, padding=5)
        style.configure("TCombobox", fieldbackground=elev, foreground=fg, background=card, arrowcolor=fg, padding=4)
        style.map("TCombobox", fieldbackground=[("readonly", elev)], selectbackground=[("readonly", accent)], selectforeground=[("readonly", "#fff")])
        style.configure("TCheckbutton", background=bg, foreground=fg)
        style.configure("Panel.TCheckbutton", background=elev, foreground=fg)
        style.configure("TNotebook", background=bg, borderwidth=0)
        style.configure("TNotebook.Tab", background=elev, foreground=dim, padding=(14, 7), font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab", background=[("selected", card)], foreground=[("selected", "#ffffff")])
        style.configure("Treeview", background=elev, foreground=fg, fieldbackground=elev, rowheight=26, borderwidth=1)
        style.configure("Treeview.Heading", background=card, foreground=fg, font=("Segoe UI", 9, "bold"), padding=(6, 5))
        style.map("Treeview", background=[("selected", accent)], foreground=[("selected", "#ffffff")])
        style.configure("TPanedwindow", background=bg)
        style.configure("Vertical.TScrollbar", background=card, troughcolor=bg, arrowcolor=dim)

    def _apply_window_icon(self):
        ico_path = get_resource_path("app", "assets", "icon.ico")
        png_path = get_resource_path("app", "assets", "icon_64.png")
        try:
            if ico_path.is_file():
                self.root.iconbitmap(default=str(ico_path))
        except Exception:
            pass
        try:
            if png_path.is_file():
                self._icon_photo = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, self._icon_photo)
        except Exception:
            pass
        if sys.platform == "win32" and ico_path.is_file():
            def _set_win32_icons():
                try:
                    self.root.update_idletasks()
                    u32 = ctypes.windll.user32
                    u32.GetParent.argtypes = [ctypes.c_void_p]
                    u32.GetParent.restype = ctypes.c_void_p
                    u32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
                    u32.LoadImageW.restype = ctypes.c_void_p
                    u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
                    u32.SendMessageW.restype = ctypes.c_ssize_t
                    hwnd = u32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                    h_big = u32.LoadImageW(None, str(ico_path), 1, 48, 48, 0x0010)
                    h_small = u32.LoadImageW(None, str(ico_path), 1, 16, 16, 0x0010)
                    if h_big:
                        u32.SendMessageW(hwnd, 0x0080, 1, h_big)
                    if h_small:
                        u32.SendMessageW(hwnd, 0x0080, 0, h_small)
                except Exception:
                    pass
            self.root.after(50, _set_win32_icons)

    def _build_ui(self):
        brand_bar = ttk.Frame(self.root, style="Panel.TFrame", padding=(10, 6))
        brand_bar.pack(fill=tk.X, padx=8, pady=(8, 0))
        logo_path = get_resource_path("app", "assets", "logo_36.png")
        try:
            if logo_path.is_file():
                self._brand_photo = tk.PhotoImage(file=str(logo_path))
                ttk.Label(brand_bar, image=self._brand_photo, style="Panel.TLabel").pack(side=tk.LEFT, padx=(0, 9))
        except Exception:
            pass
        brand_txt = ttk.Frame(brand_bar, style="Panel.TFrame")
        brand_txt.pack(side=tk.LEFT)
        ttk.Label(brand_txt, text="TitleDownloader Lite", style="Title.TLabel").pack(anchor="w")
        ttk.Label(brand_txt, text="Быстрый режим без WebView2", style="Dim.TLabel").pack(anchor="w")

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=(6, 4))

        self.tab_catalog = ttk.Frame(self.notebook)
        self.tab_downloads = ttk.Frame(self.notebook)
        self.tab_library = ttk.Frame(self.notebook)
        self.tab_settings = ttk.Frame(self.notebook)

        self.notebook.add(self.tab_catalog, text="Каталог и поиск")
        self.notebook.add(self.tab_downloads, text="Загрузки")
        self.notebook.add(self.tab_library, text="История и избранное")
        self.notebook.add(self.tab_settings, text="Настройки и сеть")
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_change)

        self._build_catalog_tab()
        self._build_downloads_tab()
        self._build_library_tab()
        self._build_settings_tab()

        self.status_var = tk.StringVar(value="Готово (Lite-режим без WebView2)")
        bar = ttk.Frame(self.root)
        bar.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Label(bar, textvariable=self.status_var, foreground="#94a3b8").pack(side=tk.LEFT)
        ttk.Button(bar, text="Папка загрузок", command=self._open_default_folder).pack(side=tk.RIGHT)

    def _build_catalog_tab(self):
        top = ttk.Frame(self.tab_catalog)
        top.pack(fill=tk.X, padx=6, pady=6)

        self.mode_var = tk.StringVar(value=MODE_OPTIONS[0][0])
        ttk.Combobox(top, textvariable=self.mode_var, values=[x[0] for x in MODE_OPTIONS], state="readonly", width=14).pack(side=tk.LEFT, padx=(0, 6))

        self.search_var = tk.StringVar()
        ent = ttk.Entry(top, textvariable=self.search_var)
        ent.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ent.bind("<Return>", lambda _: self._run_search())

        ttk.Button(top, text="Найти", style="Primary.TButton", command=self._run_search).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(top, text="Сброс", command=self._reset_search).pack(side=tk.LEFT)

        flt = ttk.Frame(self.tab_catalog)
        flt.pack(fill=tk.X, padx=6, pady=(0, 6))

        self.type_var = tk.StringVar(value=TYPES_OPTIONS[0][0])
        cb_type = ttk.Combobox(flt, textvariable=self.type_var, values=[x[0] for x in TYPES_OPTIONS], state="readonly", width=15)
        cb_type.pack(side=tk.LEFT, padx=(0, 6))
        cb_type.bind("<<ComboboxSelected>>", lambda _: self._fetch_catalog(False))

        self.tr_type_var = tk.StringVar(value=TR_TYPE_OPTIONS[0][0])
        cb_tr = ttk.Combobox(flt, textvariable=self.tr_type_var, values=[x[0] for x in TR_TYPE_OPTIONS], state="readonly", width=16)
        cb_tr.pack(side=tk.LEFT, padx=(0, 6))
        cb_tr.bind("<<ComboboxSelected>>", lambda _: self._fetch_catalog(False))

        self.sort_var = tk.StringVar(value=SORT_OPTIONS[0][0])
        cb_sort = ttk.Combobox(flt, textvariable=self.sort_var, values=[x[0] for x in SORT_OPTIONS], state="readonly", width=18)
        cb_sort.pack(side=tk.LEFT, padx=(0, 8))
        cb_sort.bind("<<ComboboxSelected>>", self._on_sort_changed)

        self.group_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(flt, text="Группировать озвучки", variable=self.group_var, command=self._on_group_toggle).pack(side=tk.LEFT, padx=(0, 10))

        self.btn_more = ttk.Button(flt, text="Загрузить ещё", command=lambda: self._fetch_catalog(True), state=tk.DISABLED)
        self.btn_more.pack(side=tk.RIGHT)

        self.results_info_var = tk.StringVar(value="")
        ttk.Label(flt, textvariable=self.results_info_var, foreground="#94a3b8").pack(side=tk.RIGHT, padx=(0, 10))

        paned = ttk.PanedWindow(self.tab_catalog, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))

        left = ttk.Frame(paned)
        paned.add(left, weight=3)

        cols = ("title", "year", "rating", "eps", "dubs")
        self.tree_catalog = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        self.tree_catalog.heading("title", text="Название")
        self.tree_catalog.heading("year", text="Год")
        self.tree_catalog.heading("rating", text="Рейтинг")
        self.tree_catalog.heading("eps", text="Серии")
        self.tree_catalog.heading("dubs", text="Озвучки")
        self.tree_catalog.column("title", width=270, anchor=tk.W)
        self.tree_catalog.column("year", width=52, anchor=tk.CENTER)
        self.tree_catalog.column("rating", width=60, anchor=tk.CENTER)
        self.tree_catalog.column("eps", width=66, anchor=tk.CENTER)
        self.tree_catalog.column("dubs", width=150, anchor=tk.W)

        sc_cat = ttk.Scrollbar(left, orient=tk.VERTICAL, command=self.tree_catalog.yview)
        self.tree_catalog.configure(yscrollcommand=sc_cat.set)
        self.tree_catalog.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sc_cat.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree_catalog.bind("<<TreeviewSelect>>", self._on_catalog_select)
        self.tree_catalog.bind("<Double-1>", self._on_catalog_select)

        right = ttk.Frame(paned, style="Panel.TFrame", padding=10)
        paned.add(right, weight=2)

        hdr = ttk.Frame(right, style="Panel.TFrame")
        hdr.pack(fill=tk.X)
        self.detail_title_var = tk.StringVar(value="Выберите тайтл слева")
        ttk.Label(hdr, textvariable=self.detail_title_var, style="Title.TLabel", wraplength=340).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_bm = ttk.Button(hdr, text="☆ Избранное", command=self._toggle_bookmark, state=tk.DISABLED)
        self.btn_bm.pack(side=tk.RIGHT, padx=(6, 0))

        self.detail_meta_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.detail_meta_var, style="Dim.TLabel", wraplength=420).pack(fill=tk.X, pady=(2, 8))

        tr_hdr = ttk.Frame(right, style="Panel.TFrame")
        tr_hdr.pack(fill=tk.X)
        self.tr_head_var = tk.StringVar(value="Озвучки и субтитры (0)")
        ttk.Label(tr_hdr, textvariable=self.tr_head_var, style="Header.TLabel").pack(side=tk.LEFT)

        self.tr_filter_var = tk.StringVar(value="Все")
        cb_trf = ttk.Combobox(tr_hdr, textvariable=self.tr_filter_var, values=["Все", "Озвучка", "Субтитры"], state="readonly", width=10)
        cb_trf.pack(side=tk.RIGHT)
        cb_trf.bind("<<ComboboxSelected>>", lambda _: self._render_translations())

        self.tr_search_var = tk.StringVar()
        self.tr_search_var.trace_add("write", lambda *_: self._render_translations())
        ttk.Entry(right, textvariable=self.tr_search_var).pack(fill=tk.X, pady=(4, 4))

        tr_box_wrap = ttk.Frame(right, style="Panel.TFrame")
        tr_box_wrap.pack(fill=tk.X)
        self.list_tr = tk.Listbox(
            tr_box_wrap,
            height=6,
            bg="#181f31",
            fg="#eef2ff",
            selectbackground="#6366f1",
            selectforeground="#ffffff",
            borderwidth=1,
            highlightthickness=0,
            exportselection=False,
            font=("Segoe UI", 9),
        )
        sc_tr = ttk.Scrollbar(tr_box_wrap, orient=tk.VERTICAL, command=self.list_tr.yview)
        self.list_tr.configure(yscrollcommand=sc_tr.set)
        self.list_tr.pack(side=tk.LEFT, fill=tk.X, expand=True)
        sc_tr.pack(side=tk.RIGHT, fill=tk.Y)
        self.list_tr.bind("<<ListboxSelect>>", self._on_translation_select)

        ep_hdr = ttk.Frame(right, style="Panel.TFrame")
        ep_hdr.pack(fill=tk.X, pady=(10, 4))
        self.ep_head_var = tk.StringVar(value="Серии")
        ttk.Label(ep_hdr, textvariable=self.ep_head_var, style="Header.TLabel").pack(side=tk.LEFT)

        self.quality_var = tk.StringVar(value=QUALITY_OPTIONS[0][0])
        ttk.Combobox(ep_hdr, textvariable=self.quality_var, values=[x[0] for x in QUALITY_OPTIONS], state="readonly", width=8).pack(side=tk.RIGHT)
        ttk.Label(ep_hdr, text="Качество:", style="Dim.TLabel").pack(side=tk.RIGHT, padx=(0, 4))

        self.season_var = tk.StringVar()
        self.cb_season = ttk.Combobox(ep_hdr, textvariable=self.season_var, state="readonly", width=11)
        self.cb_season.bind("<<ComboboxSelected>>", self._on_season_select)

        rng = ttk.Frame(right, style="Panel.TFrame")
        rng.pack(fill=tk.X, pady=(0, 4))
        ttk.Button(rng, text="Все", command=self._select_all_eps).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(rng, text="Снять", command=self._deselect_all_eps).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(rng, text="Диапазон:", style="Dim.TLabel").pack(side=tk.LEFT)
        self.range_from_var = tk.StringVar()
        self.range_to_var = tk.StringVar()
        ttk.Entry(rng, textvariable=self.range_from_var, width=5).pack(side=tk.LEFT, padx=3)
        ttk.Label(rng, text="-", style="Dim.TLabel").pack(side=tk.LEFT)
        ttk.Entry(rng, textvariable=self.range_to_var, width=5).pack(side=tk.LEFT, padx=3)
        ttk.Button(rng, text="ОК", command=self._select_range_eps).pack(side=tk.LEFT, padx=(3, 0))

        ep_wrap = ttk.Frame(right, style="Panel.TFrame")
        ep_wrap.pack(fill=tk.BOTH, expand=True)
        self.list_ep = tk.Listbox(
            ep_wrap,
            selectmode=tk.EXTENDED,
            bg="#181f31",
            fg="#eef2ff",
            selectbackground="#6366f1",
            selectforeground="#ffffff",
            borderwidth=1,
            highlightthickness=0,
            exportselection=False,
            font=("Segoe UI", 9),
        )
        sc_ep = ttk.Scrollbar(ep_wrap, orient=tk.VERTICAL, command=self.list_ep.yview)
        self.list_ep.configure(yscrollcommand=sc_ep.set)
        self.list_ep.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sc_ep.pack(side=tk.RIGHT, fill=tk.Y)
        self.list_ep.bind("<Double-1>", lambda _: self._watch_selected(in_browser=False))

        act1 = ttk.Frame(right, style="Panel.TFrame")
        act1.pack(fill=tk.X, pady=(8, 4))
        ttk.Button(act1, text="▶ Смотреть", style="Primary.TButton", command=lambda: self._watch_selected(False)).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(act1, text="В браузере", command=lambda: self._watch_selected(True)).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(act1, text="M3U8", command=self._copy_m3u8).pack(side=tk.LEFT)

        act2 = ttk.Frame(right, style="Panel.TFrame")
        act2.pack(fill=tk.X)
        ttk.Button(act2, text="⬇ Скачать выбранные", command=self._download_selected).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(act2, text="Весь сезон", command=self._download_season).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(act2, text="Экспорт ссылок", command=self._export_links).pack(side=tk.LEFT)

    def _build_downloads_tab(self):
        bar = ttk.Frame(self.tab_downloads)
        bar.pack(fill=tk.X, padx=6, pady=6)
        ttk.Button(bar, text="Пауза", command=lambda: self._dl_action("pause")).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="Продолжить", command=lambda: self._dl_action("resume")).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="Повторить", command=lambda: self._dl_action("retry")).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="Отмена", command=lambda: self._dl_action("cancel")).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="Удалить", command=lambda: self._dl_action("remove")).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Button(bar, text="Открыть файл", style="Primary.TButton", command=self._dl_open_file).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="Показать в папке", command=self._dl_open_folder).pack(side=tk.LEFT)
        ttk.Button(bar, text="Очистить завершённые", command=self._dl_clear_finished).pack(side=tk.RIGHT)

        wrap = ttk.Frame(self.tab_downloads)
        wrap.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
        cols = ("title", "tr", "q", "status", "prog", "size", "speed", "eta")
        self.tree_dl = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="browse")
        for cid, txt, w, anc in [
            ("title", "Видео", 280, tk.W),
            ("tr", "Озвучка", 140, tk.W),
            ("q", "Качество", 68, tk.CENTER),
            ("status", "Статус", 120, tk.W),
            ("prog", "Прогресс", 75, tk.CENTER),
            ("size", "Размер", 85, tk.E),
            ("speed", "Скорость", 90, tk.E),
            ("eta", "Осталось", 75, tk.CENTER),
        ]:
            self.tree_dl.heading(cid, text=txt)
            self.tree_dl.column(cid, width=w, anchor=anc)
        sc = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.tree_dl.yview)
        self.tree_dl.configure(yscrollcommand=sc.set)
        self.tree_dl.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sc.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree_dl.bind("<Double-1>", lambda _: self._dl_open_file())

    def _build_library_tab(self):
        paned = ttk.PanedWindow(self.tab_library, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        f_hist = ttk.Frame(paned, style="Panel.TFrame", padding=8)
        paned.add(f_hist, weight=1)
        hb = ttk.Frame(f_hist, style="Panel.TFrame")
        hb.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(hb, text="История просмотров", style="Header.TLabel").pack(side=tk.LEFT)
        ttk.Button(hb, text="Очистить", command=self._clear_history).pack(side=tk.RIGHT)
        ttk.Button(hb, text="Открыть", style="Primary.TButton", command=self._open_selected_history).pack(side=tk.RIGHT, padx=(0, 4))

        self.tree_hist = ttk.Treeview(f_hist, columns=("title", "info"), show="headings", selectmode="browse")
        self.tree_hist.heading("title", text="Тайтл")
        self.tree_hist.heading("info", text="Озвучка и серия")
        self.tree_hist.column("title", width=240)
        self.tree_hist.column("info", width=210)
        self.tree_hist.pack(fill=tk.BOTH, expand=True)
        self.tree_hist.bind("<Double-1>", lambda _: self._open_selected_history())

        f_bm = ttk.Frame(paned, style="Panel.TFrame", padding=8)
        paned.add(f_bm, weight=1)
        bb = ttk.Frame(f_bm, style="Panel.TFrame")
        bb.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(bb, text="Избранное", style="Header.TLabel").pack(side=tk.LEFT)
        ttk.Button(bb, text="Удалить", command=self._remove_selected_bookmark).pack(side=tk.RIGHT)
        ttk.Button(bb, text="Открыть", style="Primary.TButton", command=self._open_selected_bookmark).pack(side=tk.RIGHT, padx=(0, 4))

        self.tree_bm = ttk.Treeview(f_bm, columns=("title", "year"), show="headings", selectmode="browse")
        self.tree_bm.heading("title", text="Тайтл")
        self.tree_bm.heading("year", text="Год")
        self.tree_bm.column("title", width=330)
        self.tree_bm.column("year", width=65, anchor=tk.CENTER)
        self.tree_bm.pack(fill=tk.BOTH, expand=True)
        self.tree_bm.bind("<Double-1>", lambda _: self._open_selected_bookmark())

    def _build_settings_tab(self):
        wrap = ttk.Frame(self.tab_settings, padding=10)
        wrap.pack(fill=tk.BOTH, expand=True)

        p1 = ttk.Frame(wrap, style="Panel.TFrame", padding=12)
        p1.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(p1, text="Загрузки и плеер (Lite-режим)", style="Header.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Label(p1, text="Папка загрузок:", style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.set_dl_dir = tk.StringVar()
        ttk.Entry(p1, textvariable=self.set_dl_dir, width=56).grid(row=1, column=1, sticky="ew", padx=6, pady=4)
        ttk.Button(p1, text="Выбрать...", command=self._pick_dl_dir).grid(row=1, column=2, pady=4)

        ttk.Label(p1, text="Внешний плеер (.exe):", style="Panel.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        self.set_player = tk.StringVar()
        ttk.Entry(p1, textvariable=self.set_player, width=56).grid(row=2, column=1, sticky="ew", padx=6, pady=4)
        ttk.Button(p1, text="Обзор...", command=self._pick_player_exe).grid(row=2, column=2, pady=4)

        detected = detect_external_player()
        det_txt = f"Автоопределён: {detected}" if detected else "Внешний плеер не найден (установите MPV / VLC / MPC-HC или используйте «В браузере»)"
        ttk.Label(p1, text=det_txt, style="Dim.TLabel").grid(row=3, column=1, columnspan=2, sticky="w", padx=6)

        row4 = ttk.Frame(p1, style="Panel.TFrame")
        row4.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 4))
        ttk.Label(row4, text="Качество:", style="Panel.TLabel").pack(side=tk.LEFT)
        self.set_def_q = tk.StringVar(value="Макс.")
        ttk.Combobox(row4, textvariable=self.set_def_q, values=[x[0] for x in QUALITY_OPTIONS], state="readonly", width=9).pack(side=tk.LEFT, padx=(6, 16))
        ttk.Label(row4, text="Загрузок сразу:", style="Panel.TLabel").pack(side=tk.LEFT)
        self.set_max_dl = tk.StringVar(value="2")
        ttk.Entry(row4, textvariable=self.set_max_dl, width=5).pack(side=tk.LEFT, padx=(6, 16))
        ttk.Label(row4, text="Потоков на файл:", style="Panel.TLabel").pack(side=tk.LEFT)
        self.set_seg_conc = tk.StringVar(value="8")
        ttk.Entry(row4, textvariable=self.set_seg_conc, width=5).pack(side=tk.LEFT, padx=(6, 16))
        ff_ok = bool(get_ffmpeg_path())
        ttk.Label(row4, text="FFmpeg: готов" if ff_ok else "FFmpeg: не найден", foreground="#86efac" if ff_ok else "#fcd34d", background="#131826").pack(side=tk.LEFT)

        self.set_remux = tk.BooleanVar(value=True)
        self.set_subfolders = tk.BooleanVar(value=True)
        ttk.Checkbutton(p1, text="Конвертировать HLS в MP4 без потери качества (FFmpeg)", variable=self.set_remux, style="Panel.TCheckbutton").grid(row=5, column=0, columnspan=3, sticky="w", pady=2)
        ttk.Checkbutton(p1, text="Создавать подпапки для каждого тайтла и озвучки", variable=self.set_subfolders, style="Panel.TCheckbutton").grid(row=6, column=0, columnspan=3, sticky="w", pady=2)
        p1.columnconfigure(1, weight=1)

        p2 = ttk.Frame(wrap, style="Panel.TFrame", padding=12)
        p2.pack(fill=tk.BOTH, expand=True)
        ttk.Label(p2, text="Сеть, VPN и подключение", style="Header.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Label(p2, text="Режим сети:", style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.set_net_mode = tk.StringVar(value=NET_OPTIONS[0][0])
        ttk.Combobox(p2, textvariable=self.set_net_mode, values=[x[0] for x in NET_OPTIONS], state="readonly", width=48).grid(row=1, column=1, columnspan=2, sticky="ew", padx=6, pady=4)

        ttk.Label(p2, text="Свой прокси URL:", style="Panel.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        self.set_proxy = tk.StringVar()
        ttk.Entry(p2, textvariable=self.set_proxy, width=48).grid(row=2, column=1, columnspan=2, sticky="ew", padx=6, pady=4)

        ttk.Label(p2, text="Зеркало:", style="Panel.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        self.set_mirror = tk.StringVar(value=MIRROR_OPTIONS[0][0])
        ttk.Combobox(p2, textvariable=self.set_mirror, values=[x[0] for x in MIRROR_OPTIONS], state="readonly", width=26).grid(row=3, column=1, sticky="w", padx=6, pady=4)

        ttk.Label(p2, text="Свой API Токен:", style="Panel.TLabel").grid(row=4, column=0, sticky="w", pady=4)
        self.set_token = tk.StringVar()
        ttk.Entry(p2, textvariable=self.set_token, show="*", width=48).grid(row=4, column=1, columnspan=2, sticky="ew", padx=6, pady=4)
        tok_hint = "Оставьте пустым для встроенного токена" if DEFAULT_TOKEN else "Токен не встроен — введите свой API-токен"
        ttk.Label(p2, text=tok_hint, style="Dim.TLabel").grid(row=5, column=1, columnspan=2, sticky="w", padx=6)

        btns = ttk.Frame(p2, style="Panel.TFrame")
        btns.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 6))
        ttk.Button(btns, text="Сохранить настройки", style="Primary.TButton", command=self._save_settings).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btns, text="Проверить подключение", command=self._run_diagnostics).pack(side=tk.LEFT)

        self.diag_var = tk.StringVar(value="")
        ttk.Label(p2, textvariable=self.diag_var, style="Dim.TLabel", justify=tk.LEFT).grid(row=7, column=0, columnspan=3, sticky="w", pady=(4, 0))
        p2.columnconfigure(1, weight=1)

    def _run_bg(self, coro, on_ok, on_err=None):
        fut = self.worker.submit(coro)
        def _done(f):
            try:
                res = f.result()
                self.root.after(0, lambda: on_ok(res))
            except Exception as e:
                if on_err:
                    self.root.after(0, lambda err=e: on_err(err))
                else:
                    self.root.after(0, lambda err=e: self._set_status(f"Ошибка: {err}"))
        fut.add_done_callback(_done)

    def _set_status(self, msg: str):
        self.status_var.set(msg)

    def _lookup_val(self, options, label):
        for k, v in options:
            if k == label:
                return v
        return options[0][1]

    def _lookup_label(self, options, val):
        for k, v in options:
            if v == val:
                return k
        return options[0][0]

    def _on_tab_change(self, _):
        idx = self.notebook.index(self.notebook.select())
        if idx == 2:
            self._refresh_history_bookmarks()

    def _on_sort_changed(self, _):
        self.sort_manual = True
        self._fetch_catalog(False)

    def _on_group_toggle(self):
        self.worker.storage.update_settings({"group_results": self.group_var.get()})
        self._fetch_catalog(False)

    def _run_search(self):
        q = self.search_var.get().strip()
        if not q:
            self._reset_search()
            return
        self.catalog_mode = "search"
        self._fetch_catalog(False)

    def _reset_search(self):
        self.search_var.set("")
        self.catalog_mode = "list"
        self.sort_manual = False
        self._fetch_catalog(False)

    def _fetch_catalog(self, append: bool = False):
        self.search_seq += 1
        seq = self.search_seq
        t0 = time.perf_counter()
        self._set_status("Загрузка каталога...")

        types = self._lookup_val(TYPES_OPTIONS, self.type_var.get())
        tr_type = self._lookup_val(TR_TYPE_OPTIONS, self.tr_type_var.get())
        sort = self._lookup_val(SORT_OPTIONS, self.sort_var.get())
        if self.catalog_mode == "search" and not self.sort_manual:
            sort = "imdb_rating"
        group = self.group_var.get()
        nxt = self.next_page if append else ""

        if self.catalog_mode == "search" and self.search_var.get().strip():
            mode = self._lookup_val(MODE_OPTIONS, self.mode_var.get())
            coro = self.worker.kodik.search(
                query=self.search_var.get().strip(),
                mode=mode,
                types=types,
                translation_type=tr_type,
                sort=sort,
                limit=50,
                next_page=nxt,
                group=group,
            )
        else:
            coro = self.worker.kodik.catalog(
                types=types,
                sort=sort,
                translation_type=tr_type,
                limit=40,
                next_page=nxt,
                group=group,
            )

        def ok(data):
            if seq != self.search_seq:
                return
            ms = int((time.perf_counter() - t0) * 1000)
            new_items = data.get("items") or []
            if append:
                seen = {x.get("group_key") if group else x.get("flat_key", x.get("kodik_id")) for x in self.items}
                for it in new_items:
                    k = it.get("group_key") if group else it.get("flat_key", it.get("kodik_id"))
                    if k not in seen:
                        self.items.append(it)
                        seen.add(k)
            else:
                self.items = new_items
            self.next_page = data.get("next_page") or ""
            self.btn_more.configure(state=tk.NORMAL if self.next_page else tk.DISABLED)
            self.results_info_var.set(f"Показано {len(self.items)} из {data.get('total', len(self.items))} · {ms} мс")
            self._set_status(f"Загружено за {ms} мс")
            self._render_catalog()

        def err(e):
            if seq != self.search_seq:
                return
            self._set_status(f"Ошибка загрузки: {e}")

        self._run_bg(coro, ok, err)

    def _render_catalog(self):
        self.tree_catalog.delete(*self.tree_catalog.get_children())
        group = self.group_var.get()
        for idx, it in enumerate(self.items):
            r = it.get("rating_shiki") or it.get("rating_kp") or it.get("rating_imdb") or 0
            r_txt = f"{float(r):.1f}" if r else "-"
            eps_txt = f"{it.get('max_episodes') or '?'} эп." if it.get("is_serial") else "Фильм"
            if group:
                cnt = it.get("translations_count") or len(it.get("translations") or [])
                top_tr = ", ".join(t["translation_title"] for t in (it.get("translations") or [])[:2])
                dubs_txt = f"({cnt}) {top_tr}"
            else:
                dubs_txt = (it.get("translations") or [{}])[0].get("translation_title", "")
            self.tree_catalog.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(it.get("title", ""), it.get("year") or "", r_txt, eps_txt, dubs_txt),
            )

    def _on_catalog_select(self, _):
        sel = self.tree_catalog.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.items):
            self._open_card(self.items[idx])

    def _open_card(self, card: dict, preferred_tr_id: int = 0):
        self.current_card = dict(card)
        self.current_tr_index = 0
        self.current_season_index = 0
        self.tr_search_var.set("")
        self.tr_filter_var.set("Все")
        self._render_detail_header()
        self._render_translations()
        self._render_episodes()

        if not preferred_tr_id and not self.group_var.get():
            trs = card.get("translations") or []
            if trs:
                preferred_tr_id = trs[0].get("translation_id", 0)

        needs_load = not card.get("translations_loaded") or (
            card.get("is_serial") and not (card.get("translations") or [{}])[0].get("seasons")
        )
        if not needs_load:
            return

        self.tr_seq += 1
        seq = self.tr_seq
        self._set_status("Загрузка всех озвучек и серий...")
        coro = self.worker.kodik.get_all_translations(
            shikimori_id=card.get("shikimori_id", ""),
            kinopoisk_id=card.get("kinopoisk_id", ""),
            imdb_id=card.get("imdb_id", ""),
            mdl_id=card.get("mdl_id", ""),
            title=card.get("title", ""),
            year=int(card.get("year") or 0),
        )

        def ok(data):
            if seq != self.tr_seq:
                return
            trs = data.get("translations") or []
            if trs:
                merged = dict(self.current_card)
                if data.get("card"):
                    merged.update(data["card"])
                merged["translations"] = trs
                merged["translations_count"] = len(trs)
                merged["translations_loaded"] = True
                self.current_card = merged
                if preferred_tr_id:
                    for i, t in enumerate(trs):
                        if t.get("translation_id") == preferred_tr_id:
                            self.current_tr_index = i
                            break
                self._render_detail_header()
                self._render_translations()
                self._render_episodes()
                self._prefetch_first_ep()
            self._set_status(f"Загружено озвучек: {len(trs)}")

        self._run_bg(coro, ok)

    def _prefetch_first_ep(self):
        tr = self._get_current_tr()
        if not tr:
            return
        if not tr.get("is_serial") and tr.get("link"):
            self.worker.submit(self._prefetch_coro(tr["link"]))
        elif self.current_episodes:
            self.worker.submit(self._prefetch_coro(self.current_episodes[0]["url"]))

    async def _prefetch_coro(self, url: str):
        self.worker.kodik.prefetch_video(url)

    def _is_bookmarked(self) -> bool:
        if not self.current_card:
            return False
        gk = self.current_card.get("group_key")
        return any(b.get("group_key") == gk for b in self.worker.storage.get_bookmarks())

    def _render_detail_header(self):
        c = self.current_card
        if not c:
            return
        self.detail_title_var.set(c.get("title", ""))
        parts = []
        if c.get("title_orig"):
            parts.append(c["title_orig"])
        if c.get("year"):
            parts.append(str(c["year"]))
        if c.get("rating_shiki"):
            parts.append(f"Shiki {float(c['rating_shiki']):.2f}")
        if c.get("rating_kp"):
            parts.append(f"КП {float(c['rating_kp']):.1f}")
        if c.get("genres"):
            parts.append(", ".join(c["genres"][:4]))
        self.detail_meta_var.set(" · ".join(parts))
        self.btn_bm.configure(state=tk.NORMAL, text="★ В избранном" if self._is_bookmarked() else "☆ Избранное")

    def _get_current_tr(self):
        if not self.current_card:
            return None
        trs = self.current_card.get("translations") or []
        if not trs:
            return None
        if 0 <= self.current_tr_index < len(trs):
            return trs[self.current_tr_index]
        return trs[0]

    def _render_translations(self):
        self.list_tr.delete(0, tk.END)
        self.filtered_translations = []
        c = self.current_card
        if not c:
            return
        trs = c.get("translations") or []
        self.tr_head_var.set(f"Озвучки и субтитры ({len(trs)})")
        flt = self.tr_filter_var.get()
        q = self.tr_search_var.get().strip().lower()

        select_pos = 0
        for idx, tr in enumerate(trs):
            is_sub = tr.get("translation_type") == "subtitles"
            if flt == "Озвучка" and is_sub:
                continue
            if flt == "Субтитры" and not is_sub:
                continue
            if q and q not in (tr.get("translation_title") or "").lower():
                continue
            if idx == self.current_tr_index:
                select_pos = len(self.filtered_translations)
            self.filtered_translations.append(idx)
            tag = "[СУБ]" if is_sub else "[ОЗВ]"
            eps = f"{tr.get('episodes_count') or 0} эп." if tr.get("is_serial") else "Фильм"
            self.list_tr.insert(tk.END, f"{tag} {tr.get('translation_title')} ({eps})")

        if self.filtered_translations:
            self.list_tr.selection_set(select_pos)
            self.list_tr.see(select_pos)

    def _on_translation_select(self, _):
        sel = self.list_tr.curselection()
        if not sel:
            return
        pos = sel[0]
        if 0 <= pos < len(self.filtered_translations):
            new_idx = self.filtered_translations[pos]
            if new_idx != self.current_tr_index:
                self.current_tr_index = new_idx
                self.current_season_index = 0
                self._render_episodes()
                self._prefetch_first_ep()

    def _render_episodes(self):
        self.list_ep.delete(0, tk.END)
        self.current_episodes = []
        self.cb_season.pack_forget()
        tr = self._get_current_tr()
        if not tr:
            return
        if not tr.get("is_serial"):
            self.ep_head_var.set("Фильм / Видео")
            self.current_episodes = [{"season": 0, "episode": 1, "url": tr.get("link", ""), "title": self.current_card.get("title", "")}]
            self.list_ep.insert(tk.END, f"Фильм — {self.current_card.get('title', '')}")
            self.list_ep.selection_set(0)
            return

        seasons = tr.get("seasons") or []
        if not seasons:
            self.ep_head_var.set("Серии (загрузка...)")
            return

        if len(seasons) > 1:
            names = [s.get("title") or f"Сезон {s['season']}" for s in seasons]
            self.cb_season.configure(values=names)
            self.season_var.set(names[min(self.current_season_index, len(names) - 1)])
            self.cb_season.pack(side=tk.LEFT, padx=(8, 0))

        season = seasons[min(self.current_season_index, len(seasons) - 1)]
        eps = season.get("episodes") or []
        self.ep_head_var.set(f"Серии ({len(eps)})")
        for ep in eps:
            entry = {"season": season["season"], "episode": ep["episode"], "url": ep["url"], "title": ep.get("title", "")}
            self.current_episodes.append(entry)
            lbl = f"Серия {ep['episode']} · {ep['title']}" if ep.get("title") else f"Серия {ep['episode']}"
            self.list_ep.insert(tk.END, lbl)
        if self.current_episodes:
            self.list_ep.selection_set(0)

    def _on_season_select(self, _):
        tr = self._get_current_tr()
        if not tr:
            return
        seasons = tr.get("seasons") or []
        names = [s.get("title") or f"Сезон {s['season']}" for s in seasons]
        if self.season_var.get() in names:
            self.current_season_index = names.index(self.season_var.get())
            self._render_episodes()

    def _select_all_eps(self):
        self.list_ep.selection_set(0, tk.END)

    def _deselect_all_eps(self):
        self.list_ep.selection_clear(0, tk.END)

    def _select_range_eps(self):
        try:
            a = int(self.range_from_var.get() or 1)
            b = int(self.range_to_var.get() or 99999)
        except ValueError:
            return
        self.list_ep.selection_clear(0, tk.END)
        for idx, ep in enumerate(self.current_episodes):
            if a <= ep["episode"] <= b:
                self.list_ep.selection_set(idx)

    def _get_selected_episodes(self) -> list:
        sel = self.list_ep.curselection()
        if not sel:
            return self.current_episodes[:1]
        return [self.current_episodes[i] for i in sel if 0 <= i < len(self.current_episodes)]

    def _watch_selected(self, in_browser: bool = False):
        eps = self._get_selected_episodes()
        tr = self._get_current_tr()
        if not eps or not tr or not eps[0].get("url"):
            return
        ep = eps[0]
        req_q = self._lookup_val(QUALITY_OPTIONS, self.quality_var.get())
        title = self.current_card.get("title", "Видео")
        ep_label = f"{title} — Серия {ep['episode']} ({tr['translation_title']})" if tr.get("is_serial") else f"{title} ({tr['translation_title']})"
        self._set_status(f"Получение потока: {ep_label}...")

        self.worker.storage.save_history_entry(
            {
                "group_key": self.current_card.get("group_key"),
                "kodik_id": tr.get("kodik_id"),
                "title": title,
                "title_orig": self.current_card.get("title_orig", ""),
                "year": self.current_card.get("year", 0),
                "poster": self.current_card.get("poster", ""),
                "posters": self.current_card.get("posters", []),
                "shikimori_id": self.current_card.get("shikimori_id", ""),
                "kinopoisk_id": self.current_card.get("kinopoisk_id", ""),
                "imdb_id": self.current_card.get("imdb_id", ""),
                "mdl_id": self.current_card.get("mdl_id", ""),
                "is_serial": tr.get("is_serial", False),
                "translation_id": tr.get("translation_id", 0),
                "translation_title": tr.get("translation_title", ""),
                "season": ep.get("season", 0),
                "episode": ep.get("episode", 1),
                "time": 0,
                "duration": 0,
                "card": {**self.current_card, "translations": [tr], "translations_loaded": False},
            }
        )

        async def _resolve_and_prepare():
            info = await self.worker.kodik.extract_video_links(ep["url"])
            chosen = choose_quality(info["qualities"], req_q)
            if not chosen:
                raise RuntimeError("Нет доступных видеопотоков")
            settings = self.worker.storage.get_settings()
            use_proxy = settings.get("network_mode", "direct") == "proxy"
            player_exe = (settings.get("external_player") or "").strip() or detect_external_player()
            if in_browser or not player_exe:
                uri = await self.worker.prepare_browser_play_url(chosen["url"], ep_label, use_proxy)
                return ("browser", uri, chosen["label"], chosen["url"])
            if use_proxy:
                port = await self.worker._ensure_mini_player_server()
                play_u = f"http://127.0.0.1:{port}/api/hls/playlist?url={quote(chosen['url'], safe='')}"
            else:
                play_u = chosen["url"]
            return ("player", player_exe, chosen["label"], play_u)

        def ok(res):
            kind, target, q_lbl, stream_u = res
            if kind == "player":
                try:
                    subprocess.Popen([target, stream_u])
                    self._set_status(f"Запущен плеер ({q_lbl}): {ep_label}")
                except Exception as e:
                    messagebox.showerror("Ошибка запуска плеера", str(e))
            else:
                webbrowser.open(target)
                self._set_status(f"Открыто в браузере ({q_lbl}): {ep_label}")

        def err(e):
            self._set_status(f"Ошибка: {e}")
            messagebox.showerror("Ошибка воспроизведения", str(e))

        self._run_bg(_resolve_and_prepare(), ok, err)

    def _copy_m3u8(self):
        eps = self._get_selected_episodes()
        if not eps or not eps[0].get("url"):
            return
        req_q = self._lookup_val(QUALITY_OPTIONS, self.quality_var.get())
        self._set_status("Извлечение прямой ссылки .m3u8...")

        async def _get():
            info = await self.worker.kodik.extract_video_links(eps[0]["url"])
            chosen = choose_quality(info["qualities"], req_q)
            return chosen["url"] if chosen else ""

        def ok(url):
            if url:
                self.root.clipboard_clear()
                self.root.clipboard_append(url)
                self._set_status("Ссылка .m3u8 скопирована в буфер обмена")

        self._run_bg(_get(), ok)

    def _enqueue_eps(self, eps: list):
        tr = self._get_current_tr()
        if not self.current_card or not tr or not eps:
            return
        req_q = self._lookup_val(QUALITY_OPTIONS, self.quality_var.get())
        payload = [
            {
                "title": self.current_card.get("title", "Видео"),
                "translation": tr.get("translation_title", ""),
                "embed_url": ep["url"],
                "quality": req_q,
                "season": ep.get("season", 0),
                "episode": ep.get("episode", 0),
                "is_serial": tr.get("is_serial", False),
            }
            for ep in eps
            if ep.get("url")
        ]
        if not payload:
            return
        self.worker.downloader.add_downloads(payload)
        self._set_status(f"Добавлено в загрузки: {len(payload)}")
        self._refresh_downloads_ui()

    def _download_selected(self):
        self._enqueue_eps(self._get_selected_episodes())

    def _download_season(self):
        self._enqueue_eps(list(self.current_episodes))

    def _export_links(self):
        eps = self._get_selected_episodes()
        tr = self._get_current_tr()
        if not eps or not tr:
            return
        req_q = self._lookup_val(QUALITY_OPTIONS, self.quality_var.get())
        title = self.current_card.get("title", "Видео")
        self._set_status(f"Экспорт ссылок ({len(eps)})...")

        async def _batch():
            sem = asyncio.Semaphore(6)
            async def one(ep):
                async with sem:
                    try:
                        info = await self.worker.kodik.extract_video_links(ep["url"])
                        ch = choose_quality(info["qualities"], req_q)
                        tag = f"S{ep.get('season', 1):02d}E{ep.get('episode', 1):02d}" if tr.get("is_serial") else "Movie"
                        return f"# {title} {tag} [{ch.get('label', '')}]\n{ch.get('url', '')}"
                    except Exception as e:
                        return f"# {title} E{ep.get('episode', 1)} — ОШИБКА: {e}"
            return await asyncio.gather(*(one(ep) for ep in eps))

        def ok(lines):
            self._set_status(f"Экспортировано ссылок: {len(lines)}")
            win = tk.Toplevel(self.root)
            win.title("Прямые ссылки M3U8")
            win.geometry("680x400")
            win.configure(bg="#0b0e17")
            txt = tk.Text(win, bg="#131826", fg="#eef2ff", font=("Consolas", 9), wrap=tk.NONE)
            txt.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
            full_text = "\n".join(lines)
            txt.insert("1.0", full_text)
            bar = ttk.Frame(win)
            bar.pack(fill=tk.X, padx=10, pady=(0, 10))
            def _copy():
                self.root.clipboard_clear()
                self.root.clipboard_append(full_text)
                self._set_status("Все ссылки скопированы")
            ttk.Button(bar, text="Копировать всё", style="Primary.TButton", command=_copy).pack(side=tk.RIGHT)
            ttk.Button(bar, text="Закрыть", command=win.destroy).pack(side=tk.RIGHT, padx=(0, 6))

        self._run_bg(_batch(), ok)

    def _toggle_bookmark(self):
        if not self.current_card:
            return
        slim = {**self.current_card, "translations": (self.current_card.get("translations") or [])[:5], "translations_loaded": False}
        res = self.worker.storage.toggle_bookmark(slim)
        self.btn_bm.configure(text="★ В избранном" if res["saved"] else "☆ Избранное")
        self._refresh_history_bookmarks()

    def _poll_downloads(self):
        self._refresh_downloads_ui()
        active = self.worker.downloader.active_count()
        delay = 1000 if active > 0 or self.notebook.index(self.notebook.select()) == 1 else 4000
        self.root.after(delay, self._poll_downloads)

    def _refresh_downloads_ui(self):
        tasks = self.worker.downloader.list_tasks()
        self.dl_tasks = tasks
        active = self.worker.downloader.active_count()
        self.notebook.tab(self.tab_downloads, text=f"Загрузки ({active})" if active else "Загрузки")

        sel_id = self.tree_dl.selection()[0] if self.tree_dl.selection() else None
        existing = set(self.tree_dl.get_children())
        wanted = [t["id"] for t in tasks]

        for cid in existing - set(wanted):
            self.tree_dl.delete(cid)

        for idx, t in enumerate(tasks):
            ep_part = f" S{t['season'] or 1:02d}E{t['episode']:02d}" if t.get("is_serial") and t.get("episode") else ""
            status_txt = STATUS_LABELS.get(t["status"], t["status"])
            if t.get("error"):
                status_txt = f"Ошибка: {t['error'][:35]}"
            vals = (
                f"{t['title']}{ep_part}",
                t.get("translation", ""),
                t.get("resolved_quality") or t.get("requested_quality", ""),
                status_txt,
                f"{t.get('progress', 0)}%",
                format_bytes(t.get("bytes_downloaded", 0)) if t.get("bytes_downloaded") else "",
                f"{format_bytes(t['speed_bps'])}/с" if t.get("speed_bps") else "",
                format_eta(t.get("eta_sec", 0)),
            )
            if t["id"] in existing:
                self.tree_dl.item(t["id"], values=vals)
                self.tree_dl.move(t["id"], "", idx)
            else:
                self.tree_dl.insert("", idx, iid=t["id"], values=vals)

        if sel_id and sel_id in wanted:
            self.tree_dl.selection_set(sel_id)

    def _selected_dl(self):
        sel = self.tree_dl.selection()
        if not sel:
            return None
        tid = sel[0]
        return next((t for t in self.dl_tasks if t["id"] == tid), None)

    def _dl_action(self, act: str):
        t = self._selected_dl()
        if not t:
            return
        fn = getattr(self.worker.downloader, act, None)
        if fn:
            fn(t["id"])
            self._refresh_downloads_ui()

    def _dl_open_file(self):
        t = self._selected_dl()
        if t and t.get("output_path"):
            self.worker.downloader.open_file(t["output_path"])

    def _dl_open_folder(self):
        t = self._selected_dl()
        path = t.get("output_path") if t and t.get("output_path") else self.worker.storage.get_settings().get("download_dir", "")
        self.worker.downloader.open_folder(path)

    def _dl_clear_finished(self):
        self.worker.downloader.clear_finished()
        self._refresh_downloads_ui()

    def _open_default_folder(self):
        self.worker.downloader.open_folder(self.worker.storage.get_settings().get("download_dir", ""))

    def _refresh_history_bookmarks(self):
        self.history_items = self.worker.storage.get_history()
        self.tree_hist.delete(*self.tree_hist.get_children())
        for idx, h in enumerate(self.history_items):
            ep_p = f"Серия {h.get('episode', 1)} · " if h.get("is_serial") else ""
            self.tree_hist.insert("", tk.END, iid=str(idx), values=(h.get("title", ""), f"{ep_p}{h.get('translation_title', '')}"))

        self.bookmark_items = self.worker.storage.get_bookmarks()
        self.tree_bm.delete(*self.tree_bm.get_children())
        for idx, b in enumerate(self.bookmark_items):
            self.tree_bm.insert("", tk.END, iid=str(idx), values=(b.get("title", ""), b.get("year") or ""))

    def _open_selected_history(self):
        sel = self.tree_hist.selection()
        if not sel:
            return
        h = self.history_items[int(sel[0])]
        self.notebook.select(self.tab_catalog)
        self._open_card(h.get("card") or h, preferred_tr_id=h.get("translation_id", 0))

    def _clear_history(self):
        self.worker.storage.clear_history()
        self._refresh_history_bookmarks()

    def _open_selected_bookmark(self):
        sel = self.tree_bm.selection()
        if not sel:
            return
        b = self.bookmark_items[int(sel[0])]
        self.notebook.select(self.tab_catalog)
        self._open_card(b)

    def _remove_selected_bookmark(self):
        sel = self.tree_bm.selection()
        if not sel:
            return
        b = self.bookmark_items[int(sel[0])]
        self.worker.storage.toggle_bookmark(b)
        self._refresh_history_bookmarks()

    def _load_settings_into_ui(self):
        s = self.worker.storage.get_settings()
        self.set_dl_dir.set(s.get("download_dir", ""))
        self.set_player.set(s.get("external_player", ""))
        self.set_def_q.set(self._lookup_label(QUALITY_OPTIONS, s.get("default_quality", "max")))
        self.quality_var.set(self._lookup_label(QUALITY_OPTIONS, s.get("default_quality", "max")))
        self.set_max_dl.set(str(s.get("max_concurrent_downloads", 2)))
        self.set_seg_conc.set(str(s.get("segment_concurrency", 8)))
        self.set_remux.set(bool(s.get("remux_mp4", True)))
        self.set_subfolders.set(bool(s.get("create_subfolders", True)))
        self.set_net_mode.set(self._lookup_label(NET_OPTIONS, s.get("network_mode", "direct")))
        self.set_proxy.set(s.get("proxy_url", ""))
        self.set_mirror.set(self._lookup_label(MIRROR_OPTIONS, s.get("preferred_mirror", "auto")))
        self.set_token.set(s.get("api_token", ""))
        self.group_var.set(s.get("group_results", True) is not False)

    def _pick_dl_dir(self):
        d = filedialog.askdirectory(initialdir=self.set_dl_dir.get() or os.path.expanduser("~"), title="Выберите папку для загрузок")
        if d:
            self.set_dl_dir.set(d)

    def _pick_player_exe(self):
        f = filedialog.askopenfilename(title="Выберите плеер (MPV / VLC / MPC-HC / PotPlayer)", filetypes=[("Программы", "*.exe"), ("Все файлы", "*.*")])
        if f:
            self.set_player.set(f)

    def _save_settings(self):
        patch = {
            "download_dir": self.set_dl_dir.get().strip(),
            "external_player": self.set_player.get().strip(),
            "default_quality": self._lookup_val(QUALITY_OPTIONS, self.set_def_q.get()),
            "max_concurrent_downloads": max(1, int(self.set_max_dl.get() or 2)),
            "segment_concurrency": max(1, min(16, int(self.set_seg_conc.get() or 8))),
            "remux_mp4": self.set_remux.get(),
            "create_subfolders": self.set_subfolders.get(),
            "network_mode": self._lookup_val(NET_OPTIONS, self.set_net_mode.get()),
            "proxy_url": self.set_proxy.get().strip(),
            "preferred_mirror": self._lookup_val(MIRROR_OPTIONS, self.set_mirror.get()),
            "api_token": self.set_token.get().strip(),
        }
        self.worker.storage.update_settings(patch)
        self.worker.kodik.clear_caches()
        self.quality_var.set(self._lookup_label(QUALITY_OPTIONS, patch["default_quality"]))
        self._set_status("Настройки сохранены")

    def _run_diagnostics(self):
        self._save_settings()
        self.diag_var.set("Проверка соединения...")

        def ok(r):
            lines = [
                f"Режим сети: {r['network_mode']}",
                f"API каталога: {'OK (' + r['api_host'] + ')' if r['api_ok'] else 'ОШИБКА: ' + r['api_error']}",
                f"Видеопоток: {'OK (' + r['mirror_used'] + ')' if r['stream_ok'] else 'ОШИБКА: ' + r['stream_error']}",
                f"Качества: {', '.join(r['qualities_found'])}" if r.get("qualities_found") else "",
                f"Внешний IP: {r['detected_ip']}" if r.get("detected_ip") else "",
                f"Отклик: {r['latency_ms']} мс",
            ]
            self.diag_var.set("\n".join(x for x in lines if x))

        self._run_bg(self.worker.kodik.test_connection(), ok)

    def _on_close(self):
        self.worker.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()
