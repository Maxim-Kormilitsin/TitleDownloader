import asyncio
import json
import os
import re
import socket
import sys
import tempfile
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

from aiohttp import ClientTimeout, web

from app.config import (
    DEFAULT_TOKEN,
    MIRROR_DOMAINS,
    Storage,
    get_allowed_offline_roots,
    get_resource_path,
    is_path_allowed_offline,
    make_transfer_filename,
    scan_offline_library,
)
from app.downloader import DownloadManager, choose_quality, get_ffmpeg_path
from app.kodik import KodikClient, KodikError

STATIC_DIR = get_resource_path("app", "static")
URI_ATTR_RE = re.compile(r'URI="([^"]+)"')

SVG_PLACEHOLDER = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="440" viewBox="0 0 300 440">'
    b'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    b'<stop offset="0%" stop-color="#1b2234"/><stop offset="100%" stop-color="#0f1420"/>'
    b'</linearGradient></defs>'
    b'<rect width="300" height="440" fill="url(#g)"/>'
    b'<circle cx="150" cy="195" r="38" fill="none" stroke="#6366f1" stroke-width="3" opacity="0.5"/>'
    b'<polygon points="140,178 140,212 170,195" fill="#818cf8" opacity="0.7"/>'
    b'<text x="150" y="268" text-anchor="middle" fill="#64748b" font-family="Segoe UI,sans-serif" font-size="13">TitleDownloader</text>'
    b"</svg>"
)


def find_free_port(preferred: int = 18765) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return preferred


def rewrite_m3u8(text: str, base_url: str) -> str:
    out_lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            if 'URI="' in line:
                def repl(m):
                    abs_u = urljoin(base_url, m.group(1))
                    ep = "/api/hls/playlist" if ".m3u8" in abs_u else "/api/hls/segment"
                    return f'URI="{ep}?url={quote(abs_u, safe="")}"'
                out_lines.append(URI_ATTR_RE.sub(repl, line))
            else:
                out_lines.append(line)
        else:
            abs_u = urljoin(base_url, line)
            ep = "/api/hls/playlist" if ".m3u8" in abs_u else "/api/hls/segment"
            out_lines.append(f"{ep}?url={quote(abs_u, safe='')}")
    return "\n".join(out_lines) + "\n"


def _pick_folder_dialog(initial_dir: str) -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(initialdir=initial_dir or os.path.expanduser("~"), title="Выберите папку для загрузок")
        root.destroy()
        return folder or ""
    except Exception:
        return ""


def _save_json_dialog(initial_dir: str, default_name: str) -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.asksaveasfilename(
            initialdir=initial_dir or os.path.expanduser("~"),
            initialfile=default_name,
            defaultextension=".json",
            filetypes=[("JSON файлы", "*.json"), ("Все файлы", "*.*")],
            title="Сохранить файл переноса TitleDownloader",
        )
        root.destroy()
        return path or ""
    except Exception:
        return ""


class ImageCache:
    def __init__(self, max_items: int = 180, max_bytes: int = 20 * 1024 * 1024):
        self.max_items = max_items
        self.max_bytes = max_bytes
        self._store = OrderedDict()
        self._total_bytes = 0

    def get(self, key: str):
        val = self._store.get(key)
        if val is not None:
            self._store.move_to_end(key)
        return val

    def set(self, key: str, content_type: str, data: bytes):
        if len(data) > 2 * 1024 * 1024:
            return
        old = self._store.pop(key, None)
        if old is not None:
            self._total_bytes -= len(old[1])
        self._store[key] = (content_type, data)
        self._total_bytes += len(data)
        while len(self._store) > self.max_items or self._total_bytes > self.max_bytes:
            _, evicted = self._store.popitem(last=False)
            self._total_bytes -= len(evicted[1])

    def clear(self):
        self._store.clear()
        self._total_bytes = 0


