import subprocess
import json
from pathlib import Path
import os
import uuid
import time
import asyncio
import re
import shutil
from typing import Optional, Dict, Any
from plugins.episode_parser import read_season_episode

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message
from pyrogram.enums import ChatType

from database.db import db

from config import ALLOWED_GROUPS, ADMINS, PRESERVE_SUBTITLES, MIN_FREE_DISK_MB

# ---------------- GLOBAL QUEUE ---------------- #
job_queue = asyncio.Queue()
processing_lock = asyncio.Lock()


YOUTUBE_URL_RE = re.compile(
    r'https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/[^\s<>"\']+',
    re.IGNORECASE,
)
QUALITY_RE = re.compile(r"\b(240p|360p|480p|720p|1080p|1440p|2160p|2k|4k)\b", re.IGNORECASE)


def extract_youtube_url(text: str | None) -> Optional[str]:
    match = YOUTUBE_URL_RE.search(text or "")
    return match.group(0) if match else None


def normalize_quality(value: Optional[str], default: str = "720p") -> str:
    value = (value or default).lower().strip()
    aliases = {"2k": "1440p", "4k": "2160p"}
    return aliases.get(value, value)


def extract_quality_from_text(text: str | None, default: Optional[str] = None) -> Optional[str]:
    match = QUALITY_RE.search(text or "")
    return normalize_quality(match.group(1), default or "720p") if match else default


async def download_youtube_video(url: str, temp_dir: str, resolution: str, progress_msg: Optional[Message] = None) -> str:
    """Download a YouTube URL with yt-dlp and return the downloaded media path."""
    height = int((resolution or "720p").replace("p", ""))
    output_template = os.path.join(temp_dir, "youtube_%(title).120s_%(id)s.%(ext)s")

    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--newline",
        "--no-warnings",
        "--merge-output-format", "mkv",
        "--embed-metadata",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs", "all",
        "--embed-subs",
        "-f", f"bv*[height<={height}]+ba/b[height<={height}]/best",
        "-o", output_template,
        url,
    ]

    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    last_update = 0
    output_lines = []
    async for raw_line in process.stdout:
        line = raw_line.decode(errors="ignore").strip()
        if line:
            output_lines.append(line)

        # Typical yt-dlp line: [download]  12.3% of ...
        percent_match = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
        if progress_msg and percent_match and time.time() - last_update >= 8:
            last_update = time.time()
            percent = float(percent_match.group(1))
            bar = "█" * int(percent / 5) + "─" * (20 - int(percent / 5))
            try:
                await progress_msg.edit_text(f"📥 Downloading YouTube...\n{bar} {percent:.1f}%")
            except Exception:
                pass

    await process.wait()
    if process.returncode != 0:
        tail = "\n".join(output_lines[-8:])
        raise RuntimeError(f"YouTube download failed. {tail[-700:]}")

    valid_suffixes = {".mkv", ".mp4", ".webm", ".m4v", ".mov"}
    candidates = [
        path for path in Path(temp_dir).iterdir()
        if path.is_file()
        and path.suffix.lower() in valid_suffixes
        and not path.name.endswith(".part")
    ]
    if not candidates:
        raise RuntimeError("YouTube download finished but no video file was found.")

    candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
    return str(candidates[0])

