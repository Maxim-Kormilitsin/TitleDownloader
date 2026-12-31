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
