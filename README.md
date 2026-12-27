# MR Compress Bot — Render Ready Fixed Version

This ZIP is rebuilt for Render Docker deployment and includes the same default config values that existed in your uploaded repo. Environment variables still override those defaults.

## What was fixed

- Fixed FFmpeg encoding freeze/stuck around 60% by draining FFmpeg stderr while progress is read.
- Added Render `render.yaml` blueprint with filled variables.
- Added Dockerfile packages needed for FFmpeg, watermark text, and fonts.
- Fixed `PORT` handling for Render web service health checks.
- Fixed `ALLOWED_GROUPS` parsing from env/config.
- Added quality aliases: `360p`, `1440p`, `2k`, and `4k`.
- Added reply quality commands: reply to a Telegram video/document with `/720p`, `/1080p`, `/2k`, `/4k`, etc.
- Added subtitle mapping: `-map 0:s?` and copy subtitles to MKV when present.
- Added better FFmpeg error output if compression fails.
- Fixed database helper bug in `full_userbase()`.
- Removed hidden extra admin ID from database admin listing.

## Deploy on Render

1. Upload this repo to GitHub.
2. Render → New → Web Service → connect GitHub repo.
3. Environment: Docker.
4. Plan: use your Pro/Plus/Max plan.
5. Render will read `render.yaml` if you use Blueprint, or you can manually add env vars.

## Important env vars already filled

- `API_HASH`
- `APP_ID`
- `BOT_TOKEN`
- `OWNER_ID`
- `ADMINS`
- `ALLOWED_GROUPS`
- `DB_URI`
- `DB_NAME`
- `BOT_WORKERS`
- `PORT`

## Usage

Send a video/document in your allowed group and the bot will encode using saved quality.

Admin commands:

```text
/quality 720p
/quality 1080p
/quality 2k
/quality 4k
/wm Your Watermark Text
/pos top-left
/format S{season}E{episode}-{quality}
/meta Encoded By YourName
```

Reply quality command:

```text
Reply to video/file: /1080p
Reply to video/file: /4k
```

YouTube:

```text
/720p https://youtu.be/VIDEO_ID
/4k https://youtube.com/watch?v=VIDEO_ID
```

## Notes

- 4K encoding is CPU-heavy. It can take long even on paid Render plans.
- If output is above Telegram bot upload limit, add `USER_SESSION` from a Premium user account.
- The bot stores temporary encode files only during the job.


## Subtitle crash fix

This build keeps video and all audio tracks, but drops subtitle/data streams by default.
This prevents FFmpeg errors such as `Subtitle codec 94213 is not supported` and `Could not write header`.

Set `PRESERVE_SUBTITLES=true` only for files whose subtitle streams are compatible with MKV copy.
For maximum reliability on Render, keep it `false`.

## Render 4K stability notes

- Recommended Render compute plan for this deployment: `12c-24g`.
- The Blueprint mounts a 10 GB persistent disk at `/app/storage` and uses `/app/storage/jobs` for active download/encode/upload work.
- Keep at least 512 MB free (`MIN_FREE_DISK_MB`) so FFmpeg exits cleanly instead of exhausting the filesystem.
- Auto-deploy is disabled so a Git push does not terminate an active long encode. Deploy manually when the queue is idle.
- `maxShutdownDelaySeconds` is set to 300 seconds, Render's normal Blueprint maximum.
- Queue state is persisted in MongoDB. If the service restarts, the active task becomes `interrupted` and the oldest still-queued task starts next.
- Completed or failed job media is removed before the 5-second cooldown.
- Outputs at or above `SPLIT_THRESHOLD_BYTES` are split into two playable MKV parts before upload when possible.