class AppServer:
    def __init__(self, window_controller=None):
        self.storage = Storage()
        self.kodik = KodikClient(self.storage)
        self.downloader = DownloadManager(self.storage, self.kodik)
        self.window_controller = window_controller
        self._image_cache = ImageCache()
        self._host_failures = {}
        self._host_blocked_until = {}
        self.app = self._create_app()

    def _is_host_blocked(self, host: str) -> bool:
        until = self._host_blocked_until.get(host, 0.0)
        if until and time.monotonic() < until:
            return True
        if until:
            self._host_blocked_until.pop(host, None)
            self._host_failures.pop(host, None)
        return False

    def _record_host_failure(self, host: str):
        cnt = self._host_failures.get(host, 0) + 1
        self._host_failures[host] = cnt
        if cnt >= 2:
            self._host_blocked_until[host] = time.monotonic() + 120.0

    def _record_host_success(self, host: str):
        self._host_failures.pop(host, None)
        self._host_blocked_until.pop(host, None)

    async def _on_startup(self, app):
        self.downloader.start()
        asyncio.create_task(self.kodik.warmup())

    async def _on_cleanup(self, app):
        await self.downloader.stop()
        await self.kodik.close()

    def _create_app(self) -> web.Application:
        app = web.Application(client_max_size=16 * 1024 * 1024)
        app.on_startup.append(self._on_startup)
        app.on_cleanup.append(self._on_cleanup)

        app.router.add_get("/", self.handle_index)
        app.router.add_get("/api/health", self.handle_health)
        app.router.add_get("/api/window/state", self.handle_window_state)
        app.router.add_post("/api/window/pip", self.handle_window_pip)
        app.router.add_get("/api/catalog", self.handle_catalog)
        app.router.add_get("/api/search", self.handle_search)
        app.router.add_get("/api/translations", self.handle_translations)
        app.router.add_post("/api/resolve", self.handle_resolve)
        app.router.add_post("/api/prefetch", self.handle_prefetch)
        app.router.add_post("/api/export-links", self.handle_export_links)
        app.router.add_get("/api/hls/playlist", self.handle_hls_playlist)
        app.router.add_get("/api/hls/segment", self.handle_hls_segment)
        app.router.add_get("/api/image", self.handle_image)
        app.router.add_get("/api/downloads", self.handle_downloads_list)
        app.router.add_post("/api/downloads", self.handle_downloads_add)
        app.router.add_post("/api/downloads/clear", self.handle_downloads_clear)
        app.router.add_post("/api/downloads/{task_id}/{action}", self.handle_downloads_action)
        app.router.add_get("/api/offline", self.handle_offline_list)
        app.router.add_post("/api/offline/delete", self.handle_offline_delete)
        app.router.add_get("/api/local-video", self.handle_local_video)
        app.router.add_post("/api/open-file", self.handle_open_file)
        app.router.add_post("/api/open-folder", self.handle_open_folder)
        app.router.add_post("/api/open-external-player", self.handle_open_external_player)
        app.router.add_post("/api/pick-folder", self.handle_pick_folder)
        app.router.add_get("/api/history", self.handle_history_get)
        app.router.add_post("/api/history", self.handle_history_save)
        app.router.add_delete("/api/history", self.handle_history_clear)
        app.router.add_post("/api/history/remove", self.handle_history_remove)
        app.router.add_get("/api/bookmarks", self.handle_bookmarks_get)
        app.router.add_post("/api/bookmarks/toggle", self.handle_bookmarks_toggle)
        app.router.add_get("/api/transfer/summary", self.handle_transfer_summary)
        app.router.add_get("/api/transfer/export", self.handle_transfer_export)
        app.router.add_post("/api/transfer/export-file", self.handle_transfer_export_file)
        app.router.add_post("/api/transfer/export-quick", self.handle_transfer_export_quick)
        app.router.add_post("/api/transfer/preview", self.handle_transfer_preview)
        app.router.add_post("/api/transfer/import", self.handle_transfer_import)
        app.router.add_get("/api/settings", self.handle_settings_get)
        app.router.add_post("/api/settings", self.handle_settings_update)
        app.router.add_post("/api/diagnostics", self.handle_diagnostics)
        app.router.add_static("/static", STATIC_DIR, show_index=False)
        return app

    async def handle_index(self, request: web.Request):
        return web.FileResponse(STATIC_DIR / "index.html")

    async def handle_health(self, request: web.Request):
        return web.json_response({"ok": True, "ffmpeg": bool(get_ffmpeg_path()), "mirrors": MIRROR_DOMAINS})

    async def handle_window_state(self, request: web.Request):
        wc = self.window_controller
        return web.json_response(
            {
                "desktop": bool(wc and wc.is_ready()),
                "pip": bool(wc and wc.pip_active),
            }
        )

    async def handle_window_pip(self, request: web.Request):
        wc = self.window_controller
        if not wc or not wc.is_ready():
            return web.json_response({"ok": False, "desktop": False, "pip": False})
        body = await request.json()
        enabled = bool(body.get("enabled", False))
        ok = await asyncio.to_thread(wc.set_pip, enabled)
        return web.json_response({"ok": ok, "desktop": True, "pip": wc.pip_active})

    async def handle_catalog(self, request: web.Request):
        q = request.rel_url.query
        try:
            data = await self.kodik.catalog(
                types=q.get("types", "anime-serial,anime"),
                sort=q.get("sort", "updated_at"),
                translation_type=q.get("translation_type", ""),
                limit=int(q.get("limit", "36")),
                next_page=q.get("next_page", ""),
                group=q.get("group", "1") != "0",
            )
            return web.json_response(data)
        except KodikError as e:
            return web.json_response({"error": str(e)}, status=502)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_search(self, request: web.Request):
        q = request.rel_url.query
        query = q.get("q", "").strip()
        next_page = q.get("next_page", "")
        if not query and not next_page:
            return web.json_response({"total": 0, "next_page": "", "items": []})
        try:
            data = await self.kodik.search(
                query=query,
                mode=q.get("mode", "title"),
                types=q.get("types", ""),
                translation_type=q.get("translation_type", ""),
                sort=q.get("sort", "imdb_rating"),
                limit=int(q.get("limit", "50")),
                next_page=next_page,
                group=q.get("group", "1") != "0",
            )
            return web.json_response(data)
        except KodikError as e:
            return web.json_response({"error": str(e)}, status=502)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_translations(self, request: web.Request):
        q = request.rel_url.query
        try:
            year = int(q.get("year") or 0)
        except Exception:
            year = 0
        try:
            data = await self.kodik.get_all_translations(
                shikimori_id=q.get("shikimori_id", ""),
                kinopoisk_id=q.get("kinopoisk_id", ""),
                imdb_id=q.get("imdb_id", ""),
                mdl_id=q.get("mdl_id", ""),
                title=q.get("title", ""),
                year=year,
            )
            return web.json_response(data)
        except KodikError as e:
            return web.json_response({"error": str(e)}, status=502)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_resolve(self, request: web.Request):
        body = await request.json()
        embed_url = (body.get("embed_url") or "").strip()
        force_refresh = bool(body.get("force_refresh", False))
        if not embed_url:
            return web.json_response({"error": "Не передана ссылка на эпизод"}, status=400)
        try:
            info = await self.kodik.extract_video_links(embed_url, force_refresh=force_refresh)
            settings = self.storage.get_settings()
            direct_allowed = settings.get("network_mode", "direct") != "proxy"
            qualities = []
            for q_item in info["qualities"]:
                copy_q = dict(q_item)
                copy_q["proxy_url"] = f"/api/hls/playlist?url={quote(q_item['url'], safe='')}"
                qualities.append(copy_q)
            out = dict(info)
            out["qualities"] = qualities
            out["direct_allowed"] = direct_allowed
            return web.json_response(out)
        except KodikError as e:
            return web.json_response({"error": str(e)}, status=502)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_prefetch(self, request: web.Request):
        body = await request.json()
        embed_url = (body.get("embed_url") or "").strip()
        if embed_url:
            self.kodik.prefetch_video(embed_url)
        return web.json_response({"ok": True})

    async def handle_export_links(self, request: web.Request):
        body = await request.json()
        episodes = body.get("episodes") or []
        req_quality = body.get("quality") or "max"
        sem = asyncio.Semaphore(6)

        async def resolve_one(idx: int, ep: dict):
            async with sem:
                try:
                    info = await self.kodik.extract_video_links(ep.get("embed_url", ""))
                    chosen = choose_quality(info["qualities"], req_quality)
                    return idx, {
                        "title": ep.get("title", ""),
                        "season": ep.get("season", 0),
                        "episode": ep.get("episode", 0),
                        "quality": chosen.get("label", ""),
                        "url": chosen.get("url", ""),
                        "error": "",
                    }
                except Exception as e:
                    return idx, {
                        "title": ep.get("title", ""),
                        "season": ep.get("season", 0),
                        "episode": ep.get("episode", 0),
                        "quality": "",
                        "url": "",
                        "error": str(e),
                    }

        pairs = await asyncio.gather(*(resolve_one(i, ep) for i, ep in enumerate(episodes)))
        pairs.sort(key=lambda x: x[0])
        return web.json_response({"items": [p[1] for p in pairs]})

    async def handle_hls_playlist(self, request: web.Request):
        target = request.rel_url.query.get("url", "")
        if not target or not target.startswith(("http://", "https://")):
            return web.Response(status=400, text="Invalid url")
        session = self.kodik.get_shared_session()
        last_err = ""
        for attempt in range(3):
            try:
                async with session.get(target, timeout=ClientTimeout(total=12)) as resp:
                    if resp.status != 200:
                        last_err = f"HTTP {resp.status}"
                        await asyncio.sleep(0.3)
                        continue
                    text = await resp.text(errors="replace")
                    final_url = str(resp.url)
                    rewritten = rewrite_m3u8(text, final_url)
                    return web.Response(
                        text=rewritten,
                        content_type="application/vnd.apple.mpegurl",
                        headers={
                            "Access-Control-Allow-Origin": "*",
                            "Cache-Control": "no-cache",
                        },
                    )
            except Exception as e:
                last_err = str(e)
                await asyncio.sleep(0.3)
        return web.Response(status=502, text=f"Playlist proxy error: {last_err}")

    async def handle_hls_segment(self, request: web.Request):
        target = request.rel_url.query.get("url", "")
        if not target or not target.startswith(("http://", "https://")):
            return web.Response(status=400, text="Invalid url")
        session = self.kodik.get_shared_session()
        req_headers = {}
        if "Range" in request.headers:
            req_headers["Range"] = request.headers["Range"]
        last_err = ""
        for attempt in range(3):
            try:
                async with session.get(target, headers=req_headers, timeout=ClientTimeout(total=25)) as resp:
                    if resp.status not in (200, 206):
                        last_err = f"HTTP {resp.status}"
                        await asyncio.sleep(0.25)
                        continue
                    resp_headers = {
                        "Access-Control-Allow-Origin": "*",
                        "Cache-Control": "public, max-age=3600",
                    }
                    ct = resp.headers.get("Content-Type") or "video/mp2t"
                    if "Content-Length" in resp.headers:
                        resp_headers["Content-Length"] = resp.headers["Content-Length"]
                    if "Content-Range" in resp.headers:
                        resp_headers["Content-Range"] = resp.headers["Content-Range"]
                    stream = web.StreamResponse(status=resp.status, headers=resp_headers)
                    stream.content_type = ct.split(";")[0].strip()
                    await stream.prepare(request)
                    async for chunk in resp.content.iter_chunked(65536):
                        await stream.write(chunk)
                    await stream.write_eof()
                    return stream
            except (ConnectionResetError, asyncio.CancelledError):
                return web.Response(status=499)
            except Exception as e:
                last_err = str(e)
                await asyncio.sleep(0.25)
        return web.Response(status=502, text=f"Segment proxy error: {last_err}")

    async def handle_image(self, request: web.Request):
        raw_urls = request.rel_url.query.get("urls", "")
        raw_single = request.rel_url.query.get("url", "")
        candidates = []
        for part in raw_urls.split("|") if raw_urls else [raw_single]:
            u = part.strip()
            if u.startswith(("http://", "https://")) and u not in candidates:
                candidates.append(u)
                if "shikimori.io" in u:
                    alt = u.replace("shikimori.io", "shikimori.one")
                    if alt not in candidates:
                        candidates.append(alt)
                elif "shikimori.one" in u:
                    alt = u.replace("shikimori.one", "shikimori.io")
                    if alt not in candidates:
                        candidates.append(alt)

        if not candidates:
            return web.Response(
                body=SVG_PLACEHOLDER,
                content_type="image/svg+xml",
                headers={"Cache-Control": "no-store"},
            )

        for url in candidates:
            cached = self._image_cache.get(url)
            if cached is not None:
                return web.Response(
                    body=cached[1],
                    content_type=cached[0],
                    headers={"Cache-Control": "public, max-age=86400"},
                )

        session = self.kodik.get_shared_session()
        ordered = [u for u in candidates if not self._is_host_blocked(urlparse(u).netloc)]
        if not ordered:
            ordered = candidates

        for url in ordered:
            host = urlparse(url).netloc
            try:
                async with session.get(url, timeout=ClientTimeout(total=4.5, connect=2.5)) as resp:
                    ct = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                    if resp.status == 200 and ct.startswith("image/"):
                        data = await resp.read()
                        if len(data) > 200:
                            self._record_host_success(host)
                            self._image_cache.set(url, ct, data)
                            return web.Response(
                                body=data,
                                content_type=ct,
                                headers={"Cache-Control": "public, max-age=86400"},
                            )
                    if resp.status in (403, 429, 502, 503, 522, 524):
                        self._record_host_failure(host)
            except Exception:
                self._record_host_failure(host)
                continue

        return web.Response(
            body=SVG_PLACEHOLDER,
            content_type="image/svg+xml",
            headers={"Cache-Control": "no-store"},
        )

    async def handle_downloads_list(self, request: web.Request):
        return web.json_response(
            {
                "tasks": self.downloader.list_tasks(),
                "active_count": self.downloader.active_count(),
                "ffmpeg_available": bool(get_ffmpeg_path()),
            }
        )

    async def handle_downloads_add(self, request: web.Request):
        body = await request.json()
        items = body.get("items") or []
        if not items:
            return web.json_response({"error": "Список загрузок пуст"}, status=400)
        added = self.downloader.add_downloads(items)
        return web.json_response({"added": added, "tasks": self.downloader.list_tasks()})

    async def handle_downloads_clear(self, request: web.Request):
        self.downloader.clear_finished()
        return web.json_response({"tasks": self.downloader.list_tasks()})

    async def handle_downloads_action(self, request: web.Request):
        task_id = request.match_info["task_id"]
        action = request.match_info["action"]
        actions = {
            "pause": self.downloader.pause,
            "resume": self.downloader.resume,
            "retry": self.downloader.retry,
            "cancel": self.downloader.cancel,
            "remove": self.downloader.remove,
        }
        fn = actions.get(action)
        if not fn:
            return web.json_response({"error": "Неизвестное действие"}, status=400)
        ok = fn(task_id)
        return web.json_response({"ok": ok, "tasks": self.downloader.list_tasks()})

    async def handle_open_file(self, request: web.Request):
        body = await request.json()
        ok = self.downloader.open_file(body.get("path", ""))
        return web.json_response({"ok": ok})

    async def handle_offline_list(self, request: web.Request):
        groups = await asyncio.to_thread(scan_offline_library, self.storage)
        total_files = sum(g["count"] for g in groups)
        return web.json_response(
            {
                "groups": groups,
                "total_files": total_files,
                "download_dir": self.storage.get_settings().get("download_dir", ""),
            }
        )

    async def handle_offline_delete(self, request: web.Request):
        body = await request.json()
        raw_path = (body.get("path") or "").strip()
        target = is_path_allowed_offline(self.storage, raw_path)
        if target is None:
            return web.json_response({"ok": False, "error": "Файл не найден или недоступен"}, status=404)
        roots = get_allowed_offline_roots(self.storage)
        try:
            target.unlink()
            parent = target.parent
            if parent not in roots and parent.is_dir():
                try:
                    if not any(parent.iterdir()):
                        parent.rmdir()
                except OSError:
                    pass
        except OSError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=500)
        groups = await asyncio.to_thread(scan_offline_library, self.storage)
        total_files = sum(g["count"] for g in groups)
        return web.json_response({"ok": True, "groups": groups, "total_files": total_files})

    async def handle_local_video(self, request: web.Request):
        raw_path = (request.rel_url.query.get("path") or "").strip()
        target = is_path_allowed_offline(self.storage, raw_path)
        if target is None:
            return web.Response(status=404, text="Local video not found")
        mime_map = {
            ".mp4": "video/mp4",
            ".m4v": "video/mp4",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
            ".ts": "video/mp2t",
        }
        headers = {
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-cache",
            "Content-Type": mime_map.get(target.suffix.lower(), "application/octet-stream"),
        }
        return web.FileResponse(target, headers=headers)

    async def handle_open_folder(self, request: web.Request):
        body = await request.json()
        path = body.get("path") or self.storage.get_settings().get("download_dir", "")
        ok = self.downloader.open_folder(path)
        return web.json_response({"ok": ok})

    async def handle_open_external_player(self, request: web.Request):
        body = await request.json()
        m3u8_url = (body.get("url") or "").strip()
        title = (body.get("title") or "TitleDownloader Stream").strip()
        if not m3u8_url:
            return web.json_response({"ok": False, "error": "Нет ссылки"}, status=400)
        host = request.host
        proxied = f"http://{host}/api/hls/playlist?url={quote(m3u8_url, safe='')}"
        tmp_path = Path(tempfile.gettempdir()) / "td_stream_play.m3u8"
        tmp_path.write_text(f"#EXTM3U\n#EXTINF:-1,{title}\n{proxied}\n", encoding="utf-8")
        if sys.platform == "win32":
            os.startfile(str(tmp_path))
            return web.json_response({"ok": True, "path": str(tmp_path)})
        return web.json_response({"ok": False})

    async def handle_pick_folder(self, request: web.Request):
        current = self.storage.get_settings().get("download_dir", "")
        folder = await asyncio.to_thread(_pick_folder_dialog, current)
        return web.json_response({"folder": folder})

    async def handle_history_get(self, request: web.Request):
        return web.json_response({"items": self.storage.get_history()})

    async def handle_history_save(self, request: web.Request):
        body = await request.json()
        items = self.storage.save_history_entry(body)
        return web.json_response({"items": items})

    async def handle_history_remove(self, request: web.Request):
        body = await request.json()
        items = self.storage.remove_history_entry(body.get("key", ""))
        return web.json_response({"items": items})

    async def handle_history_clear(self, request: web.Request):
        self.storage.clear_history()
        return web.json_response({"items": []})

    async def handle_bookmarks_get(self, request: web.Request):
        return web.json_response({"items": self.storage.get_bookmarks()})

    async def handle_bookmarks_toggle(self, request: web.Request):
        body = await request.json()
        res = self.storage.toggle_bookmark(body)
        return web.json_response(res)

    async def handle_transfer_summary(self, request: web.Request):
        return web.json_response(self.storage.get_transfer_counts())

    async def handle_transfer_export(self, request: web.Request):
        q = request.rel_url.query
        inc_h = q.get("history", "1") != "0"
        inc_b = q.get("bookmarks", "1") != "0"
        payload = self.storage.export_transfer_data(include_history=inc_h, include_bookmarks=inc_b)
        fname = make_transfer_filename(payload.get("exported_at"))
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        return web.Response(
            body=raw,
            content_type="application/json",
            charset="utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )

    async def handle_transfer_export_file(self, request: web.Request):
        body = await request.json()
        inc_h = bool(body.get("include_history", True))
        inc_b = bool(body.get("include_bookmarks", True))
        if not inc_h and not inc_b:
            return web.json_response({"ok": False, "error": "Выберите хотя бы историю или закладки"}, status=400)
        payload = self.storage.export_transfer_data(include_history=inc_h, include_bookmarks=inc_b)
        fname = make_transfer_filename(payload.get("exported_at"))
        init_dir = self.storage.get_settings().get("download_dir", "")
        target_str = await asyncio.to_thread(_save_json_dialog, init_dir, fname)
        if not target_str:
            return web.json_response({"ok": False, "cancelled": True})
        target = Path(target_str)
        if target.suffix.lower() != ".json":
            target = target.with_suffix(".json")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=500)
        return web.json_response(
            {
                "ok": True,
                "cancelled": False,
                "path": str(target),
                "filename": target.name,
                "history_count": len(payload.get("history") or []),
                "bookmarks_count": len(payload.get("bookmarks") or []),
            }
        )

    async def handle_transfer_export_quick(self, request: web.Request):
        body = await request.json()
        inc_h = bool(body.get("include_history", True))
        inc_b = bool(body.get("include_bookmarks", True))
        if not inc_h and not inc_b:
            return web.json_response({"ok": False, "error": "Выберите хотя бы историю или закладки"}, status=400)
        payload = self.storage.export_transfer_data(include_history=inc_h, include_bookmarks=inc_b)
        fname = make_transfer_filename(payload.get("exported_at"))
        dl_dir = Path(self.storage.get_settings().get("download_dir") or os.path.expanduser("~"))
        try:
            dl_dir.mkdir(parents=True, exist_ok=True)
            target = dl_dir / fname
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=500)
        return web.json_response(
            {
                "ok": True,
                "path": str(target),
                "filename": target.name,
                "history_count": len(payload.get("history") or []),
                "bookmarks_count": len(payload.get("bookmarks") or []),
            }
        )

    async def handle_transfer_preview(self, request: web.Request):
        body = await request.json()
        raw_data = body.get("data")
        inc_h = bool(body.get("include_history", True))
        inc_b = bool(body.get("include_bookmarks", True))
        prefer_imp = bool(body.get("prefer_import", False))
        try:
            preview = self.storage.preview_transfer_data(
                raw_data,
                include_history=inc_h,
                include_bookmarks=inc_b,
                prefer_import=prefer_imp,
            )
            return web.json_response({"ok": True, "preview": preview})
        except ValueError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        except Exception as e:
            return web.json_response({"ok": False, "error": f"Ошибка чтения файла: {e}"}, status=400)

    async def handle_transfer_import(self, request: web.Request):
        body = await request.json()
        raw_data = body.get("data")
        inc_h = bool(body.get("include_history", True))
        inc_b = bool(body.get("include_bookmarks", True))
        prefer_imp = bool(body.get("prefer_import", False))
        if not inc_h and not inc_b:
            return web.json_response({"ok": False, "error": "Выберите хотя бы историю или закладки"}, status=400)
        try:
            result = self.storage.import_transfer_data(
                raw_data,
                include_history=inc_h,
                include_bookmarks=inc_b,
                prefer_import=prefer_imp,
            )
            return web.json_response(
                {
                    "ok": True,
                    "result": result,
                    "history": self.storage.get_history(),
                    "bookmarks": self.storage.get_bookmarks(),
                }
            )
        except ValueError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        except Exception as e:
            return web.json_response({"ok": False, "error": f"Ошибка импорта: {e}"}, status=400)

    async def handle_settings_get(self, request: web.Request):
        return web.json_response(
            {
                "settings": self.storage.get_settings(),
                "mirrors": MIRROR_DOMAINS,
                "ffmpeg_available": bool(get_ffmpeg_path()),
                "has_default_token": bool(DEFAULT_TOKEN),
            }
        )

    async def handle_settings_update(self, request: web.Request):
        body = await request.json()
        updated = self.storage.update_settings(body)
        self.kodik.clear_caches()
        self._host_failures.clear()
        self._host_blocked_until.clear()
        return web.json_response({"settings": updated})

    async def handle_diagnostics(self, request: web.Request):
        report = await self.kodik.test_connection()
        return web.json_response(report)
