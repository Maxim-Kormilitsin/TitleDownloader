import asyncio
import base64
import hashlib
import json
import os
import random
import re
import shutil
import socket
import struct
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse, urlunparse

import httpx

_ORIG_GETADDRINFO = socket.getaddrinfo
_DNS_LOCK = threading.RLock()
_DNS_CACHE = {}
_DNS_INFLIGHT = {}
_DNS_SERVERS = ("77.88.8.8", "77.88.8.1", "8.8.8.8", "1.1.1.1")


def _is_ip_literal(host: str) -> bool:
    for fam in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.inet_pton(fam, host)
            return True
        except OSError:
            pass
    return False


def _udp_dns_race_a(host: str, servers: tuple = _DNS_SERVERS, timeout: float = 1.0) -> list:
    txid = random.randint(1, 65534)
    labels = b"".join(bytes([len(p)]) + p.encode("ascii", errors="ignore") for p in host.strip(".").split(".") if p)
    pkt = struct.pack(">HHHHHH", txid, 0x0100, 1, 0, 0, 0) + labels + b"\x00" + struct.pack(">HH", 1, 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        for srv in servers:
            try:
                sock.sendto(pkt, (srv, 53))
            except OSError:
                pass
        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                return []
            sock.settimeout(rem)
            data, _ = sock.recvfrom(2048)
            if len(data) < 12 or struct.unpack(">H", data[:2])[0] != txid:
                continue
            qdcount, ancount = struct.unpack(">HH", data[4:8])
            pos = 12
            for _ in range(qdcount):
                while pos < len(data):
                    ln = data[pos]
                    if ln == 0:
                        pos += 1
                        break
                    if (ln & 0xC0) == 0xC0:
                        pos += 2
                        break
                    pos += 1 + ln
                pos += 4
            ips = []
            for _ in range(ancount):
                if pos >= len(data):
                    break
                if (data[pos] & 0xC0) == 0xC0:
                    pos += 2
                else:
                    while pos < len(data):
                        ln = data[pos]
                        if ln == 0:
                            pos += 1
                            break
                        if (ln & 0xC0) == 0xC0:
                            pos += 2
                            break
                        pos += 1 + ln
                if pos + 10 > len(data):
                    break
                rtype, rclass, _ttl, rdlen = struct.unpack(">HHIH", data[pos : pos + 10])
                pos += 10
                if rtype == 1 and rclass == 1 and rdlen == 4 and pos + 4 <= len(data):
                    ips.append(socket.inet_ntoa(data[pos : pos + 4]))
                pos += rdlen
            if ips:
                return ips
    except OSError:
        return []
    finally:
        sock.close()


def _evict_dns_host(host: str):
    if not host:
        return
    with _DNS_LOCK:
        _DNS_CACHE.pop(host.strip().lower(), None)


def _race_resolve_host(h: str, host_arg, port, family, socktype, sockproto, flags):
    win_ev = threading.Event()
    sys_done = threading.Event()
    udp_done = threading.Event()
    box = {"res": None, "v4": None}
    lock = threading.Lock()

    def _run_sys():
        try:
            try:
                res = _ORIG_GETADDRINFO(host_arg, port, socket.AF_INET, socktype, sockproto, flags)
            except OSError:
                res = _ORIG_GETADDRINFO(host_arg, port, family, socktype, sockproto, flags)
            if res:
                v4 = []
                for item in res:
                    if item[0] == socket.AF_INET and item[4][0] not in v4:
                        v4.append(item[4][0])
                with lock:
                    if box["res"] is None:
                        box["res"] = res
                        box["v4"] = v4 or None
                        win_ev.set()
        except OSError:
            pass
        finally:
            sys_done.set()

    def _run_udp():
        try:
            ips = _udp_dns_race_a(h, _DNS_SERVERS, timeout=1.5)
            if ips:
                with lock:
                    if box["res"] is None:
                        box["v4"] = ips
                        win_ev.set()
        except OSError:
            pass
        finally:
            udp_done.set()

    t_sys = threading.Thread(target=_run_sys, daemon=True)
    t_sys.start()

    deadline_grace = time.monotonic() + 0.4
    while not win_ev.is_set() and not sys_done.is_set():
        rem = deadline_grace - time.monotonic()
        if rem <= 0:
            break
        win_ev.wait(min(0.05, rem))

    if win_ev.is_set():
        return box["res"], box["v4"]

    t_udp = threading.Thread(target=_run_udp, daemon=True)
    t_udp.start()

    deadline_all = time.monotonic() + 2.6
    while not win_ev.is_set():
        if sys_done.is_set() and udp_done.is_set():
            break
        rem = deadline_all - time.monotonic()
        if rem <= 0:
            break
        win_ev.wait(min(0.05, rem))

    return box["res"], box["v4"]


def _resilient_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if not host:
        return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    h_raw = host.decode("ascii", errors="ignore") if isinstance(host, (bytes, bytearray)) else str(host)
    h = h_raw.strip().lower()
    if not h or h in ("localhost", "127.0.0.1", "::1") or _is_ip_literal(h):
        return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    if family == socket.AF_INET6:
        return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)

    try:
        port_num = int(port) if port is not None else 0
    except (TypeError, ValueError):
        return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)

    socktype = type or socket.SOCK_STREAM
    sockproto = proto or (socket.IPPROTO_TCP if socktype == socket.SOCK_STREAM else socket.IPPROTO_UDP)

    now = time.monotonic()
    with _DNS_LOCK:
        cached = _DNS_CACHE.get(h)
        if cached and now - cached[0] < 300.0:
            return [(socket.AF_INET, socktype, sockproto, "", (ip, port_num)) for ip in cached[1]]
        inflight = _DNS_INFLIGHT.get(h)
        if inflight is None:
            inflight = threading.Event()
            _DNS_INFLIGHT[h] = inflight
            is_leader = True
        else:
            is_leader = False

    if not is_leader:
        inflight.wait(3.2)
        with _DNS_LOCK:
            cached = _DNS_CACHE.get(h)
            if cached and time.monotonic() - cached[0] < 300.0:
                return [(socket.AF_INET, socktype, sockproto, "", (ip, port_num)) for ip in cached[1]]

    try:
        res, v4 = _race_resolve_host(h, host, port, family, socktype, sockproto, flags)
        if v4:
            with _DNS_LOCK:
                _DNS_CACHE[h] = (time.monotonic(), v4)
        if res:
            return res
        if v4:
            return [(socket.AF_INET, socktype, sockproto, "", (ip, port_num)) for ip in v4]
        raise socket.gaierror(socket.EAI_NONAME, f"DNS lookup failed for {h}")
    finally:
        if is_leader:
            with _DNS_LOCK:
                ev = _DNS_INFLIGHT.pop(h, None)
            if ev is not None:
                ev.set()


socket.getaddrinfo = _resilient_getaddrinfo

MIRROR_DOMAINS = [
    "kodikplayer.com",
    "kodik.info",
    "aniqit.com",
]

API_HOSTS = [
    "https://kodik-api.com",
]

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36"
)

POPULAR_STUDIOS = [
    "anilibria",
    "aniliberty",
    "studio band",
    "студийная банда",
    "anidub",
    "дублированный",
    "дубляж",
    "shiza",
    "jam",
    "animevost",
    "animedia",
    "anistar",
    "kansai",
    "ancord",
    "dream cast",
    "crunchyroll",
]

INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')

AAC_SAMPLE_RATES = [
    96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050,
    16000, 12000, 11025, 8000, 7350, 0, 0, 0,
]


