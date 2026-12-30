import json
import os
import re
import sys
import threading
import time
from pathlib import Path

VIDEO_EXTS = {".mp4", ".ts", ".mkv", ".webm", ".m4v"}

MIRROR_DOMAINS = [
    "kodikplayer.com",
    "kodik.info",
    "aniqit.com",
]


def get_resource_path(*parts: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath(*parts)


def load_default_token() -> str:
    env_tok = (os.environ.get("TD_API_TOKEN") or os.environ.get("KODIK_API_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    try:
        from app._embedded_token import get_token

        emb = (get_token() or "").strip()
        if emb:
            return emb
    except Exception:
        pass
    local_candidates = [
        Path(__file__).resolve().parent.parent / "token.local",
        Path.cwd() / "token.local",
    ]
    for path in local_candidates:
        try:
            if path.is_file():
                tok = path.read_text(encoding="utf-8").strip()
                if tok:
                    return tok
        except OSError:
            pass
    return ""


DEFAULT_TOKEN = load_default_token()


def get_app_data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    data_dir = Path(base) / "TitleDownloader"
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir
    except OSError:
        fallback = Path(__file__).resolve().parent.parent / "data"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def get_default_downloads_dir() -> str:
    dl = Path.home() / "Downloads" / "TitleDownloader"
    try:
        dl.mkdir(parents=True, exist_ok=True)
        return str(dl)
    except OSError:
        fallback = Path(__file__).resolve().parent.parent / "downloads"
        fallback.mkdir(parents=True, exist_ok=True)
        return str(fallback)


DEFAULT_SETTINGS = {
    "download_dir": "",
    "default_quality": "max",
    "max_concurrent_downloads": 2,
    "segment_concurrency": 8,
    "remux_mp4": True,
    "create_subfolders": True,
    "auto_next_episode": True,
    "group_results": True,
    "network_mode": "direct",
    "proxy_url": "",
    "api_token": "",
    "preferred_mirror": "auto",
    "external_player": "",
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
            self._history = filtered[:120]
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

    def toggle_bookmark(self, item: dict) -> dict:
        with self._lock:
            key = item.get("group_key") or item.get("kodik_id") or item.get("title")
            exists = any((x.get("group_key") or x.get("kodik_id") or x.get("title")) == key for x in self._bookmarks)
            if exists:
                self._bookmarks = [x for x in self._bookmarks if (x.get("group_key") or x.get("kodik_id") or x.get("title")) != key]
                saved = False
            else:
                item["saved_at"] = int(time.time())
                self._bookmarks.insert(0, item)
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


def _natural_sort_key(text: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text or "")]


def get_allowed_offline_roots(storage: Storage) -> list:
    settings = storage.get_settings()
    roots = []
    for cand in (
        settings.get("download_dir") or "",
        get_default_downloads_dir(),
    ):
        if cand:
            try:
                p = Path(cand).resolve()
                if p.is_dir() and p not in roots:
                    roots.append(p)
            except OSError:
                continue
    return roots


def is_path_allowed_offline(storage: Storage, raw_path: str) -> Path:
    if not raw_path:
        return None
    try:
        target = Path(raw_path).resolve()
    except OSError:
        return None
    if not target.is_file() or target.suffix.lower() not in VIDEO_EXTS:
        return None
    for root in get_allowed_offline_roots(storage):
        try:
            target.relative_to(root)
            return target
        except ValueError:
            continue
    norm_t = os.path.normcase(str(target))
    for item in storage.get_downloads_history():
        op = item.get("output_path") or ""
        if op:
            try:
                if os.path.normcase(str(Path(op).resolve())) == norm_t:
                    return target
            except OSError:
                continue
    return None


def scan_offline_library(storage: Storage) -> list:
    dl_hist = {}
    for x in storage.get_downloads_history():
        op = x.get("output_path") or ""
        if op:
            try:
                dl_hist[os.path.normcase(str(Path(op).resolve()))] = x
            except OSError:
                dl_hist[os.path.normcase(os.path.normpath(op))] = x

    roots = get_allowed_offline_roots(storage)
    seen_files = set()
    groups = {}

    for root in roots:
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and not d.startswith("td_tmp_")]
                for fn in filenames:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in VIDEO_EXTS:
                        continue
                    try:
                        full_path = Path(dirpath, fn).resolve()
                    except OSError:
                        continue
                    norm_key = os.path.normcase(str(full_path))
                    if norm_key in seen_files:
                        continue
                    try:
                        st = full_path.stat()
                    except OSError:
                        continue
                    if st.st_size < 1024:
                        continue
                    seen_files.add(norm_key)
                    meta = dl_hist.get(norm_key) or {}
                    rel_dir = os.path.relpath(dirpath, str(root))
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
                        "path": str(full_path),
                        "folder": str(full_path.parent),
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
                "folder": files[0]["folder"],
                "count": len(files),
                "total_size": total_size,
                "latest_mtime": latest_mtime,
                "files": files,
            }
        )
    result.sort(key=lambda x: x["latest_mtime"], reverse=True)
    return result
