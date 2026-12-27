from aiohttp import web
from plugins import web_server
import pyromod.listen
import asyncio
from datetime import datetime, timedelta
from pyrogram import Client
from pyrogram.types import BotCommand
from pyrogram.enums import ParseMode
import sys
import shutil
import gc
from datetime import datetime
from config import (
    API_HASH,
    APP_ID,
    LOGGER,
    BOT_TOKEN,
    TG_BOT_WORKERS,
    PORT,
    OWNER_ID,
    USER_SESSION,
    LARGE_UPLOAD_THRESHOLD,
    WORK_DIR,
    TASK_COOLDOWN_SECONDS,
    MIN_FREE_DISK_MB,
    SPLIT_THRESHOLD_BYTES,
)
import pyrogram.utils
import tempfile, os, re
from pathlib import Path

from plugins.t import (
    processing_lock, job_queue, progress_callback, VideoCompressor,
    download_youtube_video, download_thumb_if_available
)
from database.db import db

pyrogram.utils.MIN_CHANNEL_ID = -1009999999999
channel_links = {}


class Bot(Client):
    def __init__(self):
        super().__init__(
            name="Bot",
            api_hash=API_HASH,
            api_id=APP_ID,
            plugins={"root": "plugins"},
            workers=TG_BOT_WORKERS,
            bot_token=BOT_TOKEN
        )
        self.LOGGER = LOGGER
        self.user_client = None
        self.active_task_id = None

    async def start(self):
        await super().start()
        usr_bot_me = await self.get_me()
        self.uptime = datetime.now()

        self.set_parse_mode(ParseMode.HTML)
        self.username = usr_bot_me.username
        self.LOGGER(__name__).info(f"Bot Running as @{self.username}")

        # Optional user session uploader for large files.
        # Add USER_SESSION in Heroku Config Vars. Use a Premium account for 4GB uploads.
        if USER_SESSION:
            try:
                self.user_client = Client(
                    name="UserSessionUploader",
                    api_id=APP_ID,
                    api_hash=API_HASH,
                    session_string=USER_SESSION,
                    in_memory=True,
                    no_updates=True,
                )
                await self.user_client.start()
                user_me = await self.user_client.get_me()
                self.LOGGER(__name__).info(
                    f"User session uploader logged in as {user_me.first_name} | ID: {user_me.id}"
                )
            except Exception as e:
                self.user_client = None
                self.LOGGER(__name__).exception(f"USER_SESSION failed to start: {e}")

        # Start web server
        app = web.AppRunner(await web_server())
        await app.setup()
        await web.TCPSite(app, "0.0.0.0", PORT).start()

        # Use a dedicated workspace. On Render, mount the persistent disk at
        # /app/storage or point WORK_DIR at the actual disk mount.
        Path(WORK_DIR).mkdir(parents=True, exist_ok=True)
        self._cleanup_orphan_workdirs()
        disk = shutil.disk_usage(WORK_DIR)
        self.LOGGER(__name__).info(
            f"Runtime PID={os.getpid()} | WORK_DIR={WORK_DIR} | "
            f"disk free={disk.free / 1024**3:.2f} GB / total={disk.total / 1024**3:.2f} GB"
        )

        # Recover queued jobs after a restart. Any previously active job is
        # marked interrupted and deliberately skipped, per the requested flow.
        recovered = await db.recover_jobs_after_restart()
        for task_id in recovered:
            await job_queue.put(task_id)
        if recovered:
            self.LOGGER(__name__).info(f"Recovered {len(recovered)} queued task(s) from MongoDB")

        # Start the single background encoder worker.
        asyncio.create_task(self.worker())

    def _cleanup_orphan_workdirs(self):
        root = Path(WORK_DIR)
        if not root.exists():
            return
        for item in root.iterdir():
            if item.is_dir() and item.name.startswith("job-"):
                try:
                    shutil.rmtree(item, ignore_errors=True)
                except Exception as e:
                    self.LOGGER(__name__).warning(f"Could not clean orphan workdir {item}: {e}")

    def _check_disk_space(self, required_bytes: int = 0):
        Path(WORK_DIR).mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(WORK_DIR)
        reserve = MIN_FREE_DISK_MB * 1024 * 1024
        if usage.free < reserve + max(0, required_bytes):
            raise RuntimeError(
                f"Not enough free work-disk space. Free: {usage.free / 1024**3:.2f} GB; "
                f"required headroom: {(reserve + max(0, required_bytes)) / 1024**3:.2f} GB."
            )

    def final_rename(self, output_path: str, desired_name: str) -> str:
        # Use output filename if no custom name is available
        if not desired_name:
            desired_name = os.path.basename(output_path)

        # Remove dangerous characters
        desired_name = re.sub(r'[<>:"/\\|?*]', '', desired_name).strip()

        # Replace + and _ with spaces
        desired_name = desired_name.replace("+", " ").replace("_", " ")

        # Collapse multiple spaces into single
        desired_name = re.sub(r'\s+', ' ', desired_name)

        # Ensure file extension exists
        if not os.path.splitext(desired_name)[1]:
            ext = os.path.splitext(output_path)[1]  # use original extension
            desired_name = f"{desired_name}{ext}"

        final_path = os.path.join(os.path.dirname(output_path), desired_name)
        if os.path.abspath(output_path) != os.path.abspath(final_path):
            shutil.move(output_path, final_path)
        return final_path

    async def _safe_edit(self, message, text: str):
        try:
            await message.edit_text(text)
        except Exception:
            pass

    async def _probe_duration(self, path: str) -> float:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"Could not read output duration: {err.decode(errors='ignore')[-500:]}")
        return max(float(out.decode().strip() or 0), 0.1)

    async def _balanced_split_time(self, path: str) -> float:
        """Pick a keyframe that keeps both remuxed parts safely below the upload limit."""
        total_size = os.path.getsize(path)
        target_pos = total_size / 2.0
        # Leave room for Matroska headers/cues added while remuxing each part.
        margin = 32 * 1024 * 1024
        safe_part_bytes = max(1, SPLIT_THRESHOLD_BYTES - margin)
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "packet=pts_time,pos,flags", "-of", "json", path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await proc.communicate()
        if proc.returncode == 0:
            try:
                import json
                packets = json.loads(out.decode(errors="ignore")).get("packets", [])
                safe_candidates = []
                fallback_candidates = []
                for pkt in packets:
                    flags = str(pkt.get("flags", ""))
                    if "K" not in flags:
                        continue
                    try:
                        pos = int(pkt.get("pos"))
                        pts = float(pkt.get("pts_time"))
                    except (TypeError, ValueError):
                        continue
                    if pts <= 0:
                        continue
                    item = (abs(pos - target_pos), pts)
                    fallback_candidates.append(item)
                    if pos <= safe_part_bytes and (total_size - pos) <= safe_part_bytes:
                        safe_candidates.append(item)
                candidates = safe_candidates or fallback_candidates
                if candidates:
                    candidates.sort(key=lambda item: item[0])
                    return candidates[0][1]
            except Exception:
                pass
        return (await self._probe_duration(path)) / 2.0

    async def _make_playable_part(self, source: str, dest: str, start: float, duration: float | None):
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", source]
        # Output-side seeking makes stream-copy splitting start at the forced
        # midpoint keyframe instead of seeking back to an earlier GOP.
        if start > 0:
            cmd += ["-ss", f"{start:.3f}"]
        if duration is not None:
            cmd += ["-t", f"{duration:.3f}"]
        cmd += [
            "-map", "0:v?", "-map", "0:a?", "-map", "0:s?",
            "-c", "copy", "-avoid_negative_ts", "make_zero", dest
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        _, err = await proc.communicate()
        if proc.returncode != 0 or not os.path.exists(dest) or os.path.getsize(dest) == 0:
            raise RuntimeError(f"Could not split encoded file: {err.decode(errors='ignore')[-900:]}")

    async def _upload_split_output(self, source_message, progress_message, output: str, thumb: str | None):
        total_size = os.path.getsize(output)
        max_two_part_size = SPLIT_THRESHOLD_BYTES * 2
        if total_size > max_two_part_size:
            raise RuntimeError(
                f"Encoded output is {total_size / 1024**3:.2f} GB, which is too large for exactly "
                f"two parts below the configured Telegram part limit. Increase disk/part strategy."
            )

        duration = await self._probe_duration(output)
        split_at = await self._balanced_split_time(output)
        # Keep the split away from pathological endpoints.
        if split_at <= 1 or split_at >= duration - 1:
            split_at = duration / 2.0
        path = Path(output)
        suffix = path.suffix or ".mkv"
        part_specs = [
            (1, 0.0, split_at),
            (2, split_at, None),
        ]

        for idx, start, length in part_specs:
            part_path = str(path.with_name(f"{path.stem}.Part-{idx}{suffix}"))
            self._check_disk_space()
            await self._safe_edit(progress_message, f"✂️ Preparing Part {idx}/2...")
            await self._make_playable_part(output, part_path, start, length)

            part_size = os.path.getsize(part_path)
            if part_size >= SPLIT_THRESHOLD_BYTES:
                try:
                    os.remove(part_path)
                except OSError:
                    pass
                raise RuntimeError(
                    f"Part {idx} is still too large ({part_size / 1024**3:.2f} GB). "
                    "This source has uneven bitrate; use a larger-number split strategy."
                )

            caption = f"<b><i>{os.path.basename(part_path)}</i></b>\nPart {idx}/2"
            await self._send_output_document(
                source_message=source_message,
                progress_message=progress_message,
                output=part_path,
                caption=caption,
                thumb=thumb,
                allow_split=False,
            )
            try:
                os.remove(part_path)
            except OSError:
                pass

    async def _send_output_document(self, source_message, progress_message, output: str, caption: str, thumb: str | None, allow_split: bool = True):
        size = os.path.getsize(output)

        # User requested any output above ~2 GB to be sent as two playable parts
        # instead of relying on a 4 GB user-session upload.
        if allow_split and size >= SPLIT_THRESHOLD_BYTES:
            await self._upload_split_output(source_message, progress_message, output, thumb)
            return

        use_user_session = bool(self.user_client and size >= LARGE_UPLOAD_THRESHOLD)

        if size >= LARGE_UPLOAD_THRESHOLD and not self.user_client:
            raise RuntimeError(
                "Output is larger than bot upload threshold. Add USER_SESSION config var for large uploads."
            )

        await self._safe_edit(
            progress_message,
            "📤 Uploading with USER_SESSION..." if use_user_session else "📤 Uploading file..."
        )

        if use_user_session:
            # The user account must be a member of the target group/channel.
            await self.user_client.send_document(
                chat_id=source_message.chat.id,
                document=output,
                caption=caption,
                thumb=thumb,
                reply_to_message_id=source_message.id,
                progress=progress_callback,
                progress_args=(progress_message, "Uploading")
            )
        else:
            await source_message.reply_document(
                output,
                caption=caption,
                thumb=thumb,
                progress=progress_callback,
                progress_args=(progress_message, "Uploading")
            )

    async def worker(self):
        while True:
            task_id = await job_queue.get()
            self.active_task_id = task_id
            message = None
            user_msg = None
            try:
                task = await db.get_job(task_id)
                if not task or task.get("status") != "queued":
                    continue

                message = await self.get_messages(task["source_chat_id"], task["source_message_id"])
                user_msg = await self.get_messages(task["source_chat_id"], task["status_message_id"])

                if not message or getattr(message, "empty", False):
                    raise RuntimeError("Original source message is no longer available.")
                if not user_msg or getattr(user_msg, "empty", False):
                    user_msg = await message.reply_text("⏳ Recovered queued task. Preparing...")

                parsed = dict(task.get("parsed") or {})

                async with processing_lock:
                    await db.set_job_status(task_id, "processing")
                    self._check_disk_space()

                    with tempfile.TemporaryDirectory(
                        prefix=f"job-{task_id[:10]}-",
                        dir=WORK_DIR,
                    ) as tmpdir:
                        thumb = await download_thumb_if_available(
                            self, parsed.get("thumb_file_id"), tmpdir
                        )
                        source_type = parsed.get("source_type", "telegram")
                        resolution = parsed.get("resolution") or "720p"

                        await db.set_job_status(task_id, "downloading")
                        if source_type == "youtube":
                            await self._safe_edit(user_msg, "📥 Downloading YouTube video...")
                            input_path = await download_youtube_video(
                                parsed["url"],
                                tmpdir,
                                resolution,
                                user_msg
                            )
                            if not parsed.get("rename"):
                                parsed["rename"] = f"{Path(input_path).stem}_{resolution}.mkv"
                        else:
                            media = message.document or message.video
                            if not media:
                                raise RuntimeError("Source message no longer contains a video/document.")
                            input_size = getattr(media, "file_size", 0) or 0
                            self._check_disk_space(required_bytes=input_size)
                            use_user_download = bool(self.user_client and input_size >= LARGE_UPLOAD_THRESHOLD)

                            await self._safe_edit(
                                user_msg,
                                "📥 Downloading Telegram file with USER_SESSION..."
                                if use_user_download else
                                "📥 Downloading Telegram file..."
                            )

                            original_name = getattr(media, "file_name", None) or "input.mp4"
                            safe_input_name = re.sub(r'[<>:"/\\|?*]', "", original_name).strip() or "input.mp4"
                            input_path = os.path.join(tmpdir, safe_input_name)

                            if use_user_download:
                                user_copy = await self.user_client.get_messages(message.chat.id, message.id)
                                await user_copy.download(
                                    file_name=input_path,
                                    progress=progress_callback,
                                    progress_args=(user_msg, "Downloading")
                                )
                            else:
                                await message.download(
                                    file_name=input_path,
                                    progress=progress_callback,
                                    progress_args=(user_msg, "Downloading")
                                )

                        self._check_disk_space()
                        vc = VideoCompressor(input_path, tmpdir)
                        await self._safe_edit(user_msg, "⏳ Preparing encode...")

                        await db.set_job_status(task_id, "encoding")
                        output = await vc.compress(
                            resolution=resolution,
                            watermark_text=parsed.get("watermark"),
                            position=parsed.get("position") or "top-right",
                            rename_to=None,
                            metadata=parsed.get("metadata") or "MR Compress Bot",
                            progress_msg=user_msg
                        )

                        output = self.final_rename(output, parsed.get("rename"))
                        # Encoding is finished; release the large source before any
                        # split/upload stage to keep peak disk use lower on Render.
                        try:
                            if input_path and os.path.exists(input_path) and os.path.abspath(input_path) != os.path.abspath(output):
                                os.remove(input_path)
                        except OSError:
                            pass

                        caption = f"<b><i>{os.path.basename(output)}</i></b>"

                        await db.set_job_status(task_id, "uploading")
                        await self._send_output_document(
                            source_message=message,
                            progress_message=user_msg,
                            output=output,
                            caption=caption,
                            thumb=thumb
                        )
                        await self._safe_edit(user_msg, "✅ Task completed successfully.")
                        await db.set_job_status(task_id, "completed")

            except Exception as e:
                self.LOGGER(__name__).exception(f"Worker task {task_id} failed: {e}")
                try:
                    await db.set_job_status(task_id, "failed", error=str(e)[:1500])
                except Exception:
                    pass
                try:
                    if message:
                        await message.reply_text(f"❌ Error: {e}")
                except Exception:
                    pass
            finally:
                self.active_task_id = None
                job_queue.task_done()
                # FFmpeg has exited by this point; release Python references and let
                # the TemporaryDirectory remove all job media before the cooldown.
                gc.collect()
                if TASK_COOLDOWN_SECONDS > 0:
                    await asyncio.sleep(TASK_COOLDOWN_SECONDS)

    async def stop(self, *args):
        if self.active_task_id:
            try:
                await db.set_job_status(
                    self.active_task_id,
                    "interrupted",
                    error="Service shutdown while this task was active.",
                )
            except Exception:
                pass
            self.LOGGER(__name__).warning(
                f"Service stopping with active task {self.active_task_id}; task marked interrupted."
            )
        if self.user_client:
            try:
                await self.user_client.stop()
            except Exception:
                pass
        await super().stop()
        self.LOGGER(__name__).info("Bot Stopped...")

#Repo Developed by @aakash1230 on Telegram
#Dm to create custom powerfull repos
#Dm to Develop good repos in cheap price
#Owner of @Anime_Warior