def load_default_token() -> str:
    env_tok = (os.environ.get("TD_API_TOKEN") or os.environ.get("KODIK_API_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    for mod_name in ("_embedded_token", "src._embedded_token"):
        try:
            mod = __import__(mod_name, fromlist=["get_token"])
            emb = (mod.get_token() or "").strip()
            if emb:
                return emb
        except Exception:
            pass
    here = Path(__file__).resolve().parent
    candidates = [
        here / "token.local",
        here.parent / "token.local",
        here.parent.parent / "token.local",
        Path.cwd() / "token.local",
    ]
    for path in candidates:
        try:
            if path.is_file():
                tok = path.read_text(encoding="utf-8").strip()
                if tok:
                    return tok
        except OSError:
            pass
    return ""


DEFAULT_TOKEN = load_default_token()


def is_android_env() -> bool:
    if os.environ.get("ANDROID_ROOT") or os.environ.get("ANDROID_DATA"):
        return True
    if os.path.exists("/system/build.prop"):
        return True
    return False


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".td_probe_{uuid.uuid4().hex[:8]}"
        probe.write_bytes(b"1")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_app_data_dir() -> Path:
    flet_data = os.environ.get("FLET_APP_STORAGE_DATA")
    if flet_data:
        p = Path(flet_data)
        if _is_dir_writable(p):
            return p
    home_dir = Path.home() / ".titledownloader"
    if _is_dir_writable(home_dir):
        return home_dir
    fallback = Path(__file__).resolve().parent.parent / "data"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def get_default_downloads_dir() -> str:
    if is_android_env():
        pub = Path("/storage/emulated/0/Download/TitleDownloader")
        if _is_dir_writable(pub):
            return str(pub)
        app_dl = get_app_data_dir() / "Downloads"
        if _is_dir_writable(app_dl):
            return str(app_dl)
    dl = Path.home() / "Downloads" / "TitleDownloader"
    if _is_dir_writable(dl):
        return str(dl)
    fallback = get_app_data_dir() / "Downloads"
    fallback.mkdir(parents=True, exist_ok=True)
    return str(fallback)


def get_temp_base_dir() -> Path:
    flet_tmp = os.environ.get("FLET_APP_STORAGE_TEMP")
    if flet_tmp:
        p = Path(flet_tmp)
        if _is_dir_writable(p):
            return p
    return Path(tempfile.gettempdir())


DEFAULT_SETTINGS = {
    "download_dir": "",
    "default_quality": "max",
    "max_concurrent_downloads": 2,
    "segment_concurrency": 6,
    "remux_mp4": True,
    "create_subfolders": True,
    "auto_next_episode": True,
    "group_results": True,
    "network_mode": "direct",
    "proxy_url": "",
    "api_token": "",
    "preferred_mirror": "auto",
    "theme_mode": "dark",
}


class Storage:
    def __init__(self):
        self._lock = threading.RLock()
        self._dir = get_app_data_dir()
        self._settings_path = self._dir / "settings.json"
        self._history_path = self._dir / "history.json"
        self._bookmarks_path = self._dir / "bookmarks.json"
        self._downloads_path = self._dir / "downloads_history.json"
        self._settings = self._load_settings()
        self._history = self._load_json(self._history_path, [])
        self._bookmarks = self._load_json(self._bookmarks_path, [])
        self._downloads_history = self._load_json(self._downloads_path, [])

    def _load_json(self, path: Path, default):
        if not path.exists():
            return default
        try:
            with path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def _save_json(self, path: Path, data):
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    def _load_settings(self) -> dict:
        data = dict(DEFAULT_SETTINGS)
        loaded = self._load_json(self._settings_path, {})
        dirty = False
        if isinstance(loaded, dict):
            data.update(loaded)
        if not data.get("download_dir"):
            data["download_dir"] = get_default_downloads_dir()
        if DEFAULT_TOKEN and data.get("api_token") == DEFAULT_TOKEN:
            data["api_token"] = ""
            dirty = True
        if dirty:
            try:
                self._save_json(self._settings_path, data)
            except OSError:
                pass
        return data

    def get_effective_token(self) -> str:
        with self._lock:
            custom = (self._settings.get("api_token") or "").strip()
            return custom or DEFAULT_TOKEN

    def get_settings(self) -> dict:
        with self._lock:
            return dict(self._settings)

    def update_settings(self, patch: dict) -> dict:
        with self._lock:
            for key in DEFAULT_SETTINGS:
                if key in patch:
                    self._settings[key] = patch[key]
            if not self._settings.get("download_dir"):
                self._settings["download_dir"] = get_default_downloads_dir()
            if DEFAULT_TOKEN and self._settings.get("api_token") == DEFAULT_TOKEN:
                self._settings["api_token"] = ""
            try:
                Path(self._settings["download_dir"]).mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
            self._save_json(self._settings_path, self._settings)
            return dict(self._settings)

    def get_history(self) -> list:
        with self._lock:
            return list(self._history)

    def save_history_entry(self, entry: dict) -> list:
        with self._lock:
            key = entry.get("group_key") or entry.get("kodik_id") or entry.get("title")
            now = int(time.time())
            entry["updated_at"] = now
            existing = next(
                (x for x in self._history if (x.get("group_key") or x.get("kodik_id") or x.get("title")) == key),
                None,
            )
            progress = {}
            if existing:
                old_prog = existing.get("episodes_progress")
                if isinstance(old_prog, dict):
                    progress.update(old_prog)
                elif existing.get("time"):
                    old_key = f"{int(existing.get('season') or 0)}:{int(existing.get('episode') or 1)}"
                    progress[old_key] = {
                        "time": int(existing.get("time") or 0),
                        "duration": int(existing.get("duration") or 0),
                        "updated_at": int(existing.get("updated_at") or now),
                    }
            ep_key = f"{int(entry.get('season') or 0)}:{int(entry.get('episode') or 1)}"
            cur_time = int(entry.get("time") or 0)
            cur_dur = int(entry.get("duration") or 0)
            prev_ep = progress.get(ep_key) or {}
            if cur_time > 0 or not prev_ep:
                progress[ep_key] = {
                    "time": cur_time,
                    "duration": cur_dur or int(prev_ep.get("duration") or 0),
                    "updated_at": now,
                }
            entry["episodes_progress"] = progress
            filtered = [x for x in self._history if (x.get("group_key") or x.get("kodik_id") or x.get("title")) != key]
            filtered.insert(0, entry)
            self._history = filtered[:500]
            self._save_json(self._history_path, self._history)
            return list(self._history)

    def remove_history_entry(self, key: str) -> list:
        with self._lock:
            self._history = [x for x in self._history if (x.get("group_key") or x.get("kodik_id") or x.get("title")) != key]
            self._save_json(self._history_path, self._history)
            return list(self._history)

    def clear_history(self):
        with self._lock:
            self._history = []
            self._save_json(self._history_path, self._history)

    def get_bookmarks(self) -> list:
        with self._lock:
            return list(self._bookmarks)

    def is_bookmarked(self, item: dict) -> bool:
        with self._lock:
            key = item.get("group_key") or item.get("kodik_id") or item.get("title")
            return any((x.get("group_key") or x.get("kodik_id") or x.get("title")) == key for x in self._bookmarks)

    def toggle_bookmark(self, item: dict) -> dict:
        with self._lock:
            key = item.get("group_key") or item.get("kodik_id") or item.get("title")
            exists = any((x.get("group_key") or x.get("kodik_id") or x.get("title")) == key for x in self._bookmarks)
            if exists:
                self._bookmarks = [x for x in self._bookmarks if (x.get("group_key") or x.get("kodik_id") or x.get("title")) != key]
                saved = False
            else:
                copy_item = dict(item)
                copy_item["saved_at"] = int(time.time())
                self._bookmarks.insert(0, copy_item)
                saved = True
            self._save_json(self._bookmarks_path, self._bookmarks)
            return {"saved": saved, "bookmarks": list(self._bookmarks)}

    def get_downloads_history(self) -> list:
        with self._lock:
            return list(self._downloads_history)

    def save_downloads_history(self, items: list):
        with self._lock:
            self._downloads_history = items[:200]
            self._save_json(self._downloads_path, self._downloads_history)

    def get_transfer_counts(self) -> dict:
        with self._lock:
            h_cnt = sum(1 for x in self._history if not _is_offline_entry(x))
            b_cnt = sum(1 for x in self._bookmarks if not _is_offline_entry(x))
            return {
                "history_count": h_cnt,
                "bookmarks_count": b_cnt,
                "suggested_filename": make_transfer_filename(),
            }

    def export_transfer_data(self, include_history: bool = True, include_bookmarks: bool = True) -> dict:
        with self._lock:
            hist = []
            if include_history:
                for x in self._history:
                    cleaned = _sanitize_history_item(x)
                    if cleaned:
                        hist.append(cleaned)
            bmk = []
            if include_bookmarks:
                for x in self._bookmarks:
                    cleaned = _sanitize_bookmark_item(x)
                    if cleaned:
                        bmk.append(cleaned)
            return {
                "app": "TitleDownloader",
                "format": "titledownloader-transfer",
                "version": 1,
                "exported_at": int(time.time()),
                "history": hist,
                "bookmarks": bmk,
            }

    def _compute_transfer_merge(
        self,
        parsed: dict,
        include_history: bool = True,
        include_bookmarks: bool = True,
        prefer_import: bool = False,
    ) -> tuple:
        new_history = [dict(x) for x in self._history]
        new_bookmarks = [dict(x) for x in self._bookmarks]

        h_added = 0
        h_updated = 0
        h_unchanged = 0
        h_matched_indices = set()

        if include_history:
            for inc in parsed.get("history") or []:
                inc_keys = _entry_match_keys(inc)
                match_idx = -1
                if inc_keys:
                    for idx, cur in enumerate(new_history):
                        if _is_offline_entry(cur):
                            continue
                        if inc_keys & _entry_match_keys(cur):
                            match_idx = idx
                            break
                if match_idx >= 0:
                    merged, changed = _merge_history_pair(new_history[match_idx], inc, prefer_import=prefer_import)
                    new_history[match_idx] = merged
                    if match_idx not in h_matched_indices:
                        h_matched_indices.add(match_idx)
                        if changed:
                            h_updated += 1
                        else:
                            h_unchanged += 1
                else:
                    new_history.append(dict(inc))
                    h_matched_indices.add(len(new_history) - 1)
                    h_added += 1
            new_history.sort(key=lambda x: _safe_int(x.get("updated_at"), 0), reverse=True)

        b_added = 0
        b_existing = 0
        b_matched_indices = set()

        if include_bookmarks:
            for inc in parsed.get("bookmarks") or []:
                inc_keys = _entry_match_keys(inc)
                match_idx = -1
                if inc_keys:
                    for idx, cur in enumerate(new_bookmarks):
                        if _is_offline_entry(cur):
                            continue
                        if inc_keys & _entry_match_keys(cur):
                            match_idx = idx
                            break
                if match_idx >= 0:
                    cur = dict(new_bookmarks[match_idx])
                    for field in ("poster", "posters", "shikimori_id", "kinopoisk_id", "imdb_id", "mdl_id", "title_orig", "quality"):
                        if not cur.get(field) and inc.get(field):
                            cur[field] = inc[field]
                    new_bookmarks[match_idx] = cur
                    if match_idx not in b_matched_indices:
                        b_matched_indices.add(match_idx)
                        b_existing += 1
                else:
                    new_bookmarks.append(dict(inc))
                    b_matched_indices.add(len(new_bookmarks) - 1)
                    b_added += 1
            new_bookmarks.sort(key=lambda x: _safe_int(x.get("saved_at"), 0), reverse=True)

        orig_h_online = sum(1 for x in self._history if not _is_offline_entry(x))
        orig_b_online = sum(1 for x in self._bookmarks if not _is_offline_entry(x))
        stats = {
            "exported_at": parsed.get("exported_at", 0),
            "version": parsed.get("version", 1),
            "file_history_count": len(parsed.get("history") or []),
            "file_bookmarks_count": len(parsed.get("bookmarks") or []),
            "history_added": h_added,
            "history_updated": h_updated,
            "history_unchanged": h_unchanged,
            "history_kept": max(0, orig_h_online - (h_updated + h_unchanged)),
            "bookmarks_added": b_added,
            "bookmarks_existing": b_existing,
            "bookmarks_kept": max(0, orig_b_online - b_existing),
            "total_history_after": len(new_history),
            "total_bookmarks_after": len(new_bookmarks),
        }
        return new_history, new_bookmarks, stats

    def preview_transfer_data(
        self,
        raw_payload,
        include_history: bool = True,
        include_bookmarks: bool = True,
        prefer_import: bool = False,
    ) -> dict:
        parsed = parse_transfer_payload(raw_payload)
        with self._lock:
            _, _, stats = self._compute_transfer_merge(
                parsed,
                include_history=include_history,
                include_bookmarks=include_bookmarks,
                prefer_import=prefer_import,
            )
            return stats

    def import_transfer_data(
        self,
        raw_payload,
        include_history: bool = True,
        include_bookmarks: bool = True,
        prefer_import: bool = False,
    ) -> dict:
        parsed = parse_transfer_payload(raw_payload)
        with self._lock:
            new_history, new_bookmarks, stats = self._compute_transfer_merge(
                parsed,
                include_history=include_history,
                include_bookmarks=include_bookmarks,
                prefer_import=prefer_import,
            )
            if include_history:
                self._history = new_history
                self._save_json(self._history_path, self._history)
            if include_bookmarks:
                self._bookmarks = new_bookmarks
                self._save_json(self._bookmarks_path, self._bookmarks)
            return stats


def make_transfer_filename(ts: float = None) -> str:
    now_lt = time.localtime(ts) if ts is not None else time.localtime()
    return f"TitleDownloader_{time.strftime('%Y%m%d_%H%M%S', now_lt)}.json"


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _is_offline_entry(entry: dict) -> bool:
    if not isinstance(entry, dict):
        return True
    if entry.get("is_offline"):
        return True
    gk = str(entry.get("group_key") or "")
    return gk.startswith("offline:")


def _entry_match_keys(entry: dict) -> set:
    if not isinstance(entry, dict):
        return set()
    keys = set()
    for field, tag in (
        ("shikimori_id", "shiki"),
        ("kinopoisk_id", "kp"),
        ("imdb_id", "imdb"),
        ("mdl_id", "mdl"),
    ):
        v = str(entry.get(field) or "").strip()
        if v:
            keys.add((tag, v.lower()))
    gk = str(entry.get("group_key") or "").strip()
    if gk and not gk.startswith("offline:"):
        keys.add(("gk", gk.lower()))
    kid = str(entry.get("kodik_id") or "").strip()
    if kid and not kid.startswith("offline:"):
        keys.add(("kodik", kid.lower()))
    if not keys:
        title = str(entry.get("title") or "").strip().lower()
        year = _safe_int(entry.get("year"), 0)
        if title:
            keys.add(("title", f"{title}:{year}"))
    return keys


def _normalize_episodes_progress(entry: dict) -> dict:
    out = {}
    raw = entry.get("episodes_progress")
    if isinstance(raw, dict):
        for k, rec in raw.items():
            if not isinstance(rec, dict):
                continue
            parts = str(k).split(":")
            if len(parts) != 2:
                continue
            s_num = max(0, _safe_int(parts[0], 0))
            ep_num = max(1, _safe_int(parts[1], 1))
            ek = f"{s_num}:{ep_num}"
            out[ek] = {
                "time": max(0, _safe_int(rec.get("time"), 0)),
                "duration": max(0, _safe_int(rec.get("duration"), 0)),
                "updated_at": max(0, _safe_int(rec.get("updated_at"), 0)),
            }
    s_cur = max(0, _safe_int(entry.get("season"), 0))
    ep_cur = max(1, _safe_int(entry.get("episode"), 1))
    t_cur = max(0, _safe_int(entry.get("time"), 0))
    d_cur = max(0, _safe_int(entry.get("duration"), 0))
    u_cur = max(0, _safe_int(entry.get("updated_at"), 0))
    cur_key = f"{s_cur}:{ep_cur}"
    if cur_key not in out and (t_cur > 0 or d_cur > 0):
        out[cur_key] = {"time": t_cur, "duration": d_cur, "updated_at": u_cur}
    return out


def _sanitize_history_item(entry: dict) -> dict:
    if not isinstance(entry, dict) or _is_offline_entry(entry):
        return None
    title = str(entry.get("title") or "").strip()
    gk = str(entry.get("group_key") or "").strip()
    kid = str(entry.get("kodik_id") or "").strip()
    if not (title or gk or kid):
        return None
    now = int(time.time())
    season = max(0, _safe_int(entry.get("season"), 0))
    episode = max(1, _safe_int(entry.get("episode"), 1))
    t_sec = max(0, _safe_int(entry.get("time"), 0))
    dur_sec = max(0, _safe_int(entry.get("duration"), 0))
    upd = max(0, _safe_int(entry.get("updated_at"), now)) or now
    prog = _normalize_episodes_progress(entry)
    return {
        "group_key": gk or kid or title,
        "kodik_id": kid,
        "title": title or "Без названия",
        "poster": str(entry.get("poster") or ""),
        "year": max(0, _safe_int(entry.get("year"), 0)),
        "shikimori_id": str(entry.get("shikimori_id") or "").strip(),
        "kinopoisk_id": str(entry.get("kinopoisk_id") or "").strip(),
        "imdb_id": str(entry.get("imdb_id") or "").strip(),
        "mdl_id": str(entry.get("mdl_id") or "").strip(),
        "translation_id": entry.get("translation_id"),
        "translation_title": str(entry.get("translation_title") or ""),
        "season": season,
        "episode": episode,
        "time": t_sec,
        "duration": dur_sec,
        "updated_at": upd,
        "episodes_progress": prog,
    }


def _sanitize_bookmark_item(entry: dict) -> dict:
    if not isinstance(entry, dict) or _is_offline_entry(entry):
        return None
    title = str(entry.get("title") or "").strip()
    gk = str(entry.get("group_key") or "").strip()
    kid = str(entry.get("kodik_id") or "").strip()
    if not (title or gk or kid):
        return None
    item = dict(entry)
    item["group_key"] = gk or kid or title
    item["kodik_id"] = kid
    item["title"] = title or "Без названия"
    item["shikimori_id"] = str(entry.get("shikimori_id") or "").strip()
    item["kinopoisk_id"] = str(entry.get("kinopoisk_id") or "").strip()
    item["imdb_id"] = str(entry.get("imdb_id") or "").strip()
    item["mdl_id"] = str(entry.get("mdl_id") or "").strip()
    item["saved_at"] = max(0, _safe_int(entry.get("saved_at"), int(time.time()))) or int(time.time())
    if isinstance(item.get("translations"), list):
        item["translations"] = item["translations"][:5]
    item["translations_loaded"] = False
    return item


def _history_progress_rank(entry: dict, other_has_season: bool = False) -> tuple:
    s = max(0, _safe_int(entry.get("season"), 0))
    ep = max(1, _safe_int(entry.get("episode"), 1))
    s_eff = 1 if (s == 0 and (ep > 1 or other_has_season)) else s
    t = max(0, _safe_int(entry.get("time"), 0))
    upd = max(0, _safe_int(entry.get("updated_at"), 0))
    return (s_eff, ep, t, upd)


def _merge_history_pair(existing: dict, incoming: dict, prefer_import: bool = False) -> tuple:
    ex_prog = _normalize_episodes_progress(existing)
    in_prog = _normalize_episodes_progress(incoming)
    merged_prog = dict(ex_prog)
    prog_changed = False
    for ek, rec in in_prog.items():
        prev = merged_prog.get(ek)
        if prev is None:
            merged_prog[ek] = dict(rec)
            prog_changed = True
        else:
            if prefer_import and (rec["time"] > 0 or prev["time"] == 0):
                new_rec = {
                    "time": rec["time"],
                    "duration": max(rec["duration"], prev["duration"]),
                    "updated_at": max(rec["updated_at"], prev["updated_at"]),
                }
            else:
                in_better = (rec["time"], rec["updated_at"]) > (prev["time"], prev["updated_at"])
                if in_better:
                    new_rec = {
                        "time": rec["time"],
                        "duration": max(rec["duration"], prev["duration"]),
                        "updated_at": max(rec["updated_at"], prev["updated_at"]),
                    }
                else:
                    new_rec = {
                        "time": prev["time"],
                        "duration": max(rec["duration"], prev["duration"]),
                        "updated_at": max(rec["updated_at"], prev["updated_at"]),
                    }
            if new_rec != prev:
                merged_prog[ek] = new_rec
                prog_changed = True

    ex_s = max(0, _safe_int(existing.get("season"), 0))
    in_s = max(0, _safe_int(incoming.get("season"), 0))
    other_has_s = (ex_s > 0) or (in_s > 0)
    if prefer_import:
        incoming_wins = True
    else:
        incoming_wins = _history_progress_rank(incoming, other_has_s) > _history_progress_rank(existing, other_has_s)

    winner = dict(incoming if incoming_wins else existing)
    loser = existing if incoming_wins else incoming

    for field in ("group_key", "kodik_id", "title", "poster", "shikimori_id", "kinopoisk_id", "imdb_id", "mdl_id"):
        if not winner.get(field) and loser.get(field):
            winner[field] = loser[field]
    if not _safe_int(winner.get("year"), 0) and _safe_int(loser.get("year"), 0):
        winner["year"] = _safe_int(loser.get("year"), 0)
    winner["updated_at"] = max(_safe_int(existing.get("updated_at"), 0), _safe_int(incoming.get("updated_at"), 0))
    winner["episodes_progress"] = merged_prog

    active_changed = False
    if incoming_wins:
        for f in ("season", "episode", "time", "translation_id", "translation_title", "kodik_id"):
            if winner.get(f) != existing.get(f):
                active_changed = True
                break
    changed = active_changed or prog_changed
    return winner, changed


def parse_transfer_payload(raw) -> dict:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8-sig")
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except Exception:
            raise ValueError("Файл не является корректным JSON")
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError("Неверный формат файла переноса")

    if not isinstance(data, dict):
        raise ValueError("JSON должен содержать объект переноса")
    has_hist = isinstance(data.get("history"), list)
    has_bmk = isinstance(data.get("bookmarks"), list)
    if not (has_hist or has_bmk):
        raise ValueError("В файле отсутствуют данные истории или закладок TitleDownloader")

    history = []
    for x in (data.get("history") if has_hist else []):
        cleaned = _sanitize_history_item(x)
        if cleaned:
            history.append(cleaned)

    bookmarks = []
    for x in (data.get("bookmarks") if has_bmk else []):
        cleaned = _sanitize_bookmark_item(x)
        if cleaned:
            bookmarks.append(cleaned)

    return {
        "app": str(data.get("app") or "TitleDownloader"),
        "version": _safe_int(data.get("version"), 1) or 1,
        "exported_at": max(0, _safe_int(data.get("exported_at"), 0)),
        "history": history,
        "bookmarks": bookmarks,
    }


class TTLCache:
    def __init__(self, max_size: int = 256, ttl_sec: float = 300.0):
        self.max_size = max_size
        self.ttl_sec = ttl_sec
        self._data = OrderedDict()

    def get(self, key):
        entry = self._data.get(key)
        if not entry:
            return None
        ts, val = entry
        if time.monotonic() - ts > self.ttl_sec:
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return val

    def set(self, key, val):
        self._data[key] = (time.monotonic(), val)
        self._data.move_to_end(key)
        while len(self._data) > self.max_size:
            self._data.popitem(last=False)

    def clear(self):
        self._data.clear()


def normalize_url(url: str) -> str:
    if not url:
        return ""
    u = url.strip()
    if u.startswith("//"):
        return "https:" + u
    if not u.startswith(("http://", "https://")):
        return "https://" + u
    return u


def decode_src(encoded: str) -> str:
    if not encoded:
        return ""
    if "manifest.m3u8" in encoded or encoded.startswith(("http://", "https://", "//")):
        return normalize_url(encoded)
    for shift in (18, 13, *range(26)):
        chars = []
        for ch in encoded:
            code = ord(ch)
            if 65 <= code <= 90:
                chars.append(chr(65 + (code - 65 + shift) % 26))
            elif 97 <= code <= 122:
                chars.append(chr(97 + (code - 97 + shift) % 26))
            else:
                chars.append(ch)
        candidate = "".join(chars).replace("-", "+").replace("_", "/")
        pad = (4 - len(candidate) % 4) % 4
        candidate += "=" * pad
        try:
            decoded = base64.b64decode(candidate).decode("utf-8")
            if ("m3u8" in decoded or "mp4" in decoded) and (
                decoded.startswith("//") or decoded.startswith("http")
            ):
                return normalize_url(decoded)
        except Exception:
            continue
    return ""


def parse_search_id(value: str, mode: str) -> str:
    raw = (value or "").strip()
    if mode == "shikimori":
        m = re.search(r"animes/[a-zA-Z]*(\d+)", raw)
        if m:
            return m.group(1)
        m = re.search(r"^[a-zA-Z]?(\d+)$", raw)
        if m:
            return m.group(1)
        m = re.search(r"(\d+)", raw)
        return m.group(1) if m else raw
    if mode == "kinopoisk":
        m = re.search(r"(?:film|series)/(\d+)", raw)
        if m:
            return m.group(1)
        m = re.search(r"(\d+)", raw)
        return m.group(1) if m else raw
    if mode == "imdb":
        m = re.search(r"(tt\d+)", raw, re.IGNORECASE)
        if m:
            return m.group(1).lower()
        return raw
    return raw


def _studio_rank(title: str, tr_type: str) -> tuple:
    low = (title or "").lower()
    is_sub = 1 if tr_type == "subtitles" or "субтитр" in low or "sub" in low else 0
    pref = len(POPULAR_STUDIOS)
    for idx, name in enumerate(POPULAR_STUDIOS):
        if name in low:
            pref = idx
            break
    return (is_sub, pref, low)


def _normalize_seasons(raw_seasons) -> list:
    if not isinstance(raw_seasons, dict):
        return []
    seasons = []
    for s_key, s_val in raw_seasons.items():
        if not isinstance(s_val, dict):
            continue
        try:
            s_num = int(s_key)
        except Exception:
            s_num = 0
        raw_eps = s_val.get("episodes") or {}
        eps = []
        if isinstance(raw_eps, dict):
            for e_key, e_val in raw_eps.items():
                try:
                    e_num = int(e_key)
                except Exception:
                    e_num = 0
                if isinstance(e_val, dict):
                    ep_url = normalize_url(e_val.get("link") or "")
                    ep_title = e_val.get("title") or ""
                else:
                    ep_url = normalize_url(str(e_val or ""))
                    ep_title = ""
                if ep_url:
                    eps.append({"episode": e_num, "url": ep_url, "title": ep_title})
        eps.sort(key=lambda x: x["episode"])
        seasons.append(
            {
                "season": s_num,
                "title": s_val.get("title") or f"Сезон {s_num}",
                "link": normalize_url(s_val.get("link") or ""),
                "episodes": eps,
            }
        )
    seasons.sort(key=lambda x: x["season"])
    return seasons


def _make_translation_obj(item: dict) -> dict:
    tr = item.get("translation") or {}
    seasons = _normalize_seasons(item.get("seasons"))
    total_eps = sum(len(s["episodes"]) for s in seasons)
    episodes_count = item.get("episodes_count") or total_eps
    is_serial = "serial" in (item.get("type") or "") or total_eps > 0
    return {
        "kodik_id": item.get("id") or "",
        "translation_id": tr.get("id") or 0,
        "translation_title": tr.get("title") or "Неизвестная озвучка",
        "translation_type": tr.get("type") or "voice",
        "quality": item.get("quality") or "",
        "episodes_count": episodes_count,
        "last_season": item.get("last_season") or (seasons[-1]["season"] if seasons else 0),
        "last_episode": item.get("last_episode") or episodes_count,
        "link": normalize_url(item.get("link") or ""),
        "is_serial": is_serial,
        "blocked_countries": item.get("blocked_countries") or [],
        "blocked_seasons": item.get("blocked_seasons") or {},
        "updated_at": item.get("updated_at") or "",
        "seasons": seasons,
    }


def _extract_posters(item: dict) -> tuple:
    md = item.get("material_data") or {}
    raw_list = []
    for key in ("poster_url", "drama_poster_url", "anime_poster_url"):
        val = md.get(key)
        if val:
            raw_list.append(normalize_url(val))
    fast_first = []
    shiki_list = []
    kp_id = str(item.get("kinopoisk_id") or "").strip()
    if kp_id.isdigit():
        kp_thumb = f"https://st.kp.yandex.net/images/film_iphone/iphone360_{kp_id}.jpg"
        fast_first.append(kp_thumb)
    for u in raw_list:
        if "shikimori." in u or "shiki.one" in u:
            parsed = urlparse(u)
            p_path = parsed.path or ""
            if p_path:
                photon = f"https://i0.wp.com/shikimori.io{p_path}?w=360&quality=82"
                m_one = f"https://shiki.one{p_path}"
                m_io = f"https://shikimori.io{p_path}"
                m_old = f"https://shikimori.one{p_path}"
                for cand in (photon, m_one, m_io, m_old):
                    if cand not in shiki_list:
                        shiki_list.append(cand)
            elif u not in shiki_list:
                shiki_list.append(u)
        else:
            m_kp = re.search(r"st\.kp\.yandex\.net/images/film_big/(\d+)\.jpg", u)
            if m_kp:
                thumb = f"https://st.kp.yandex.net/images/film_iphone/iphone360_{m_kp.group(1)}.jpg"
                if thumb not in fast_first:
                    fast_first.append(thumb)
            if u not in fast_first:
                fast_first.append(u)
    screenshots = []
    for sc in (item.get("screenshots") or [])[:2]:
        u = normalize_url(sc)
        if u and u not in screenshots:
            screenshots.append(u)
    candidates = []
    for u in (*fast_first, *shiki_list, *screenshots):
        if u and u not in candidates:
            candidates.append(u)
    primary = candidates[0] if candidates else ""
    return primary, candidates


def _group_key_for(item: dict) -> str:
    if item.get("shikimori_id"):
        return f"shiki:{item['shikimori_id']}"
    if item.get("kinopoisk_id"):
        return f"kp:{item['kinopoisk_id']}"
    if item.get("imdb_id"):
        return f"imdb:{item['imdb_id']}"
    if item.get("mdl_id"):
        return f"mdl:{item['mdl_id']}"
    title = re.sub(r"\s+", " ", (item.get("title") or "").strip().lower())
    year = item.get("year") or 0
    return f"title:{title}:{year}"


def _build_card_base(item: dict, group_key: str) -> dict:
    md = item.get("material_data") or {}
    poster, posters = _extract_posters(item)
    genres = md.get("anime_genres") or md.get("genres") or md.get("all_genres") or []
    studios = md.get("anime_studios") or []
    description = md.get("anime_description") or md.get("description") or ""
    tr_obj = _make_translation_obj(item)
    return {
        "group_key": group_key,
        "kodik_id": item.get("id") or "",
        "title": item.get("title") or md.get("title") or "Без названия",
        "title_orig": item.get("title_orig") or md.get("title_en") or "",
        "other_title": item.get("other_title") or "",
        "year": item.get("year") or md.get("year") or 0,
        "type": item.get("type") or "",
        "anime_kind": md.get("anime_kind") or "",
        "status": md.get("anime_status") or md.get("all_status") or "",
        "poster": poster,
        "posters": posters,
        "description": description,
        "genres": genres[:8],
        "studios": studios[:4],
        "countries": (md.get("countries") or [])[:4],
        "duration": md.get("duration") or 0,
        "rating_shiki": md.get("shikimori_rating") or 0,
        "rating_kp": md.get("kinopoisk_rating") or 0,
        "rating_imdb": md.get("imdb_rating") or 0,
        "shikimori_id": str(item.get("shikimori_id") or ""),
        "kinopoisk_id": str(item.get("kinopoisk_id") or ""),
        "imdb_id": str(item.get("imdb_id") or ""),
        "mdl_id": str(item.get("mdl_id") or ""),
        "episodes_total": md.get("episodes_total") or 0,
        "episodes_aired": md.get("episodes_aired") or 0,
        "max_episodes": tr_obj["episodes_count"],
        "quality": tr_obj["quality"],
        "is_serial": tr_obj["is_serial"],
        "updated_at": item.get("updated_at") or "",
        "translations": [tr_obj],
        "translations_count": 1,
        "translations_loaded": False,
    }


def sort_translations(translations: list) -> list:
    return sorted(
        translations,
        key=lambda t: (
            _studio_rank(t["translation_title"], t["translation_type"])[0],
            -int(t.get("episodes_count") or 0),
            _studio_rank(t["translation_title"], t["translation_type"])[1],
            t["translation_title"].lower(),
        ),
    )


def group_results(raw_results: list, group: bool = True) -> list:
    if not group:
        cards = []
        for item in raw_results:
            gk = _group_key_for(item)
            card = _build_card_base(item, gk)
            card["flat_key"] = item.get("id") or gk
            cards.append(card)
        return cards

    groups = {}
    order = []
    for item in raw_results:
        gk = _group_key_for(item)
        if gk not in groups:
            groups[gk] = _build_card_base(item, gk)
            order.append(gk)
        else:
            card = groups[gk]
            tr_obj = _make_translation_obj(item)
            existing_ids = {(t["translation_id"], t["kodik_id"]) for t in card["translations"]}
            if (tr_obj["translation_id"], tr_obj["kodik_id"]) not in existing_ids:
                card["translations"].append(tr_obj)
            if tr_obj["episodes_count"] > card["max_episodes"]:
                card["max_episodes"] = tr_obj["episodes_count"]
            if tr_obj["is_serial"]:
                card["is_serial"] = True
            p, ps = _extract_posters(item)
            for cand in ps:
                if cand not in card["posters"]:
                    card["posters"].append(cand)
            if not card["poster"] and p:
                card["poster"] = p
            elif p and "st.kp.yandex.net" in p and "st.kp.yandex.net" not in card["poster"]:
                card["poster"] = p
                card["posters"] = [p] + [x for x in card["posters"] if x != p]
            if not card["description"]:
                md = item.get("material_data") or {}
                card["description"] = md.get("anime_description") or md.get("description") or ""
            if (item.get("updated_at") or "") > card["updated_at"]:
                card["updated_at"] = item.get("updated_at") or ""

    result = []
    for gk in order:
        card = groups[gk]
        card["translations"] = sort_translations(card["translations"])
        card["translations_count"] = len(card["translations"])
        result.append(card)
    return result


class ApiError(Exception):
    pass


class TitleClient:
    def __init__(self, storage: Storage):
        self.storage = storage
        self._js_endpoint_cache = {}
        self._known_endpoint = "/ftor"
        self._working_api_host = API_HOSTS[0]
        self._fallback_token = ""
        self._client = None
        self._client_key = None
        self._search_cache = TTLCache(max_size=128, ttl_sec=180.0)
        self._translations_cache = TTLCache(max_size=128, ttl_sec=300.0)
        self._resolve_cache = TTLCache(max_size=256, ttl_sec=900.0)
        self._page_cursors = TTLCache(max_size=256, ttl_sec=1800.0)
        self._cursor_seq = 0
        self._inflight_resolves = {}

    def clear_caches(self):
        self._search_cache.clear()
        self._translations_cache.clear()
        self._resolve_cache.clear()
        self._page_cursors.clear()

    def _store_next_page(self, raw_url: str) -> str:
        if not raw_url:
            return ""
        self._cursor_seq += 1
        cid = f"p{self._cursor_seq}"
        self._page_cursors.set(cid, raw_url)
        return cid

    def _resolve_next_page(self, cursor: str) -> str:
        if not cursor:
            return ""
        return self._page_cursors.get(cursor) or ""

    @staticmethod
    def _scrub_secret(msg: str, token: str) -> str:
        text = str(msg or "")
        if token:
            text = text.replace(token, "***")
        return re.sub(r"token=[0-9a-fA-F]+", "token=***", text)

    def create_http_client(self, timeout_sec: float = 14.0) -> httpx.AsyncClient:
        settings = self.storage.get_settings()
        mode = settings.get("network_mode", "direct")
        proxy_url = (settings.get("proxy_url") or "").strip()
        headers = {
            "User-Agent": USER_AGENT,
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        limits = httpx.Limits(max_connections=48, max_keepalive_connections=20, keepalive_expiry=90.0)
        timeout = httpx.Timeout(timeout_sec, connect=5.0)
        kwargs = {
            "verify": False,
            "headers": headers,
            "limits": limits,
            "timeout": timeout,
            "follow_redirects": True,
            "trust_env": mode == "system",
        }
        if mode == "proxy" and proxy_url:
            kwargs["proxy"] = proxy_url
            kwargs["trust_env"] = False
        return httpx.AsyncClient(**kwargs)

    def get_shared_client(self) -> httpx.AsyncClient:
        settings = self.storage.get_settings()
        key = (settings.get("network_mode"), settings.get("proxy_url"))
        if self._client is None or self._client.is_closed or self._client_key != key:
            old = self._client
            if old and not old.is_closed:
                try:
                    asyncio.create_task(old.aclose())
                except RuntimeError:
                    pass
            self._client = self.create_http_client(timeout_sec=20.0)
            self._client_key = key
        return self._client

    async def reset_client(self):
        with _DNS_LOCK:
            _DNS_CACHE.clear()
        old = self._client
        self._client = None
        self._client_key = None
        if old and not old.is_closed:
            try:
                await old.aclose()
            except Exception:
                pass

    async def close(self):
        if self._client and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def warmup(self):
        client = self.get_shared_client()
        async def ping(url):
            try:
                await client.head(url, timeout=4.0)
            except Exception:
                pass
        await asyncio.gather(
            ping("https://kodik-api.com"),
            ping("https://kodikplayer.com"),
            return_exceptions=True,
        )

    def _get_token(self) -> str:
        return self._fallback_token or self.storage.get_effective_token()

    async def _refresh_public_token(self, client: httpx.AsyncClient) -> str:
        try:
            resp = await client.get("https://kodik-add.com/add-players.min.js?v=2", timeout=6.0)
            if resp.status_code == 200:
                m = re.search(r'token\s*=\s*["\']([0-9a-fA-F]{32})["\']', resp.text)
                if m:
                    self._fallback_token = m.group(1)
                    return self._fallback_token
        except Exception:
            pass
        return DEFAULT_TOKEN

    async def _api_request(self, path: str, params: dict = None, full_url: str = "") -> dict:
        token = self._get_token()
        hosts = [self._working_api_host] + [h for h in API_HOSTS if h != self._working_api_host]
        last_err = None
        client = self.get_shared_client()

        if full_url:
            try:
                resp = await client.post(full_url, timeout=10.0)
                if resp.status_code == 200:
                    return resp.json()
                last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            except Exception as e:
                _evict_dns_host(urlparse(full_url).netloc)
                last_err = str(e)
            raise ApiError(f"Ошибка загрузки следующей страницы: {self._scrub_secret(last_err, token)}")

        for attempt in range(2):
            for host in hosts:
                q = dict(params or {})
                q["token"] = token
                url = f"{host}{path}?{urlencode(q)}"
                try:
                    resp = await client.post(url, timeout=8.5)
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, dict) and data.get("error"):
                            err_msg = str(data.get("error"))
                            if "token" in err_msg.lower() and attempt == 0:
                                token = await self._refresh_public_token(client)
                                break
                            last_err = err_msg
                            continue
                        self._working_api_host = host
                        return data
                    if resp.status_code in (401, 403) and attempt == 0:
                        token = await self._refresh_public_token(client)
                        break
                    last_err = f"HTTP {resp.status_code}"
                except Exception as e:
                    _evict_dns_host(urlparse(host).netloc)
                    last_err = str(e)
            if attempt == 0:
                await asyncio.sleep(0.35)
        raise ApiError(f"Не удалось связаться с сервером каталога ({self._scrub_secret(last_err, token)})")

    async def search(
        self,
        query: str,
        mode: str = "title",
        types: str = "",
        translation_type: str = "",
        sort: str = "imdb_rating",
        limit: int = 50,
        next_page: str = "",
        group: bool = True,
    ) -> dict:
        if mode == "url" and not next_page:
            embed = normalize_url(query)
            item = {
                "group_key": f"direct:{embed}",
                "kodik_id": f"direct:{embed}",
                "title": "Прямая ссылка",
                "title_orig": embed,
                "other_title": "",
                "year": 0,
                "type": "direct",
                "anime_kind": "",
                "status": "",
                "poster": "",
                "posters": [],
                "description": embed,
                "genres": [],
                "studios": [],
                "countries": [],
                "duration": 0,
                "rating_shiki": 0,
                "rating_kp": 0,
                "rating_imdb": 0,
                "shikimori_id": "",
                "kinopoisk_id": "",
                "imdb_id": "",
                "mdl_id": "",
                "episodes_total": 1,
                "episodes_aired": 1,
                "max_episodes": 1,
                "quality": "",
                "is_serial": False,
                "updated_at": "",
                "translations": [
                    {
                        "kodik_id": embed,
                        "translation_id": 0,
                        "translation_title": "По ссылке",
                        "translation_type": "voice",
                        "quality": "",
                        "episodes_count": 1,
                        "last_season": 0,
                        "last_episode": 1,
                        "link": embed,
                        "is_serial": False,
                        "blocked_countries": [],
                        "blocked_seasons": {},
                        "updated_at": "",
                        "seasons": [],
                    }
                ],
                "translations_count": 1,
                "translations_loaded": True,
            }
            return {"total": 1, "next_page": "", "items": [item]}

        cache_key = ("search", query.strip().lower(), mode, types, translation_type, sort, limit, next_page, group)
        cached = self._search_cache.get(cache_key)
        if cached is not None:
            return cached

        if next_page:
            target_url = self._resolve_next_page(next_page)
            if not target_url:
                raise ApiError("Сессия пагинации истекла, повторите поиск")
            data = await self._api_request("/search", full_url=target_url)
        else:
            params = {
                "with_material_data": "true",
                "limit": str(min(max(int(limit), 1), 100)),
            }
            if sort:
                params["sort"] = sort
            if types:
                params["types"] = types
            if translation_type:
                params["translation_type"] = translation_type

            clean_q = parse_search_id(query, mode)
            if mode == "shikimori":
                params["shikimori_id"] = clean_q
            elif mode == "kinopoisk":
                params["kinopoisk_id"] = clean_q
            elif mode == "imdb":
                params["imdb_id"] = clean_q
            else:
                params["title"] = query.strip()
            data = await self._api_request("/search", params=params)

        raw = data.get("results") or []
        items = group_results(raw, group=group)
        result = {
            "total": data.get("total", len(raw)),
            "raw_count": len(raw),
            "next_page": self._store_next_page(data.get("next_page") or ""),
            "items": items,
        }
        self._search_cache.set(cache_key, result)
        return result

    async def catalog(
        self,
        types: str = "anime-serial,anime",
        sort: str = "updated_at",
        translation_type: str = "",
        limit: int = 36,
        next_page: str = "",
        group: bool = True,
    ) -> dict:
        cache_key = ("catalog", types, sort, translation_type, limit, next_page, group)
        cached = self._search_cache.get(cache_key)
        if cached is not None:
            return cached

        if next_page:
            target_url = self._resolve_next_page(next_page)
            if not target_url:
                raise ApiError("Сессия пагинации истекла, обновите каталог")
            data = await self._api_request("/list", full_url=target_url)
        else:
            params = {
                "with_material_data": "true",
                "limit": str(min(max(int(limit), 1), 100)),
                "sort": sort or "updated_at",
            }
            if types:
                params["types"] = types
            if translation_type:
                params["translation_type"] = translation_type
            data = await self._api_request("/list", params=params)

        raw = data.get("results") or []
        items = group_results(raw, group=group)
        result = {
            "total": data.get("total", len(raw)),
            "raw_count": len(raw),
            "next_page": self._store_next_page(data.get("next_page") or ""),
            "items": items,
        }
        self._search_cache.set(cache_key, result)
        return result

    async def get_all_translations(
        self,
        shikimori_id: str = "",
        kinopoisk_id: str = "",
        imdb_id: str = "",
        mdl_id: str = "",
        title: str = "",
        year: int = 0,
    ) -> dict:
        cache_key = ("tr", shikimori_id, kinopoisk_id, imdb_id, mdl_id, title.strip().lower(), year)
        cached = self._translations_cache.get(cache_key)
        if cached is not None:
            return cached

        params = {
            "with_seasons": "true",
            "with_episodes": "true",
            "with_material_data": "true",
            "limit": "100",
        }
        use_id = True
        if shikimori_id:
            params["shikimori_id"] = shikimori_id
        elif kinopoisk_id:
            params["kinopoisk_id"] = kinopoisk_id
        elif imdb_id:
            params["imdb_id"] = imdb_id
        elif mdl_id:
            params["mdl_id"] = mdl_id
        elif title:
            params["title"] = title
            if year:
                params["year"] = str(year)
            use_id = False
        else:
            return {"card": None, "translations": []}

        all_raw = []
        data = await self._api_request("/search", params=params)
        all_raw.extend(data.get("results") or [])
        next_page = data.get("next_page") or ""
        if next_page and use_id and len(all_raw) >= 100:
            more = await self._api_request("/search", full_url=next_page)
            all_raw.extend(more.get("results") or [])

        if not use_id and title:
            norm_t = re.sub(r"\s+", " ", title.strip().lower())
            exact = [r for r in all_raw if re.sub(r"\s+", " ", (r.get("title") or "").strip().lower()) == norm_t]
            if exact:
                all_raw = exact

        if not all_raw:
            return {"card": None, "translations": []}

        grouped = group_results(all_raw, group=True)
        card = grouped[0]
        if len(grouped) > 1 and use_id:
            seen = {(t["translation_id"], t["kodik_id"]) for t in card["translations"]}
            for extra in grouped[1:]:
                for tr in extra["translations"]:
                    if (tr["translation_id"], tr["kodik_id"]) not in seen:
                        card["translations"].append(tr)
                        seen.add((tr["translation_id"], tr["kodik_id"]))
            card["translations"] = sort_translations(card["translations"])
            card["translations_count"] = len(card["translations"])
        card["translations_loaded"] = True
        result = {"card": card, "translations": card["translations"]}
        self._translations_cache.set(cache_key, result)
        return result

    def _candidate_embed_urls(self, embed_url: str) -> list:
        norm = normalize_url(embed_url)
        parsed = urlparse(norm)
        orig_host = parsed.netloc
        settings = self.storage.get_settings()
        pref = settings.get("preferred_mirror", "auto")

        domains = []
        if pref and pref != "auto":
            domains.append(pref)
        if orig_host and orig_host not in domains:
            domains.append(orig_host)
        for d in MIRROR_DOMAINS:
            if d not in domains:
                domains.append(d)

        urls = []
        for d in domains:
            urls.append(urlunparse((parsed.scheme or "https", d, parsed.path, parsed.params, parsed.query, "")))
        return urls

    async def _resolve_js_endpoint(self, client: httpx.AsyncClient, domain: str, js_path: str) -> str:
        if js_path in self._js_endpoint_cache:
            return self._js_endpoint_cache[js_path]
        js_url = f"https://{domain}/{js_path.lstrip('/')}"
        try:
            resp = await client.get(js_url, timeout=8.0)
            if resp.status_code == 200:
                js_text = resp.text
                m = re.search(r'type\s*:\s*["\']POST["\']\s*,\s*url\s*:\s*atob\(\s*["\']([^"\']+)["\']\s*\)', js_text)
                if not m:
                    m = re.search(r'url\s*:\s*atob\(\s*["\']([^"\']+)["\']\s*\)', js_text)
                if m:
                    endpoint = base64.b64decode(m.group(1)).decode("utf-8")
                    if endpoint.startswith("/"):
                        self._js_endpoint_cache[js_path] = endpoint
                        self._known_endpoint = endpoint
                        return endpoint
        except Exception:
            pass
        return "/ftor"

    async def _post_ftor(self, client: httpx.AsyncClient, domain: str, endpoint: str, form: dict, referer: str):
        post_url = f"https://{domain}{endpoint}"
        post_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": referer,
        }
        resp = await client.post(post_url, data=form, headers=post_headers, timeout=10.0)
        return resp.status_code, resp.text

    async def _extract_from_single_url(self, client: httpx.AsyncClient, url: str) -> dict:
        resp = await client.get(url, timeout=8.0)
        html = resp.text
        if resp.status_code != 200:
            raise ApiError(f"HTTP {resp.status_code}")

        m_params = re.search(r"var\s+urlParams\s*=\s*'([^']*)'", html)
        if not m_params:
            m_params = re.search(r'var\s+urlParams\s*=\s*"([^"]*)"', html)
        if not m_params:
            low = html.lower()
            if "недоступно в вашей стране" in low or "geo" in low or "blocked" in low or "заблокировано" in low:
                raise ApiError("GEO_BLOCKED: Видео ограничено по региону для текущего IP")
            if "удалено" in low or "not found" in low or "404" in low:
                raise ApiError("NOT_FOUND: Видео не найдено или удалено")
            raise ApiError("Не удалось найти параметры видеоплеера на странице")

        url_params = json.loads(m_params.group(1))
        m_type = re.search(r"vInfo\.type\s*=\s*['\"]([^'\"]+)['\"]", html) or re.search(r"videoInfo\.type\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_hash = re.search(r"vInfo\.hash\s*=\s*['\"]([^'\"]+)['\"]", html) or re.search(r"videoInfo\.hash\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_id = re.search(r"vInfo\.id\s*=\s*['\"]([^'\"]+)['\"]", html) or re.search(r"videoInfo\.id\s*=\s*['\"]([^'\"]+)['\"]", html)

        if not (m_type and m_hash and m_id):
            raise ApiError("Не найдены параметры vInfo (type/hash/id)")

        parsed = urlparse(url)
        domain = parsed.netloc
        form = {
            "d": url_params.get("d", ""),
            "d_sign": url_params.get("d_sign", ""),
            "pd": url_params.get("pd", ""),
            "pd_sign": url_params.get("pd_sign", ""),
            "ref": url_params.get("ref", ""),
            "ref_sign": url_params.get("ref_sign", ""),
            "bad_user": "false",
            "cdn_is_working": "true",
            "type": m_type.group(1),
            "hash": m_hash.group(1),
            "id": m_id.group(1),
            "info": "{}",
        }

        endpoint = self._known_endpoint or "/ftor"
        status, text = await self._post_ftor(client, domain, endpoint, form, url)
        if status in (404, 405):
            m_js = re.search(r'src="/(assets/js/app\.player_[^"]+\.js)"', html)
            if m_js:
                new_ep = await self._resolve_js_endpoint(client, domain, m_js.group(1))
                if new_ep != endpoint:
                    endpoint = new_ep
                    status, text = await self._post_ftor(client, domain, endpoint, form, url)

        if status != 200:
            m_msg = re.search(r'class="message[^"]*"[^>]*>(.*?)</div>', text, re.S)
            if m_msg:
                clean_msg = re.sub(r"<[^>]+>", " ", m_msg.group(1)).strip()
                raise ApiError(f"Плеер: {clean_msg} (HTTP {status})")
            raise ApiError(f"Ошибка {endpoint}: HTTP {status}")

        vdata = json.loads(text)
        links_raw = vdata.get("links") or {}
        qualities = []
        for q_key, entries in links_raw.items():
            if not entries:
                continue
            src = entries[0].get("src") if isinstance(entries[0], dict) else str(entries[0])
            decoded = decode_src(src)
            if decoded:
                q_num = int(re.sub(r"\D", "", str(q_key)) or 0)
                qualities.append(
                    {
                        "quality": str(q_num or q_key),
                        "label": f"{q_num}p" if q_num else str(q_key),
                        "height": q_num,
                        "url": decoded,
                    }
                )
        qualities.sort(key=lambda x: x["height"], reverse=True)
        if not qualities:
            raise ApiError("Не найдено доступных видеопотоков")

        skip_button = None
        m_skip = re.search(r"skipButton\s*=\s*parseSkipButton\(['\"]([^'\"]+)['\"]\)", html)
        if m_skip:
            skip_button = m_skip.group(1)

        return {
            "qualities": qualities,
            "default_quality": str(vdata.get("default") or qualities[0]["quality"]),
            "mirror_used": domain,
            "ip": vdata.get("ip") or "",
            "embed_url": url,
            "skip_button": skip_button,
        }

    async def extract_video_links(self, embed_url: str, force_refresh: bool = False) -> dict:
        norm = normalize_url(embed_url)
        if not force_refresh:
            cached = self._resolve_cache.get(norm)
            if cached is not None:
                return cached
            inflight = self._inflight_resolves.get(norm)
            if inflight is not None:
                return await asyncio.shield(inflight)

        async def _do_extract():
            candidates = self._candidate_embed_urls(norm)
            errors = []
            client = self.get_shared_client()
            for cand in candidates:
                try:
                    res = await self._extract_from_single_url(client, cand)
                    self._resolve_cache.set(norm, res)
                    return res
                except Exception as e:
                    msg = str(e)
                    errors.append(f"{urlparse(cand).netloc}: {msg}")
                    if "Плеер:" in msg or "NOT_FOUND" in msg:
                        break
            joined = "; ".join(errors[:3])
            if any("GEO_BLOCKED" in e for e in errors):
                raise ApiError(
                    "Видео ограничено по региону для текущего IP. "
                    "Попробуйте переключить режим сети/прокси в Настройках или выберите другую озвучку. "
                    f"({joined})"
                )
            raise ApiError(f"Не удалось извлечь видеопоток: {joined}")

        task = asyncio.create_task(_do_extract())
        self._inflight_resolves[norm] = task
        try:
            return await asyncio.shield(task)
        finally:
            if self._inflight_resolves.get(norm) is task:
                self._inflight_resolves.pop(norm, None)

    def prefetch_video(self, embed_url: str):
        norm = normalize_url(embed_url)
        if not norm or self._resolve_cache.get(norm) is not None or norm in self._inflight_resolves:
            return
        async def _bg():
            try:
                await self.extract_video_links(norm)
            except Exception:
                pass
        try:
            asyncio.create_task(_bg())
        except RuntimeError:
            pass

    async def test_connection(self) -> dict:
        t0 = time.monotonic()
        report = {
            "api_ok": False,
            "api_host": "",
            "api_error": "",
            "stream_ok": False,
            "mirror_used": "",
            "detected_ip": "",
            "stream_error": "",
            "qualities_found": [],
            "latency_ms": 0,
            "network_mode": self.storage.get_settings().get("network_mode", "direct"),
        }
        try:
            data = await self._api_request(
                "/list",
                params={"limit": "5", "types": "anime-serial,anime", "with_seasons": "true", "with_episodes": "true"},
            )
            report["api_ok"] = True
            report["api_host"] = self._working_api_host
            results = data.get("results") or []
            last_stream_err = ""
            for item in results[:3]:
                ep_link = item.get("link") or ""
                if not ep_link:
                    seasons = item.get("seasons") or {}
                    if seasons:
                        s0 = next(iter(seasons.values()))
                        eps = s0.get("episodes") or {}
                        if eps:
                            ep_link = next(iter(eps.values()))
                if ep_link:
                    try:
                        info = await self.extract_video_links(ep_link, force_refresh=True)
                        report["stream_ok"] = True
                        report["mirror_used"] = info["mirror_used"]
                        report["detected_ip"] = info["ip"]
                        report["qualities_found"] = [q["label"] for q in info["qualities"]]
                        last_stream_err = ""
                        break
                    except Exception as e:
                        last_stream_err = str(e)
            if last_stream_err:
                report["stream_error"] = last_stream_err
        except Exception as e:
            report["api_error"] = str(e)
        report["latency_ms"] = int((time.monotonic() - t0) * 1000)
        return report


def sanitize_filename(name: str, max_len: int = 120) -> str:
    cleaned = INVALID_FILENAME_RE.sub(" ", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "video"
    return cleaned[:max_len].rstrip(" .")


def choose_quality(qualities: list, requested: str) -> dict:
    if not qualities:
        return {}
    if not requested or requested == "max":
        return qualities[0]
    req_num = int(re.sub(r"\D", "", str(requested)) or 0)
    for q in qualities:
        if q.get("quality") == str(req_num) or q.get("height") == req_num:
            return q
    lower = [q for q in qualities if (q.get("height") or 0) <= req_num]
    if lower:
        return lower[0]
    return qualities[-1]


def parse_m3u8(text: str, base_url: str) -> tuple:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    variants = []
    segments = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-STREAM-INF"):
            bw = 0
            m = re.search(r"BANDWIDTH=(\d+)", line)
            if m:
                bw = int(m.group(1))
            if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                variants.append((bw, urljoin(base_url, lines[i + 1])))
                i += 2
                continue
        elif not line.startswith("#"):
            segments.append(urljoin(base_url, line))
        i += 1
    variants.sort(key=lambda x: x[0], reverse=True)
    return variants, segments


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


def format_time(sec: int) -> str:
    s = max(0, int(sec or 0))
    h = s // 3600
    m = (s % 3600) // 60
    r = s % 60
    if h > 0:
        return f"{h}:{m:02d}:{r:02d}"
    return f"{m}:{r:02d}"


def _read_ts_pts(buf: bytes, off: int) -> int:
    b0, b1, b2, b3, b4 = buf[off : off + 5]
    return (
        ((b0 >> 1) & 0x07) << 30
        | (b1 << 22)
        | ((b2 >> 1) << 15)
        | (b3 << 7)
        | (b4 >> 1)
    )


def _split_annexb_nals(data: bytes) -> list:
    nals = []
    n = len(data)
    i = 0
    while i < n:
        pos3 = data.find(b"\x00\x00\x01", i)
        if pos3 == -1:
            break
        start = pos3 + 3
        nxt = data.find(b"\x00\x00\x01", start)
        if nxt == -1:
            end = n
        else:
            end = nxt - 1 if nxt > start and data[nxt - 1] == 0 else nxt
        if end > start:
            nals.append(data[start:end])
        i = nxt if nxt != -1 else n
    return nals


class _BitReader:
    def __init__(self, data: bytes):
        self.data = data
        self.bit_pos = 0
        self.total_bits = len(data) * 8

    def read_bits(self, count: int) -> int:
        val = 0
        for _ in range(count):
            if self.bit_pos >= self.total_bits:
                return val
            byte_i = self.bit_pos >> 3
            bit_i = 7 - (self.bit_pos & 7)
            val = (val << 1) | ((self.data[byte_i] >> bit_i) & 1)
            self.bit_pos += 1
        return val

    def read_ue(self) -> int:
        zeros = 0
        while self.bit_pos < self.total_bits and self.read_bits(1) == 0:
            zeros += 1
            if zeros > 31:
                return 0
        if zeros == 0:
            return 0
        return (1 << zeros) - 1 + self.read_bits(zeros)

    def read_se(self) -> int:
        v = self.read_ue()
        return (v + 1) >> 1 if (v & 1) else -(v >> 1)


def _strip_emulation_prevention(nal: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(nal)
    while i < n:
        if i + 2 < n and nal[i] == 0 and nal[i + 1] == 0 and nal[i + 2] == 3:
            out.append(0)
            out.append(0)
            i += 3
        else:
            out.append(nal[i])
            i += 1
    return bytes(out)


def _parse_sps_dimensions(sps: bytes) -> tuple:
    try:
        rbsp = _strip_emulation_prevention(sps[1:])
        br = _BitReader(rbsp)
        profile_idc = br.read_bits(8)
        br.read_bits(8)
        br.read_bits(8)
        br.read_ue()
        chroma_format_idc = 1
        if profile_idc in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134):
            chroma_format_idc = br.read_ue()
            if chroma_format_idc == 3:
                br.read_bits(1)
            br.read_ue()
            br.read_ue()
            br.read_bits(1)
            if br.read_bits(1):
                cnt = 8 if chroma_format_idc != 3 else 12
                for idx in range(cnt):
                    if br.read_bits(1):
                        size = 16 if idx < 6 else 64
                        last_scale = 8
                        next_scale = 8
                        for _ in range(size):
                            if next_scale != 0:
                                delta = br.read_se()
                                next_scale = (last_scale + delta + 256) % 256
                            last_scale = last_scale if next_scale == 0 else next_scale
        br.read_ue()
        poc_type = br.read_ue()
        if poc_type == 0:
            br.read_ue()
        elif poc_type == 1:
            br.read_bits(1)
            br.read_se()
            br.read_se()
            for _ in range(br.read_ue()):
                br.read_se()
        br.read_ue()
        br.read_bits(1)
        pic_w_mbs = br.read_ue() + 1
        pic_h_map = br.read_ue() + 1
        frame_mbs_only = br.read_bits(1)
        if not frame_mbs_only:
            br.read_bits(1)
        br.read_bits(1)
        crop_l = crop_r = crop_t = crop_b = 0
        if br.read_bits(1):
            crop_l = br.read_ue()
            crop_r = br.read_ue()
            crop_t = br.read_ue()
            crop_b = br.read_ue()
        sub_w = 2 if chroma_format_idc in (1, 2) else 1
        sub_h = 2 if chroma_format_idc == 1 else 1
        w = pic_w_mbs * 16 - (crop_l + crop_r) * sub_w
        h = (2 - frame_mbs_only) * pic_h_map * 16 - (crop_t + crop_b) * (2 - frame_mbs_only) * sub_h
        if 64 <= w <= 7680 and 64 <= h <= 4320:
            return int(w), int(h)
    except Exception:
        pass
    return 1280, 720


def _mp4_box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload) + 8) + box_type + payload


def _mp4_full_box(box_type: bytes, version: int, flags: int, payload: bytes) -> bytes:
    hdr = struct.pack(">I", (version << 24) | (flags & 0xFFFFFF))
    return _mp4_box(box_type, hdr + payload)


def _encode_rle_stts(deltas: list) -> bytes:
    entries = []
    if deltas:
        cur = deltas[0]
        cnt = 1
        for d in deltas[1:]:
            if d == cur:
                cnt += 1
            else:
                entries.append((cnt, cur))
                cur = d
                cnt = 1
        entries.append((cnt, cur))
    buf = bytearray(struct.pack(">I", len(entries)))
    for cnt, d in entries:
        buf.extend(struct.pack(">II", cnt, max(1, int(d))))
    return _mp4_full_box(b"stts", 0, 0, bytes(buf))


def _encode_rle_ctts(offsets: list) -> bytes:
    if not offsets or all(o == 0 for o in offsets):
        return b""
    entries = []
    cur = offsets[0]
    cnt = 1
    for o in offsets[1:]:
        if o == cur:
            cnt += 1
        else:
            entries.append((cnt, cur))
            cur = o
            cnt = 1
    entries.append((cnt, cur))
    buf = bytearray(struct.pack(">I", len(entries)))
    for cnt, o in entries:
        buf.extend(struct.pack(">Ii", cnt, int(o)))
    return _mp4_full_box(b"ctts", 1, 0, bytes(buf))


def _build_stsz(sizes: list) -> bytes:
    buf = bytearray(struct.pack(">II", 0, len(sizes)))
    for s in sizes:
        buf.extend(struct.pack(">I", s))
    return _mp4_full_box(b"stsz", 0, 0, bytes(buf))


def _build_stsc_single_per_chunk() -> bytes:
    return _mp4_full_box(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, 1, 1))


def _build_stco_or_co64(offsets: list, use_co64: bool) -> bytes:
    buf = bytearray(struct.pack(">I", len(offsets)))
    if use_co64:
        for o in offsets:
            buf.extend(struct.pack(">Q", o))
        return _mp4_full_box(b"co64", 0, 0, bytes(buf))
    for o in offsets:
        buf.extend(struct.pack(">I", o))
    return _mp4_full_box(b"stco", 0, 0, bytes(buf))


def _build_stss(keyframes: list) -> bytes:
    if not keyframes:
        return b""
    buf = bytearray(struct.pack(">I", len(keyframes)))
    for k in keyframes:
        buf.extend(struct.pack(">I", k))
    return _mp4_full_box(b"stss", 0, 0, bytes(buf))


def _build_esds(asc: bytes) -> bytes:
    dec_spec = bytes([0x05, len(asc)]) + asc
    dec_cfg = bytes([0x04, 13 + len(dec_spec), 0x40, 0x15, 0, 0, 0, 0, 1, 0xF4, 0, 0, 1, 0xF4, 0]) + dec_spec
    sl_cfg = bytes([0x06, 0x01, 0x02])
    es_body = struct.pack(">HB", 2, 0) + dec_cfg + sl_cfg
    es_desc = bytes([0x03, len(es_body)]) + es_body
    return _mp4_full_box(b"esds", 0, 0, es_desc)


def _build_video_trak(
    track_id: int,
    timescale: int,
    duration_tk: int,
    duration_mv: int,
    width: int,
    height: int,
    sps: bytes,
    pps: bytes,
    deltas: list,
    ctts_offsets: list,
    sizes: list,
    offsets: list,
    keyframes: list,
    use_co64: bool,
) -> bytes:
    identity = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    tkhd_payload = (
        struct.pack(">IIIIII", 0, 0, track_id, 0, duration_mv, 0)
        + struct.pack(">IHH", 0, 0, 0)
        + struct.pack(">HH", 0, 0)
        + identity
        + struct.pack(">II", width << 16, height << 16)
    )
    tkhd = _mp4_full_box(b"tkhd", 0, 3, tkhd_payload)
    mdhd = _mp4_full_box(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, timescale, duration_tk, 0x55C4, 0))
    hdlr = _mp4_full_box(b"hdlr", 0, 0, struct.pack(">I4sIII", 0, b"vide", 0, 0, 0) + b"VideoHandler\x00")
    vmhd = _mp4_full_box(b"vmhd", 0, 1, struct.pack(">HHHH", 0, 0, 0, 0))
    dref = _mp4_full_box(b"dref", 0, 0, struct.pack(">I", 1) + _mp4_full_box(b"url ", 0, 1, b""))
    dinf = _mp4_box(b"dinf", dref)

    avcc_payload = (
        bytes([1, sps[1], sps[2], sps[3], 0xFF, 0xE1])
        + struct.pack(">H", len(sps))
        + sps
        + bytes([1])
        + struct.pack(">H", len(pps))
        + pps
    )
    avcc = _mp4_box(b"avcC", avcc_payload)
    avc1_payload = (
        b"\x00" * 6
        + struct.pack(">H", 1)
        + b"\x00" * 16
        + struct.pack(">HHII", width, height, 0x00480000, 0x00480000)
        + struct.pack(">IH", 0, 1)
        + b"\x00" * 32
        + struct.pack(">Hh", 24, -1)
        + avcc
    )
    avc1 = _mp4_box(b"avc1", avc1_payload)
    stsd = _mp4_full_box(b"stsd", 0, 0, struct.pack(">I", 1) + avc1)
    stbl = _mp4_box(
        b"stbl",
        stsd
        + _encode_rle_stts(deltas)
        + _build_stss(keyframes)
        + _encode_rle_ctts(ctts_offsets)
        + _build_stsc_single_per_chunk()
        + _build_stsz(sizes)
        + _build_stco_or_co64(offsets, use_co64),
    )
    minf = _mp4_box(b"minf", vmhd + dinf + stbl)
    mdia = _mp4_box(b"mdia", mdhd + hdlr + minf)
    return _mp4_box(b"trak", tkhd + mdia)


