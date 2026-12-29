import asyncio
import base64
import json
import re
import socket
import ssl
import time
from collections import OrderedDict
from urllib.parse import urlencode, urlparse, urlunparse

import aiohttp
from aiohttp_socks import ProxyConnector

from app.config import DEFAULT_TOKEN, MIRROR_DOMAINS, Storage

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

API_HOSTS = [
    "https://kodik-api.com",
]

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


def decode_kodik_src(encoded: str) -> str:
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
    for u in raw_list:
        if "shikimori." in u:
            if u not in shiki_list:
                shiki_list.append(u)
            alt = u.replace("shikimori.io", "shikimori.one") if "shikimori.io" in u else u.replace("shikimori.one", "shikimori.io")
            if alt not in shiki_list:
                shiki_list.append(alt)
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


def group_kodik_results(raw_results: list, group: bool = True) -> list:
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


class KodikError(Exception):
    pass


class KodikClient:
    def __init__(self, storage: Storage):
        self.storage = storage
        self._js_endpoint_cache = {}
        self._known_endpoint = "/ftor"
        self._working_api_host = API_HOSTS[0]
        self._fallback_token = ""
        self._session = None
        self._session_key = None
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

    def _make_ssl_ctx(self):
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
        return ssl_ctx

    def create_session(self, timeout_sec: int = 30) -> aiohttp.ClientSession:
        settings = self.storage.get_settings()
        mode = settings.get("network_mode", "direct")
        proxy_url = (settings.get("proxy_url") or "").strip()
        ssl_ctx = self._make_ssl_ctx()
        timeout = aiohttp.ClientTimeout(total=timeout_sec, connect=8)
        headers = {
            "User-Agent": USER_AGENT,
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        if mode == "proxy" and proxy_url:
            connector = ProxyConnector.from_url(proxy_url, ssl=ssl_ctx, limit=64, ttl_dns_cache=600)
            return aiohttp.ClientSession(connector=connector, timeout=timeout, headers=headers, trust_env=False)
        connector = aiohttp.TCPConnector(
            ssl=ssl_ctx,
            family=socket.AF_INET,
            limit=64,
            limit_per_host=24,
            ttl_dns_cache=600,
            keepalive_timeout=120,
        )
        trust_env = mode == "system"
        return aiohttp.ClientSession(connector=connector, timeout=timeout, headers=headers, trust_env=trust_env)

    def get_shared_session(self) -> aiohttp.ClientSession:
        settings = self.storage.get_settings()
        key = (settings.get("network_mode"), settings.get("proxy_url"))
        if self._session is None or self._session.closed or self._session_key != key:
            old = self._session
            if old and not old.closed:
                asyncio.create_task(old.close())
            self._session = self.create_session(timeout_sec=25)
            self._session_key = key
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    async def warmup(self):
        session = self.get_shared_session()
        async def ping(url):
            try:
                async with session.head(url, timeout=aiohttp.ClientTimeout(total=4)) as _:
                    pass
            except Exception:
                pass
        await asyncio.gather(
            ping("https://kodik-api.com"),
            ping("https://kodikplayer.com"),
            return_exceptions=True,
        )

    def _get_token(self) -> str:
        return self._fallback_token or self.storage.get_effective_token()

    async def _refresh_public_token(self, session: aiohttp.ClientSession) -> str:
        try:
            async with session.get("https://kodik-add.com/add-players.min.js?v=2", timeout=aiohttp.ClientTimeout(total=6)) as resp:
                if resp.status == 200:
                    text = await resp.text(errors="replace")
                    m = re.search(r'token\s*=\s*["\']([0-9a-fA-F]{32})["\']', text)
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
        session = self.get_shared_session()

        if full_url:
            try:
                async with session.post(full_url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    text = await resp.text(errors="replace")
                    if resp.status == 200:
                        return json.loads(text)
                    last_err = f"HTTP {resp.status}: {text[:200]}"
            except Exception as e:
                last_err = str(e)
            raise KodikError(f"Ошибка загрузки следующей страницы: {self._scrub_secret(last_err, token)}")

        for attempt in range(2):
            for host in hosts:
                q = dict(params or {})
                q["token"] = token
                url = f"{host}{path}?{urlencode(q)}"
                try:
                    async with session.post(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                        text = await resp.text(errors="replace")
                        if resp.status == 200:
                            data = json.loads(text)
                            if isinstance(data, dict) and data.get("error"):
                                err_msg = str(data.get("error"))
                                if "token" in err_msg.lower() and attempt == 0:
                                    token = await self._refresh_public_token(session)
                                    break
                                last_err = err_msg
                                continue
                            self._working_api_host = host
                            return data
                        if resp.status in (401, 403) and attempt == 0:
                            token = await self._refresh_public_token(session)
                            break
                        last_err = f"HTTP {resp.status}"
                except Exception as e:
                    last_err = str(e)
        raise KodikError(f"Не удалось связаться с сервером каталога ({self._scrub_secret(last_err, token)})")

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
                raise KodikError("Сессия пагинации истекла, повторите поиск")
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
        items = group_kodik_results(raw, group=group)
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
                raise KodikError("Сессия пагинации истекла, обновите каталог")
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
        items = group_kodik_results(raw, group=group)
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

        grouped = group_kodik_results(all_raw, group=True)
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

    async def _resolve_js_endpoint(self, session: aiohttp.ClientSession, domain: str, js_path: str) -> str:
        if js_path in self._js_endpoint_cache:
            return self._js_endpoint_cache[js_path]
        js_url = f"https://{domain}/{js_path.lstrip('/')}"
        try:
            async with session.get(js_url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    js_text = await resp.text(errors="replace")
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

    async def _post_ftor(self, session: aiohttp.ClientSession, domain: str, endpoint: str, form: dict, referer: str):
        post_url = f"https://{domain}{endpoint}"
        post_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": referer,
        }
        async with session.post(post_url, data=form, headers=post_headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            text = await resp.text(errors="replace")
            return resp.status, text

    async def _extract_from_single_url(self, session: aiohttp.ClientSession, url: str) -> dict:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            html = await resp.text(errors="replace")
            if resp.status != 200:
                raise KodikError(f"HTTP {resp.status}")

        m_params = re.search(r"var\s+urlParams\s*=\s*'([^']*)'", html)
        if not m_params:
            m_params = re.search(r'var\s+urlParams\s*=\s*"([^"]*)"', html)
        if not m_params:
            low = html.lower()
            if "недоступно в вашей стране" in low or "geo" in low or "blocked" in low or "заблокировано" in low:
                raise KodikError("GEO_BLOCKED: Видео ограничено по региону для текущего IP")
            if "удалено" in low or "not found" in low or "404" in low:
                raise KodikError("NOT_FOUND: Видео не найдено или удалено")
            raise KodikError("Не удалось найти параметры видеоплеера на странице")

        url_params = json.loads(m_params.group(1))
        m_type = re.search(r"vInfo\.type\s*=\s*['\"]([^'\"]+)['\"]", html) or re.search(r"videoInfo\.type\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_hash = re.search(r"vInfo\.hash\s*=\s*['\"]([^'\"]+)['\"]", html) or re.search(r"videoInfo\.hash\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_id = re.search(r"vInfo\.id\s*=\s*['\"]([^'\"]+)['\"]", html) or re.search(r"videoInfo\.id\s*=\s*['\"]([^'\"]+)['\"]", html)

        if not (m_type and m_hash and m_id):
            raise KodikError("Не найдены параметры vInfo (type/hash/id)")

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
        status, text = await self._post_ftor(session, domain, endpoint, form, url)
        if status in (404, 405):
            m_js = re.search(r'src="/(assets/js/app\.player_[^"]+\.js)"', html)
            if m_js:
                new_ep = await self._resolve_js_endpoint(session, domain, m_js.group(1))
                if new_ep != endpoint:
                    endpoint = new_ep
                    status, text = await self._post_ftor(session, domain, endpoint, form, url)

        if status != 200:
            m_msg = re.search(r'class="message[^"]*"[^>]*>(.*?)</div>', text, re.S)
            if m_msg:
                clean_msg = re.sub(r"<[^>]+>", " ", m_msg.group(1)).strip()
                raise KodikError(f"Плеер: {clean_msg} (HTTP {status})")
            raise KodikError(f"Ошибка {endpoint}: HTTP {status}")

        vdata = json.loads(text)
        links_raw = vdata.get("links") or {}
        qualities = []
        for q_key, entries in links_raw.items():
            if not entries:
                continue
            src = entries[0].get("src") if isinstance(entries[0], dict) else str(entries[0])
            decoded = decode_kodik_src(src)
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
            raise KodikError("Не найдено доступных видеопотоков")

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
            session = self.get_shared_session()
            for cand in candidates:
                try:
                    res = await self._extract_from_single_url(session, cand)
                    self._resolve_cache.set(norm, res)
                    return res
                except Exception as e:
                    msg = str(e)
                    errors.append(f"{urlparse(cand).netloc}: {msg}")
                    if "Плеер:" in msg or "NOT_FOUND" in msg:
                        break
            joined = "; ".join(errors[:3])
            if any("GEO_BLOCKED" in e for e in errors):
                raise KodikError(
                    "Видео ограничено по региону для текущего IP. "
                    "Попробуйте переключить режим сети/прокси в Настройках или выберите другую озвучку. "
                    f"({joined})"
                )
            raise KodikError(f"Не удалось извлечь видеопоток: {joined}")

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
        asyncio.create_task(_bg())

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
