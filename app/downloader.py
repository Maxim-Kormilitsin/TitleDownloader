import asyncio
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urljoin

import imageio_ffmpeg

from app.config import Storage
from app.kodik import KodikClient

INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def sanitize_filename(name: str, max_len: int = 120) -> str:
    cleaned = INVALID_FILENAME_RE.sub(" ", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "video"
    return cleaned[:max_len].rstrip(" .")


def get_ffmpeg_path() -> str:
    try:
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass
    found = shutil.which("ffmpeg")
    return found or ""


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
    def __init__(self, storage: Storage, kodik: KodikClient):
        self.storage = storage
        self.kodik = kodik
        self.tasks = []
        self._task_map = {}
        self._scheduler_task = None
        self._ffmpeg = get_ffmpeg_path()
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
        if t.status not in ("completed",):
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
        base_dir = Path(settings.get("download_dir") or (Path.home() / "Downloads" / "TitleDownloader"))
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
                info = await self.kodik.extract_video_links(task.embed_url)
                chosen = choose_quality(info["qualities"], task.requested_quality)
                if not chosen:
                    raise RuntimeError("Не найдено подходящее качество видео")
                task.m3u8_url = chosen["url"]
                task.resolved_quality = chosen["label"]

            settings = self.storage.get_settings()
            use_mp4 = bool(settings.get("remux_mp4", True) and self._ffmpeg)
            ext = "mp4" if use_mp4 else "ts"
            output_path = self._build_output_path(task, ext)
            task.output_path = str(output_path)

            temp_dir = output_path.parent / f".td_tmp_{task.id}"
            temp_dir.mkdir(parents=True, exist_ok=True)
            task.temp_dir = str(temp_dir)

            async with self.kodik.create_session(timeout_sec=45) as session:
                playlist_url = task.m3u8_url
                async with session.get(playlist_url) as resp:
                    if resp.status != 200:
                        raise RuntimeError(f"Ошибка загрузки плейлиста: HTTP {resp.status}")
                    playlist_text = await resp.text(errors="replace")

                variants, segments = parse_m3u8(playlist_text, playlist_url)
                if not segments and variants:
                    playlist_url = variants[0][1]
                    async with session.get(playlist_url) as resp:
                        if resp.status != 200:
                            raise RuntimeError(f"Ошибка загрузки варианта плейлиста: HTTP {resp.status}")
                        playlist_text = await resp.text(errors="replace")
                    _, segments = parse_m3u8(playlist_text, playlist_url)

                if not segments:
                    raise RuntimeError("Плейлист HLS не содержит сегментов")

                task.segments_total = len(segments)
                task.status = "downloading"
                seg_conc = max(1, min(16, int(settings.get("segment_concurrency", 8))))
                sem = asyncio.Semaphore(seg_conc)

                speed_samples = []
                lock = asyncio.Lock()

                async def download_segment(idx: int, seg_url: str):
                    seg_file = temp_dir / f"seg_{idx:06d}.ts"
                    if seg_file.exists() and seg_file.stat().st_size > 0:
                        async with lock:
                            task.segments_done += 1
                            task.bytes_downloaded += seg_file.stat().st_size
                            task.progress = (task.segments_done / task.segments_total) * 95.0
                        return

                    async with sem:
                        for attempt in range(4):
                            await task.pause_event.wait()
                            if task.cancelled:
                                return
                            try:
                                async with session.get(seg_url) as resp:
                                    if resp.status != 200:
                                        raise RuntimeError(f"HTTP {resp.status}")
                                    data = await resp.read()
                                    if not data:
                                        raise RuntimeError("Empty segment")
                                seg_tmp = temp_dir / f"seg_{idx:06d}.part"
                                seg_tmp.write_bytes(data)
                                os.replace(seg_tmp, seg_file)
                                now = time.monotonic()
                                async with lock:
                                    task.segments_done += 1
                                    task.bytes_downloaded += len(data)
                                    task.progress = (task.segments_done / task.segments_total) * 95.0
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
                coros = [download_segment(i, u) for i, u in enumerate(segments)]
                await asyncio.gather(*coros)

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
                await self._remux_to_mp4(merged_ts, output_path)
            else:
                shutil.move(str(merged_ts), str(output_path))

            self._cleanup_temp(task)
            task.progress = 100.0
            task.status = "completed"
            task.finished_at = int(time.time())
            if output_path.exists():
                task.bytes_downloaded = output_path.stat().st_size
            self._persist()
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

    async def _remux_to_mp4(self, merged_ts: Path, output_mp4: Path):
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        cmds = [
            [
                self._ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(merged_ts),
                "-c",
                "copy",
                "-bsf:a",
                "aac_adtstoasc",
                "-movflags",
                "+faststart",
                str(output_mp4),
            ],
            [
                self._ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(merged_ts),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(output_mp4),
            ],
        ]
        last_err = ""
        for cmd in cmds:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
            )
            _, stderr = await proc.communicate()
            if proc.returncode == 0 and output_mp4.exists() and output_mp4.stat().st_size > 0:
                return
            last_err = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Ошибка конвертации FFmpeg: {last_err or 'код возврата != 0'}")

    @staticmethod
    def open_file(path: str) -> bool:
        if not path or not os.path.exists(path):
            return False
        if sys.platform == "win32":
            os.startfile(path)
            return True
        return False

    @staticmethod
    def open_folder(path: str) -> bool:
        if not path:
            return False
        if os.path.isfile(path):
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
                return True
        elif os.path.isdir(path):
            if sys.platform == "win32":
                os.startfile(path)
                return True
        return False