def _build_audio_trak(
    track_id: int,
    sample_rate: int,
    channels: int,
    duration_tk: int,
    duration_mv: int,
    asc: bytes,
    deltas: list,
    sizes: list,
    offsets: list,
    use_co64: bool,
) -> bytes:
    identity = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    tkhd_payload = (
        struct.pack(">IIIIII", 0, 0, track_id, 0, duration_mv, 0)
        + struct.pack(">IHH", 0, 0, 0)
        + struct.pack(">HH", 0x0100, 0)
        + identity
        + struct.pack(">II", 0, 0)
    )
    tkhd = _mp4_full_box(b"tkhd", 0, 3, tkhd_payload)
    mdhd = _mp4_full_box(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, sample_rate, duration_tk, 0x55C4, 0))
    hdlr = _mp4_full_box(b"hdlr", 0, 0, struct.pack(">I4sIII", 0, b"soun", 0, 0, 0) + b"SoundHandler\x00")
    smhd = _mp4_full_box(b"smhd", 0, 0, struct.pack(">HH", 0, 0))
    dref = _mp4_full_box(b"dref", 0, 0, struct.pack(">I", 1) + _mp4_full_box(b"url ", 0, 1, b""))
    dinf = _mp4_box(b"dinf", dref)

    mp4a_payload = (
        b"\x00" * 6
        + struct.pack(">H", 1)
        + b"\x00" * 8
        + struct.pack(">HHHHII", channels, 16, 0, 0, sample_rate << 16, 0)[:-4]
        + _build_esds(asc)
    )
    mp4a = _mp4_box(b"mp4a", mp4a_payload)
    stsd = _mp4_full_box(b"stsd", 0, 0, struct.pack(">I", 1) + mp4a)
    stbl = _mp4_box(
        b"stbl",
        stsd
        + _encode_rle_stts(deltas)
        + _build_stsc_single_per_chunk()
        + _build_stsz(sizes)
        + _build_stco_or_co64(offsets, use_co64),
    )
    minf = _mp4_box(b"minf", smhd + dinf + stbl)
    mdia = _mp4_box(b"mdia", mdhd + hdlr + minf)
    return _mp4_box(b"trak", tkhd + mdia)