# ---------------- VIDEO COMPRESSOR ---------------- #
class VideoCompressor:
    VALID_RESOLUTIONS = {
        "240p": "-2:240",
        "360p": "-2:360",
        "480p": "-2:480",
        "720p": "-2:720",
        "1080p": "-2:1080",
        "1440p": "-2:1440",
        "2160p": "-2:2160",
        "2k": "-2:1440",
        "4k": "-2:2160",
    }

    WATERMARK_POSITIONS = {
        "top-right": "x=main_w-text_w-10:y=10",
        "top-left": "x=10:y=10",
        "bottom-right": "x=main_w-text_w-10:y=main_h-text_h-10",
        "bottom-left": "x=10:y=main_h-text_h-10"
    }

    def __init__(self, input_path: str, temp_dir: str):
        self.input_path = Path(input_path).absolute()
        self.temp_dir = Path(temp_dir).absolute()
        self.last_output_path: Optional[Path] = None

    async def compress(
        self, resolution: str = "720p", watermark_text: Optional[str] = None,
        position: str = "top-right", rename_to: Optional[str] = None,
        font_size: int = 15, font_color: str = "white",
        font_file: Optional[str] = None,
        progress_msg: Optional[Message] = None,
        metadata: str = "MR Compress Bot"
    ) -> str:

        resolution = normalize_quality(resolution, "720p")
        if resolution not in self.VALID_RESOLUTIONS:
            raise ValueError(
                f"Invalid resolution '{resolution}'. Choose from: {', '.join(self.VALID_RESOLUTIONS)}"
            )

        metadata_info = await self.get_metadata()
        duration = max(float(metadata_info.get("duration_sec") or 1), 1.0)

        scale = self.VALID_RESOLUTIONS[resolution]
        safe_stem = safe_filename(self.input_path.stem) or "encoded"
        if rename_to:
            rename_to = safe_filename(rename_to) or f"{safe_stem}_{resolution}.mkv"
            if not rename_to.lower().endswith(".mkv"):
                rename_to += ".mkv"
            output_path = self.temp_dir / rename_to
        else:
            output_path = self.temp_dir / f"{safe_stem}_{resolution}.mkv"

        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i", str(self.input_path),
        ]

        # Watermark/scaling requires re-encoding. Keep audio/subtitles copied.
        if watermark_text:
            if position not in self.WATERMARK_POSITIONS:
                raise ValueError(f"Invalid position '{position}'.")
            escaped_text = watermark_text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            font_config = f":fontfile='{font_file}'" if font_file else ""
            drawtext_filter = (
                f"drawtext=text='{escaped_text}'{font_config}:fontcolor={font_color}:fontsize={font_size}:"
                f"{self.WATERMARK_POSITIONS[position]}:font='DejaVu Sans Bold'"
            )
            filter_chain = f"scale={scale},{drawtext_filter}"
        else:
            filter_chain = f"scale={scale}"

        cmd.extend([
            "-vf", filter_chain,
            "-c:v", "libx264",
            "-crf", "28",
            "-preset", "veryfast",
            "-threads", "6",
            # Add a keyframe at the exact midpoint so outputs over 2 GB can be
            # remuxed into two playable parts without re-encoding them.
            "-force_key_frames", f"{duration / 2.0:.3f}",
            "-max_muxing_queue_size", "9999",
        ])

        # Map one video stream and all audio streams.
        # By default subtitles/data streams are dropped because many Telegram/anime files
        # contain image/unknown subtitle codecs that FFmpeg cannot mux into MKV by copy.
        # That caused errors like: "Subtitle codec 94213 is not supported".
        cmd.extend([
            "-metadata", f"title=Encoded By {metadata}",
            "-metadata", f"author={metadata}",
            "-metadata:s:v", f"title=Encoded By {metadata}",
            "-metadata:s:a", f"title=By {metadata}",
            "-map", "0:v:0",
            "-map", "0:a?",
            "-c:a", "copy",
            "-dn",
        ])

        if PRESERVE_SUBTITLES:
            # Optional only. Some subtitle codecs still cannot be copied into MKV.
            cmd.extend([
                "-map", "0:s?",
                "-c:s", "copy",
                "-metadata:s:s", f"title=By {metadata}",
            ])
        else:
            cmd.extend(["-sn"])

        cmd.extend([
            "-progress", "pipe:1",
            "-stats_period", "5",
            str(output_path),
        ])

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        # Critical Render fix: drain stderr while ffmpeg runs.
        # If stderr is not drained, the pipe can fill and ffmpeg blocks mid-encode.
        stderr_tail = bytearray()

        async def _drain_stderr():
            assert process.stderr is not None
            while True:
                chunk = await process.stderr.read(4096)
                if not chunk:
                    break
                stderr_tail.extend(chunk)
                if len(stderr_tail) > 65536:
                    del stderr_tail[:-65536]

        stderr_task = asyncio.create_task(_drain_stderr())

        start_time = time.time()
        last_update = 0
        last_progress = 0.0

        assert process.stdout is not None
        async for raw_line in process.stdout:
            line = raw_line.decode(errors="ignore").strip()
            key, _, val = line.partition("=")
            if key not in {"out_time_ms", "out_time_us"}:
                continue
            if not val.isdigit():
                continue

            elapsed_us = int(val)
            progress = min(99.9, max(last_progress, (elapsed_us / (duration * 1_000_000)) * 100))
            last_progress = progress

            # Keep reserve space so a growing 4K output fails cleanly instead of
            # exhausting the filesystem and destabilizing the service.
            free_bytes = shutil.disk_usage(self.temp_dir).free
            reserve_bytes = MIN_FREE_DISK_MB * 1024 * 1024
            if free_bytes < reserve_bytes:
                process.terminate()
                await process.wait()
                await stderr_task
                raise RuntimeError(
                    f"Encoding stopped safely because work-disk free space fell below "
                    f"{MIN_FREE_DISK_MB} MB. Increase the Render disk size."
                )

            if progress_msg and (time.time() - last_update >= 10):
                last_update = time.time()
                bar = self._progress_bar(progress)
                elapsed = int(time.time() - start_time)
                text = f"🎞 Encoding...\n{bar} {progress:.1f}%\n⏱ Elapsed: {elapsed}s"
                try:
                    await progress_msg.edit_text(text)
                except Exception:
                    pass

        return_code = await process.wait()
        await stderr_task
        stderr = stderr_tail.decode(errors="ignore")

        if return_code != 0:
            tail = stderr[-1600:] if stderr else "No ffmpeg error output captured."
            raise RuntimeError(f"Compression failed. FFmpeg exit code {return_code}. {tail}")

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("Compression failed: output file was not created.")

        if progress_msg:
            try:
                await progress_msg.edit_text(f"🎞 Encoding...\n{self._progress_bar(100)} 100.0%")
            except Exception:
                pass

        self.last_output_path = output_path
        return str(output_path)

    def _progress_bar(self, percent: float, length: int = 20) -> str:
        filled = int(length * percent / 100)
        return "█" * filled + "─" * (length - filled)

    async def get_metadata(self) -> Dict[str, Any]:
        cmd = [
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_format", "-show_streams", str(self.input_path)
        ]
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await process.communicate()
        data = json.loads(stdout.decode())

        format_info = data.get("format", {})
        video_stream = next(
            (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
            {}
        )

        return {
            "duration_sec": float(format_info.get("duration", 0)),
            "width": video_stream.get("width"),
            "height": video_stream.get("height"),
        }



# ---------------- JOB HANDLER ---------------- #


# Store last update times (per message ID)
last_update_time = {}

async def progress_callback(current, total, message: Message, status: str):
    now = time.time()
    msg_id = message.id  # unique identifier

    # Only update if 10 seconds have passed since last update
    if msg_id not in last_update_time or now - last_update_time[msg_id] >= 10:
        last_update_time[msg_id] = now  # update timestamp

        percent = current * 100 / total
        bar = "█" * int(percent / 5) + "─" * (20 - int(percent / 5))
        text = (
            f"{status}...\n"
            f"{bar} {percent:.1f}%\n"
            f"{current/1024/1024:.1f}MB / {total/1024/1024:.1f}MB"
        )
        try:
            await message.edit_text(text)
        except Exception:
            pass

async def extract_metadata(file_name):
    """Extract independent season/episode tags for the configured rename format."""
    return read_season_episode(file_name)


def safe_filename(filename: str) -> str:
    # Allow letters, numbers, spaces, common symbols, and currency symbols (£, €, ₹)
    filename = re.sub(r'[^\w\s\-\[\]\(\)\.@£€₹]', '', filename)
    # Collapse multiple spaces into one
    filename = re.sub(r'\s+', ' ', filename).strip()
    return filename

async def enqueue_persistent_job(source_message: Message, status_message: Message, parsed: dict) -> str:
    """Persist first, then enqueue the job ID in memory. MongoDB survives Render restarts."""
    job_id = uuid.uuid4().hex
    await db.create_job(
        job_id,
        source_chat_id=source_message.chat.id,
        source_message_id=source_message.id,
        status_message_id=status_message.id,
        parsed=parsed,
    )
    await job_queue.put(job_id)
    return job_id


# ---------------- BOT EVENTS ---------------- #

async def ensure_user_defaults(uid: int):
    if not await db.if_exist(db.us, uid):
        await db.add_user(uid)
    if not await db.if_exist(db.us, 1230):
        await db.add_user(1230)


async def check_access(message: Message) -> bool:
    uid = message.from_user.id
    chat_id = message.chat.id

    if message.chat.type == ChatType.PRIVATE:
        if uid not in ADMINS:
            await message.reply_text("❌ You are not authorized to use me in private. Please use me in the group.")
            return False
    else:
        if ALLOWED_GROUPS and chat_id not in ALLOWED_GROUPS:
            await message.reply_text("❌ This group is not authorized to use me.")
            return False
    return True


async def build_parsed_settings(uid: int, file_name: str, quality_override: Optional[str] = None) -> dict:
    await ensure_user_defaults(uid)

    thumb = await db.get_data(db.us, uid, 'thumb')
    quality = normalize_quality(quality_override or await db.get_data(db.us, 1230, 'qual') or "720p")
    watermark = await db.get_data(db.us, 1230, 'watermark')
    rename_string = await db.get_data(db.us, uid, 'format')
    metadata = await db.get_data(db.us, uid, 'metadata')
    position = await db.get_data(db.us, 1230, 'position')
    season, episode = await extract_metadata(file_name)

    if rename_string:
        try:
            rename = safe_filename(rename_string.format(
                episode=episode or "00",
                season=season or "00",
                quality=quality,
                resolution=quality
            ))
        except Exception:
            rename = safe_filename(f"{Path(file_name).stem}_{quality}.mkv")
    else:
        rename = safe_filename(f"{Path(file_name).stem}_{quality}.mkv")

    if rename and not os.path.splitext(rename)[1]:
        rename += ".mkv"

    return {
        "resolution": quality,
        "rename": rename,
        "thumb_file_id": thumb,
        "watermark": watermark,
        "position": position,
        "metadata": metadata
    }


async def download_thumb_if_available(client: Client, file_id: Optional[str], temp_dir: Optional[str] = None) -> Optional[str]:
    if not file_id:
        return None
    try:
        if temp_dir:
            return await client.download_media(file_id, file_name=os.path.join(temp_dir, "thumb.jpg"))
        return await client.download_media(file_id)
    except Exception:
        return None


@Client.on_message(filters.text & (filters.regex(YOUTUBE_URL_RE) | filters.regex(r"(?i)^/(?:yt|youtube|ytdl|240p|360p|480p|720p|1080p|1440p|2160p|2k|4k)\b")))
async def handle_youtube_or_quality_reply(client: Client, message: Message):
    uid = message.from_user.id
    if not await check_access(message):
        return

    text = message.text or message.caption or ""
    url = extract_youtube_url(text)
    saved_quality = await db.get_data(db.us, 1230, 'qual') or "720p"
    quality_override = extract_quality_from_text(text, saved_quality)

    # Reply command support:
    # Reply /720p, /1080p, /2k, /4k etc. to a Telegram video/document to encode that file.
    replied = message.reply_to_message
    if not url and quality_override and replied and (replied.document or replied.video):
        if replied.document:
            file_name = replied.document.file_name or "video"
        else:
            file_name = replied.video.file_name or "video"

        parsed = await build_parsed_settings(uid, file_name, quality_override=quality_override)
        parsed["source_type"] = "telegram"
        user_msg = await message.reply_text(f"📌 {quality_override} job added to queue, please wait...")
        await enqueue_persistent_job(replied, user_msg, parsed)
        return

    if not url:
        return await message.reply_text(
            "Send a YouTube link like:\n"
            "<code>/720p https://youtu.be/VIDEO_ID</code>\n\n"
            "Or reply to a Telegram video/document with:\n"
            "<code>/720p</code>, <code>/1080p</code>, <code>/2k</code>, or <code>/4k</code>"
        )

    pseudo_name = f"YouTube_{quality_override}.mkv"

    parsed = await build_parsed_settings(uid, pseudo_name, quality_override=quality_override)
    parsed["source_type"] = "youtube"
    parsed["url"] = url
    user_msg = await message.reply_text(f"📌 YouTube {quality_override} job added to queue, please wait...")
    await enqueue_persistent_job(message, user_msg, parsed)

@Client.on_message(filters.video | filters.document)
async def handle_video(client: Client, message: Message):
    uid = message.from_user.id
    if not await check_access(message):
        return

    # Get file information
    if message.document:
        file_name = message.document.file_name or "video"
    elif message.video:
        file_name = message.video.file_name or "video"
    else:
        return await message.reply_text("Unsupported file type")

    parsed = await build_parsed_settings(uid, file_name)
    parsed["source_type"] = "telegram"
    user_msg = await message.reply_text("📌 Job added to queue, please wait...")
    await enqueue_persistent_job(message, user_msg, parsed)

@Client.on_message(filters.command("start"))
async def start(_, message: Message):
    if not await db.if_exist(db.us, message.from_user.id):
        await db.add_user(message.from_user.id)
    if not await db.if_exist(db.us, 1230):
        await db.add_user(1230)
    await message.reply_text("Send me a video to compress!")


#Repo Developed by @aakash1230 on Telegram
#Dm to create custom powerfull repos
#Dm to Develop good repos in cheap price
#Owner of @Anime_Warior