def _demux_ts_streams(ts_path: Path) -> tuple:
    pmt_pid = None
    video_pid = None
    audio_pid = None
    video_pes = []
    audio_pes = []
    cur_v = bytearray()
    cur_a = bytearray()
    v_started = False
    a_started = False

    with ts_path.open("rb") as f:
        while True:
            chunk = f.read(188 * 2048)
            if not chunk:
                break
            n = len(chunk)
            pos = 0
            while pos + 188 <= n:
                if chunk[pos] != 0x47:
                    nxt = chunk.find(b"\x47", pos + 1)
                    if nxt == -1:
                        break
                    pos = nxt
                    continue
                b1 = chunk[pos + 1]
                b2 = chunk[pos + 2]
                b3 = chunk[pos + 3]
                pusi = (b1 & 0x40) != 0
                pid = ((b1 & 0x1F) << 8) | b2
                afc = (b3 >> 4) & 0x03
                off = pos + 4
                if afc in (2, 3):
                    afl = chunk[off]
                    off += 1 + afl
                if afc in (1, 3) and off < pos + 188:
                    payload = chunk[off : pos + 188]
                    if pid == 0 and pmt_pid is None:
                        p = payload[1 + payload[0] :] if pusi else payload
                        if len(p) >= 12 and p[0] == 0x00:
                            sec_len = ((p[1] & 0x0F) << 8) | p[2]
                            idx = 8
                            end = min(len(p) - 4, 3 + sec_len - 4)
                            while idx + 4 <= end:
                                prog_num = (p[idx] << 8) | p[idx + 1]
                                ppid = ((p[idx + 2] & 0x1F) << 8) | p[idx + 3]
                                if prog_num != 0:
                                    pmt_pid = ppid
                                    break
                                idx += 4
                    elif pmt_pid is not None and pid == pmt_pid and (video_pid is None or audio_pid is None):
                        p = payload[1 + payload[0] :] if pusi else payload
                        if len(p) >= 16 and p[0] == 0x02:
                            sec_len = ((p[1] & 0x0F) << 8) | p[2]
                            prog_info_len = ((p[10] & 0x0F) << 8) | p[11]
                            idx = 12 + prog_info_len
                            end = min(len(p) - 4, 3 + sec_len - 4)
                            while idx + 5 <= end:
                                stype = p[idx]
                                epid = ((p[idx + 1] & 0x1F) << 8) | p[idx + 2]
                                es_info_len = ((p[idx + 3] & 0x0F) << 8) | p[idx + 4]
                                if stype == 0x1B and video_pid is None:
                                    video_pid = epid
                                elif stype == 0x0F and audio_pid is None:
                                    audio_pid = epid
                                idx += 5 + es_info_len
                    elif pid == video_pid:
                        if pusi:
                            if v_started and cur_v:
                                video_pes.append(bytes(cur_v))
                                cur_v.clear()
                            v_started = True
                        if v_started:
                            cur_v.extend(payload)
                    elif pid == audio_pid:
                        if pusi:
                            if a_started and cur_a:
                                audio_pes.append(bytes(cur_a))
                                cur_a.clear()
                            a_started = True
                        if a_started:
                            cur_a.extend(payload)
                pos += 188
    if v_started and cur_v:
        video_pes.append(bytes(cur_v))
    if a_started and cur_a:
        audio_pes.append(bytes(cur_a))
    return video_pes, audio_pes


def _parse_pes(pes: bytes) -> tuple:
    if len(pes) < 9 or pes[0] != 0 or pes[1] != 0 or pes[2] != 1:
        return None, None, b""
    flags = pes[7]
    hdr_len = pes[8]
    data_start = 9 + hdr_len
    if data_start > len(pes):
        return None, None, b""
    pts = None
    dts = None
    if (flags & 0xC0) == 0x80 and len(pes) >= 14:
        pts = _read_ts_pts(pes, 9)
        dts = pts
    elif (flags & 0xC0) == 0xC0 and len(pes) >= 19:
        pts = _read_ts_pts(pes, 9)
        dts = _read_ts_pts(pes, 14)
    return pts, dts, pes[data_start:]


def _unwrap_90k(values: list) -> list:
    if not values:
        return []
    wrap = 1 << 33
    out = [values[0]]
    offset = 0
    prev = values[0]
    for v in values[1:]:
        diff = v - prev
        if diff < -(wrap // 2):
            offset += wrap
        elif diff > (wrap // 2):
            offset -= wrap
        out.append(v + offset)
        prev = v
    return out


def remux_ts_to_mp4(ts_path: Path, mp4_path: Path) -> bool:
    video_pes, audio_pes = _demux_ts_streams(ts_path)
    if not video_pes:
        return False

    sps = None
    pps = None
    v_samples = []
    v_pts_raw = []
    v_dts_raw = []
    keyframes = []

    for pes in video_pes:
        pts, dts, es = _parse_pes(pes)
        if not es or pts is None:
            continue
        nals = _split_annexb_nals(es)
        sample_buf = bytearray()
        is_key = False
        for nal in nals:
            ntype = nal[0] & 0x1F
            if ntype == 7:
                if sps is None:
                    sps = nal
                continue
            if ntype == 8:
                if pps is None:
                    pps = nal
                continue
            if ntype == 9:
                continue
            if ntype == 5:
                is_key = True
            sample_buf.extend(struct.pack(">I", len(nal)))
            sample_buf.extend(nal)
        if sample_buf:
            v_samples.append(bytes(sample_buf))
            v_pts_raw.append(pts)
            v_dts_raw.append(dts if dts is not None else pts)
            if is_key:
                keyframes.append(len(v_samples))

    if not v_samples or not sps or not pps:
        return False

    v_dts = _unwrap_90k(v_dts_raw)
    v_pts = _unwrap_90k(v_pts_raw)
    for i in range(1, len(v_dts)):
        if v_dts[i] <= v_dts[i - 1]:
            v_dts[i] = v_dts[i - 1] + 3000

    v_deltas = []
    for i in range(len(v_dts) - 1):
        d = v_dts[i + 1] - v_dts[i]
        v_deltas.append(d if 1 <= d <= 90000 else 3750)
    last_vd = v_deltas[-1] if v_deltas else 3750
    v_deltas.append(last_vd)
    v_ctts = [v_pts[i] - v_dts[i] for i in range(len(v_samples))]
    v_dur_90k = sum(v_deltas)

    a_samples = []
    sample_rate = 48000
    channels = 2
    asc = b"\x11\x90"
    a_cfg_set = False
    a_buf = bytearray()
    for pes in audio_pes:
        _, _, es = _parse_pes(pes)
        if es:
            a_buf.extend(es)
    ab = bytes(a_buf)
    an = len(ab)
    ai = 0
    while ai + 7 <= an:
        if ab[ai] != 0xFF or (ab[ai + 1] & 0xF0) != 0xF0:
            ai += 1
            continue
        prot_abs = ab[ai + 1] & 0x01
        profile = ((ab[ai + 2] >> 6) & 0x03) + 1
        sr_idx = (ab[ai + 2] >> 2) & 0x0F
        ch = ((ab[ai + 2] & 0x01) << 2) | ((ab[ai + 3] >> 6) & 0x03)
        frame_len = ((ab[ai + 3] & 0x03) << 11) | (ab[ai + 4] << 3) | ((ab[ai + 5] >> 5) & 0x07)
        hdr_sz = 7 if prot_abs else 9
        if frame_len < hdr_sz or ai + frame_len > an:
            break
        if not a_cfg_set and sr_idx < len(AAC_SAMPLE_RATES) and AAC_SAMPLE_RATES[sr_idx] > 0:
            sample_rate = AAC_SAMPLE_RATES[sr_idx]
            channels = ch if ch > 0 else 2
            val = (profile << 11) | (sr_idx << 7) | (channels << 3)
            asc = struct.pack(">H", val)
            a_cfg_set = True
        a_samples.append(ab[ai + hdr_sz : ai + frame_len])
        ai += frame_len

    width, height = _parse_sps_dimensions(sps)
    mv_timescale = 1000
    v_dur_mv = max(1, int(round(v_dur_90k * mv_timescale / 90000.0)))
    a_deltas = [1024] * len(a_samples)
    a_dur_tk = len(a_samples) * 1024
    a_dur_mv = max(1, int(round(a_dur_tk * mv_timescale / float(sample_rate)))) if a_samples else 0
    mv_dur = max(v_dur_mv, a_dur_mv)

    ftyp = _mp4_box(b"ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomiso2avc1mp41")
    v_sizes = [len(s) for s in v_samples]
    a_sizes = [len(s) for s in a_samples]
    total_mdat_payload = sum(v_sizes) + sum(a_sizes)
    use_co64 = (total_mdat_payload + 16 * 1024 * 1024) >= 0xFFFFFFFF
    mdat_hdr_len = 16 if total_mdat_payload + 8 >= 0xFFFFFFFF else 8

    def build_moov(v_offs: list, a_offs: list) -> bytes:
        identity = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
        next_tid = 3 if a_samples else 2
        mvhd_payload = (
            struct.pack(">IIII", 0, 0, mv_timescale, mv_dur)
            + struct.pack(">IH", 0x00010000, 0x0100)
            + b"\x00" * 10
            + identity
            + b"\x00" * 24
            + struct.pack(">I", next_tid)
        )
        mvhd = _mp4_full_box(b"mvhd", 0, 0, mvhd_payload)
        v_trak = _build_video_trak(
            1, 90000, v_dur_90k, v_dur_mv, width, height, sps, pps,
            v_deltas, v_ctts, v_sizes, v_offs, keyframes, use_co64,
        )
        a_trak = (
            _build_audio_trak(
                2, sample_rate, channels, a_dur_tk, a_dur_mv, asc,
                a_deltas, a_sizes, a_offs, use_co64,
            )
            if a_samples
            else b""
        )
        return _mp4_box(b"moov", mvhd + v_trak + a_trak)

    dummy_moov = build_moov([0] * len(v_samples), [0] * len(a_samples))
    base_off = len(ftyp) + len(dummy_moov) + mdat_hdr_len
    v_offs = []
    cur = base_off
    for sz in v_sizes:
        v_offs.append(cur)
        cur += sz
    a_offs = []
    for sz in a_sizes:
        a_offs.append(cur)
        cur += sz

    final_moov = build_moov(v_offs, a_offs)
    assert len(final_moov) == len(dummy_moov)

    with mp4_path.open("wb") as out_f:
        out_f.write(ftyp)
        out_f.write(final_moov)
        if mdat_hdr_len == 16:
            out_f.write(struct.pack(">I4sQ", 1, b"mdat", total_mdat_payload + 16))
        else:
            out_f.write(struct.pack(">I4s", total_mdat_payload + 8, b"mdat"))
        for s in v_samples:
            out_f.write(s)
        for s in a_samples:
            out_f.write(s)
    return mp4_path.exists() and mp4_path.stat().st_size > 0


class DownloadTask:
    def __init__(
        self,
        title: str,
        translation: str,
        embed_url: str,
        requested_quality: str = "max",
        season: int = 0,
        episode: int = 0,
        is_serial: bool = False,
        m3u8_url: str = "",
        resolved_quality: str = "",
        task_id: str = "",
    ):
        self.id = task_id or uuid.uuid4().hex[:12]
        self.title = title or "Видео"
        self.translation = translation or ""
        self.embed_url = embed_url
        self.requested_quality = requested_quality or "max"
        self.resolved_quality = resolved_quality or ""
        self.m3u8_url = m3u8_url or ""
        self.season = int(season or 0)
        self.episode = int(episode or 0)
        self.is_serial = bool(is_serial)
        self.status = "queued"
        self.progress = 0.0
        self.segments_done = 0
        self.segments_total = 0
        self.bytes_downloaded = 0
        self.speed_bps = 0.0
        self.eta_sec = 0
        self.output_path = ""
        self.temp_dir = ""
        self.error = ""
        self.created_at = int(time.time())
        self.finished_at = 0
        self.pause_event = asyncio.Event()
        self.pause_event.set()
        self.cancelled = False
        self._runner = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "translation": self.translation,
            "embed_url": self.embed_url,
            "requested_quality": self.requested_quality,
            "resolved_quality": self.resolved_quality,
            "season": self.season,
            "episode": self.episode,
            "is_serial": self.is_serial,
            "status": self.status,
            "progress": round(self.progress, 1),
            "segments_done": self.segments_done,
            "segments_total": self.segments_total,
            "bytes_downloaded": self.bytes_downloaded,
            "speed_bps": int(self.speed_bps),
            "eta_sec": int(self.eta_sec),
            "output_path": self.output_path,
            "error": self.error,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_saved(cls, data: dict) -> "DownloadTask":
        t = cls(
            title=data.get("title", "Видео"),
            translation=data.get("translation", ""),
            embed_url=data.get("embed_url", ""),
            requested_quality=data.get("requested_quality", "max"),
            season=data.get("season", 0),
            episode=data.get("episode", 0),
            is_serial=data.get("is_serial", False),
            resolved_quality=data.get("resolved_quality", ""),
            task_id=data.get("id", ""),
        )
        st = data.get("status", "completed")
        t.status = st if st in ("completed", "error", "cancelled") else "paused"
        if t.status == "paused":
            t.pause_event.clear()
        t.progress = float(data.get("progress", 0.0))
        t.segments_done = int(data.get("segments_done", 0))
        t.segments_total = int(data.get("segments_total", 0))
        t.bytes_downloaded = int(data.get("bytes_downloaded", 0))
        t.output_path = data.get("output_path", "")
        t.error = data.get("error", "")
        t.created_at = int(data.get("created_at", time.time()))
        t.finished_at = int(data.get("finished_at", 0))
        return t


class DownloadManager:
    def __init__(self, storage: Storage, client: TitleClient, on_completed=None):
        self.storage = storage
        self.client = client
        self.on_completed = on_completed
        self.tasks = []
        self._task_map = {}
        self._scheduler_task = None
        self._load_saved()

    def _load_saved(self):
        for item in self.storage.get_downloads_history():
            t = DownloadTask.from_saved(item)
            self.tasks.append(t)
            self._task_map[t.id] = t

    def _persist(self):
        self.storage.save_downloads_history([t.to_dict() for t in self.tasks])

    def start(self):
        if self._scheduler_task is None or self._scheduler_task.done():
            self._scheduler_task = asyncio.create_task(self._scheduler_loop())

    async def stop(self):
        for t in self.tasks:
            if t.status in ("queued", "resolving", "downloading", "muxing"):
                t.cancelled = True
                t.pause_event.set()
        if self._scheduler_task and not self._scheduler_task.done():
            self._scheduler_task.cancel()
            try:
                await self._scheduler_task
            except (asyncio.CancelledError, Exception):
                pass

    def list_tasks(self) -> list:
        return [t.to_dict() for t in self.tasks]

    def active_count(self) -> int:
        return sum(1 for t in self.tasks if t.status in ("queued", "resolving", "downloading", "muxing"))

    def add_downloads(self, items: list) -> list:
        added = []
        for item in items:
            t = DownloadTask(
                title=item.get("title") or "Видео",
                translation=item.get("translation") or "",
                embed_url=item.get("embed_url") or "",
                requested_quality=item.get("quality") or self.storage.get_settings().get("default_quality", "max"),
                season=item.get("season") or 0,
                episode=item.get("episode") or 0,
                is_serial=bool(item.get("is_serial")),
                m3u8_url=item.get("m3u8_url") or "",
                resolved_quality=item.get("resolved_quality") or "",
            )
            self.tasks.insert(0, t)
            self._task_map[t.id] = t
            added.append(t.to_dict())
        self._persist()
        return added

    def pause(self, task_id: str) -> bool:
        t = self._task_map.get(task_id)
        if not t:
            return False
        if t.status in ("queued", "resolving", "downloading"):
            t.pause_event.clear()
            t.status = "paused"
            t.speed_bps = 0.0
            t.eta_sec = 0
            self._persist()
            return True
        return False

    def resume(self, task_id: str) -> bool:
        t = self._task_map.get(task_id)
        if not t:
            return False
        if t.status == "paused":
            t.cancelled = False
            t.pause_event.set()
            if t._runner and not t._runner.done():
                t.status = "downloading"
            else:
                t.status = "queued"
            self._persist()
            return True
        return False

    def retry(self, task_id: str) -> bool:
        t = self._task_map.get(task_id)
        if not t:
            return False
        if t.status in ("error", "cancelled", "paused"):
            t.cancelled = False
            t.error = ""
            t.m3u8_url = ""
            t.speed_bps = 0.0
            t.eta_sec = 0
            t.pause_event.set()
            t.status = "queued"
            self._persist()
            return True
        return False

    def cancel(self, task_id: str) -> bool:
        t = self._task_map.get(task_id)
        if not t:
            return False
        t.cancelled = True
        t.pause_event.set()
        if t.status != "completed":
            t.status = "cancelled"
            t.speed_bps = 0.0
            t.eta_sec = 0
        if t._runner and not t._runner.done():
            t._runner.cancel()
        self._cleanup_temp(t)
        self._persist()
        return True

    def remove(self, task_id: str) -> bool:
        t = self._task_map.get(task_id)
        if not t:
            return False
        if t.status in ("queued", "resolving", "downloading", "muxing", "paused"):
            self.cancel(task_id)
        self.tasks = [x for x in self.tasks if x.id != task_id]
        self._task_map.pop(task_id, None)
        self._persist()
        return True

    def clear_finished(self):
        keep = []
        for t in self.tasks:
            if t.status in ("completed", "cancelled", "error"):
                self._task_map.pop(t.id, None)
            else:
                keep.append(t)
        self.tasks = keep
        self._persist()

    def _cleanup_temp(self, task: DownloadTask):
        if task.temp_dir and os.path.isdir(task.temp_dir):
            shutil.rmtree(task.temp_dir, ignore_errors=True)

    def _build_output_path(self, task: DownloadTask, ext: str) -> Path:
        settings = self.storage.get_settings()
        base_dir = Path(settings.get("download_dir") or get_default_downloads_dir())
        if not _is_dir_writable(base_dir):
            base_dir = get_app_data_dir() / "Downloads"
            base_dir.mkdir(parents=True, exist_ok=True)
        title_clean = sanitize_filename(task.title, 80)
        tr_clean = sanitize_filename(task.translation, 40) if task.translation else ""
        if settings.get("create_subfolders", True):
            folder_name = f"{title_clean} [{tr_clean}]" if tr_clean else title_clean
            target_dir = base_dir / sanitize_filename(folder_name, 100)
        else:
            target_dir = base_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        parts = [title_clean]
        if task.is_serial and task.episode > 0:
            if task.season > 0:
                parts.append(f"S{task.season:02d}E{task.episode:02d}")
            else:
                parts.append(f"E{task.episode:02d}")
        if tr_clean and not settings.get("create_subfolders", True):
            parts.append(f"[{tr_clean}]")
        if task.resolved_quality:
            parts.append(f"[{task.resolved_quality}]")
        stem = sanitize_filename(" - ".join(parts), 130)
        out = target_dir / f"{stem}.{ext}"
        idx = 2
        while out.exists() and str(out) != task.output_path:
            out = target_dir / f"{stem} ({idx}).{ext}"
            idx += 1
        return out

    async def _scheduler_loop(self):
        while True:
            try:
                settings = self.storage.get_settings()
                max_conc = max(1, int(settings.get("max_concurrent_downloads", 2)))
                running = sum(
                    1
                    for t in self.tasks
                    if t._runner is not None and not t._runner.done() and t.status in ("resolving", "downloading", "muxing")
                )
                if running < max_conc:
                    queued = [t for t in reversed(self.tasks) if t.status == "queued"]
                    for t in queued[: max_conc - running]:
                        t.status = "resolving"
                        t._runner = asyncio.create_task(self._run_task(t))
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(0.4)

    async def _run_task(self, task: DownloadTask):
        try:
            await task.pause_event.wait()
            if task.cancelled:
                return

            task.status = "resolving"
            if not task.m3u8_url:
                info = await self.client.extract_video_links(task.embed_url)
                chosen = choose_quality(info["qualities"], task.requested_quality)
                if not chosen:
                    raise RuntimeError("Не найдено подходящее качество видео")
                task.m3u8_url = chosen["url"]
                task.resolved_quality = chosen["label"]

            settings = self.storage.get_settings()
            use_mp4 = bool(settings.get("remux_mp4", True))
            output_path = self._build_output_path(task, "mp4" if use_mp4 else "ts")
            task.output_path = str(output_path)

            temp_dir = get_temp_base_dir() / f"td_tmp_{task.id}"
            temp_dir.mkdir(parents=True, exist_ok=True)
            task.temp_dir = str(temp_dir)

            async with self.client.create_http_client(timeout_sec=45.0) as http:
                playlist_url = task.m3u8_url
                resp = await http.get(playlist_url)
                if resp.status_code != 200:
                    raise RuntimeError(f"Ошибка загрузки плейлиста: HTTP {resp.status_code}")
                playlist_text = resp.text

                variants, segments = parse_m3u8(playlist_text, playlist_url)
                if not segments and variants:
                    playlist_url = variants[0][1]
                    resp = await http.get(playlist_url)
                    if resp.status_code != 200:
                        raise RuntimeError(f"Ошибка загрузки варианта плейлиста: HTTP {resp.status_code}")
                    playlist_text = resp.text
                    _, segments = parse_m3u8(playlist_text, playlist_url)

                if not segments:
                    raise RuntimeError("Плейлист HLS не содержит сегментов")

                task.segments_total = len(segments)
                task.status = "downloading"
                seg_conc = max(1, min(12, int(settings.get("segment_concurrency", 6))))
                sem = asyncio.Semaphore(seg_conc)
                speed_samples = []
                lock = asyncio.Lock()

                async def download_segment(idx: int, seg_url: str):
                    seg_file = temp_dir / f"seg_{idx:06d}.ts"
                    if seg_file.exists() and seg_file.stat().st_size > 0:
                        async with lock:
                            task.segments_done += 1
                            task.bytes_downloaded += seg_file.stat().st_size
                            task.progress = (task.segments_done / task.segments_total) * 94.0
                        return

                    async with sem:
                        for attempt in range(4):
                            await task.pause_event.wait()
                            if task.cancelled:
                                return
                            try:
                                r = await http.get(seg_url)
                                if r.status_code != 200:
                                    raise RuntimeError(f"HTTP {r.status_code}")
                                data = r.content
                                if not data:
                                    raise RuntimeError("Пустой сегмент")
                                seg_tmp = temp_dir / f"seg_{idx:06d}.part"
                                seg_tmp.write_bytes(data)
                                os.replace(seg_tmp, seg_file)
                                now = time.monotonic()
                                async with lock:
                                    task.segments_done += 1
                                    task.bytes_downloaded += len(data)
                                    task.progress = (task.segments_done / task.segments_total) * 94.0
                                    speed_samples.append((now, len(data)))
                                    cutoff = now - 5.0
                                    while speed_samples and speed_samples[0][0] < cutoff:
                                        speed_samples.pop(0)
                                    if len(speed_samples) >= 2:
                                        dt = max(0.5, now - speed_samples[0][0])
                                        total_b = sum(b for _, b in speed_samples)
                                        task.speed_bps = total_b / dt
                                        if task.segments_done > 0 and task.speed_bps > 0:
                                            avg_seg = task.bytes_downloaded / task.segments_done
                                            rem_bytes = avg_seg * (task.segments_total - task.segments_done)
                                            task.eta_sec = int(rem_bytes / task.speed_bps)
                                return
                            except asyncio.CancelledError:
                                raise
                            except Exception:
                                if attempt == 3:
                                    raise
                                await asyncio.sleep(0.8 * (attempt + 1))

                task.segments_done = 0
                task.bytes_downloaded = 0
                await asyncio.gather(*(download_segment(i, u) for i, u in enumerate(segments)))

            if task.cancelled:
                return

            task.status = "muxing"
            task.speed_bps = 0.0
            task.eta_sec = 0
            task.progress = 96.0

            merged_ts = temp_dir / "merged.ts"
            await asyncio.to_thread(self._concat_segments, temp_dir, len(segments), merged_ts)
            task.progress = 98.0

            if use_mp4:
                ok = await asyncio.to_thread(remux_ts_to_mp4, merged_ts, output_path)
                if not ok:
                    fallback_ts = output_path.with_suffix(".ts")
                    shutil.move(str(merged_ts), str(fallback_ts))
                    output_path = fallback_ts
                    task.output_path = str(output_path)
            else:
                shutil.move(str(merged_ts), str(output_path))

            self._cleanup_temp(task)
            task.progress = 100.0
            task.status = "completed"
            task.finished_at = int(time.time())
            if output_path.exists():
                task.bytes_downloaded = output_path.stat().st_size
            self._persist()
            if self.on_completed and output_path.exists():
                try:
                    res = self.on_completed(str(output_path))
                    if asyncio.iscoroutine(res):
                        asyncio.create_task(res)
                except Exception:
                    pass
        except asyncio.CancelledError:
            if task.status != "cancelled":
                task.status = "cancelled"
            self._persist()
        except Exception as e:
            if not task.cancelled:
                task.status = "error"
                task.error = str(e)
                task.speed_bps = 0.0
                task.eta_sec = 0
                self._persist()

    @staticmethod
    def _concat_segments(temp_dir: Path, count: int, merged_ts: Path):
        with merged_ts.open("wb") as out_f:
            for i in range(count):
                seg = temp_dir / f"seg_{i:06d}.ts"
                if seg.exists():
                    with seg.open("rb") as in_f:
                        shutil.copyfileobj(in_f, out_f, length=262144)


def _looks_like_image(data: bytes, url: str = "") -> bool:
    if not data or len(data) < 128:
        return False
    if "st.kp.yandex.net" in (url or ""):
        if data[:6] in (b"GIF87a", b"GIF89a") or len(data) < 4096:
            return False
    if data[:3] == b"\xff\xd8\xff":
        return True
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return True
    return False


class PosterCache:
    def __init__(self, client: TitleClient, max_files: int = 180):
        self.client = client
        self.max_files = max_files
        self._dir = get_temp_base_dir() / "td_poster_cache_v2"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._sem = asyncio.Semaphore(6)
        self._inflight = {}
        self._host_failures = {}
        self._host_blocked_until = {}
        self._failed_keys = TTLCache(max_size=256, ttl_sec=120.0)

    def _cache_path(self, cache_key: str, fallback: bool = False) -> Path:
        h = hashlib.sha1(cache_key.encode("utf-8", errors="ignore")).hexdigest()[:20]
        return self._dir / (f"{h}.fb.img" if fallback else f"{h}.img")

    def get_cached(self, cache_key: str) -> str:
        if not cache_key:
            return ""
        p = self._cache_path(cache_key, fallback=False)
        try:
            if p.is_file() and p.stat().st_size >= 128:
                return str(p)
        except OSError:
            pass
        fb = self._cache_path(cache_key, fallback=True)
        try:
            if fb.is_file() and fb.stat().st_size >= 128 and (time.time() - fb.stat().st_mtime) < 600:
                return str(fb)
        except OSError:
            pass
        return ""

    def _is_host_blocked(self, host: str) -> bool:
        until = self._host_blocked_until.get(host, 0.0)
        if until and time.monotonic() < until:
            return True
        return False

    def _record_host_ok(self, host: str):
        self._host_failures[host] = 0
        self._host_blocked_until.pop(host, None)

    def _record_host_fail(self, host: str):
        cnt = self._host_failures.get(host, 0) + 1
        self._host_failures[host] = cnt
        if cnt >= 3:
            self._host_blocked_until[host] = time.monotonic() + 120.0

    def _prune_old(self):
        try:
            files = sorted(self._dir.glob("*.img"), key=lambda x: x.stat().st_mtime)
            excess = len(files) - self.max_files
            for f in files[: max(0, excess)]:
                f.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _is_screenshot_url(url: str) -> bool:
        return "/screenshots/" in (url or "").lower()

    async def fetch_poster(self, cache_key: str, urls: list) -> str:
        if not cache_key or not urls:
            return ""
        existing = self.get_cached(cache_key)
        if existing:
            return existing
        if self._failed_keys.get(cache_key):
            return ""
        inflight = self._inflight.get(cache_key)
        if inflight is not None:
            return await asyncio.shield(inflight)

        async def _do_fetch() -> str:
            ordered = []
            seen = set()
            for u in urls:
                nu = normalize_url(u)
                if nu and nu not in seen:
                    seen.add(nu)
                    ordered.append(nu)
            if not ordered:
                return ""
            real_p = [u for u in ordered if not self._is_screenshot_url(u)]
            shot_p = [u for u in ordered if self._is_screenshot_url(u)]
            ordered = real_p + shot_p
            client = self.client.get_shared_client()
            async with self._sem:
                for u in ordered:
                    host = urlparse(u).netloc.lower()
                    if host and self._is_host_blocked(host):
                        continue
                    try:
                        resp = await client.get(
                            u,
                            timeout=httpx.Timeout(4.5, connect=3.5),
                            headers={"Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
                        )
                        if resp.status_code == 200 and _looks_like_image(resp.content, u):
                            if host:
                                self._record_host_ok(host)
                            is_fb = self._is_screenshot_url(u)
                            target = self._cache_path(cache_key, fallback=is_fb)
                            tmp = target.with_suffix(".tmp")
                            tmp.write_bytes(resp.content)
                            os.replace(tmp, target)
                            self._prune_old()
                            return str(target)
                    except Exception:
                        if host:
                            self._record_host_fail(host)
                for u in ordered:
                    host = urlparse(u).netloc.lower()
                    if not (host and self._is_host_blocked(host)):
                        continue
                    try:
                        resp = await client.get(
                            u,
                            timeout=httpx.Timeout(3.5, connect=2.5),
                            headers={"Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
                        )
                        if resp.status_code == 200 and _looks_like_image(resp.content, u):
                            self._record_host_ok(host)
                            is_fb = self._is_screenshot_url(u)
                            target = self._cache_path(cache_key, fallback=is_fb)
                            tmp = target.with_suffix(".tmp")
                            tmp.write_bytes(resp.content)
                            os.replace(tmp, target)
                            self._prune_old()
                            return str(target)
                    except Exception:
                        pass
            self._failed_keys.set(cache_key, True)
            return ""

        task = asyncio.create_task(_do_fetch())
        self._inflight[cache_key] = task
        try:
            return await asyncio.shield(task)
        finally:
            if self._inflight.get(cache_key) is task:
                self._inflight.pop(cache_key, None)


VIDEO_EXTS = {".mp4", ".ts", ".mkv", ".webm", ".m4v"}


def _natural_sort_key(text: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text or "")]


def scan_offline_library(storage: Storage) -> list:
    settings = storage.get_settings()
    dl_hist = {os.path.normpath(x.get("output_path", "")): x for x in storage.get_downloads_history() if x.get("output_path")}
    roots = []
    for cand in (
        settings.get("download_dir") or "",
        str(get_app_data_dir() / "Downloads"),
        "/storage/emulated/0/Download/TitleDownloader" if is_android_env() else "",
    ):
        if cand:
            p = Path(cand)
            norm = os.path.normpath(str(p))
            if p.is_dir() and norm not in roots:
                roots.append(norm)

    seen_files = set()
    groups = {}

    for root_str in roots:
        root = Path(root_str)
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and not d.startswith("td_tmp_")]
                for fn in filenames:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in VIDEO_EXTS:
                        continue
                    full = os.path.normpath(os.path.join(dirpath, fn))
                    if full in seen_files:
                        continue
                    try:
                        st = os.stat(full)
                    except OSError:
                        continue
                    if st.st_size < 1024:
                        continue
                    seen_files.add(full)
                    meta = dl_hist.get(full) or {}
                    rel_dir = os.path.relpath(dirpath, root)
                    if meta.get("title"):
                        tr_p = f" [{meta['translation']}]" if meta.get("translation") else ""
                        grp_title = f"{meta['title']}{tr_p}"
                    elif rel_dir and rel_dir != ".":
                        grp_title = rel_dir.replace("\\", " / ")
                    else:
                        grp_title = "Скачанные видео"

                    season_num = int(meta.get("season") or 0)
                    ep_num = int(meta.get("episode") or 0)
                    if ep_num == 0:
                        m_se = re.search(r"S(\d+)E(\d+)", fn, re.IGNORECASE)
                        if m_se:
                            season_num = int(m_se.group(1))
                            ep_num = int(m_se.group(2))
                        else:
                            m_e = re.search(r"(?:^|[\s\-_])E(\d+)(?:[\s\-_\.]|$)", fn, re.IGNORECASE)
                            if m_e:
                                ep_num = int(m_e.group(1))

                    if ep_num > 0:
                        ep_label = f"S{season_num:02d}E{ep_num:02d}" if season_num > 0 else f"Серия {ep_num}"
                    else:
                        ep_label = os.path.splitext(fn)[0]

                    entry = {
                        "path": full,
                        "filename": fn,
                        "title": meta.get("title") or grp_title,
                        "group_title": grp_title,
                        "translation": meta.get("translation") or "",
                        "quality": meta.get("resolved_quality") or "",
                        "season": season_num,
                        "episode": ep_num,
                        "ep_label": ep_label,
                        "size": st.st_size,
                        "mtime": int(st.st_mtime),
                    }
                    groups.setdefault(grp_title, []).append(entry)
        except OSError:
            continue

    result = []
    for grp_title, files in groups.items():
        files.sort(key=lambda x: (x["season"], x["episode"] if x["episode"] > 0 else 999999, _natural_sort_key(x["filename"])))
        total_size = sum(x["size"] for x in files)
        latest_mtime = max(x["mtime"] for x in files)
        result.append(
            {
                "group_title": grp_title,
                "count": len(files),
                "total_size": total_size,
                "latest_mtime": latest_mtime,
                "files": files,
            }
        )
    result.sort(key=lambda x: x["latest_mtime"], reverse=True)
    return result
