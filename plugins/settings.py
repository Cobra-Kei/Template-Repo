from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup

from database.db import db
from config import ADMINS


def normalize_quality(value: str, default: str = "720p") -> str:
    value = (value or default).lower().strip()
    return {"2k": "1440p", "4k": "2160p"}.get(value, value)

@Client.on_message(filters.photo & filters.private)
async def set_thumb(client: Client, message: Message):
    uid = message.from_user.id
    file_id = message.photo.file_id
    wait = await message.reply("<b><i>Processing..</b></i>")
    await db.set_data(db.us, uid, 'thumb', file_id)
    await wait.edit("<b>Thumbnail has been added sucessfully!</b>")

@Client.on_message(filters.private & filters.command(['view_thumb', 'viewthumb']))
async def viewthumb(client: Client, message: Message):   
    uid = message.from_user.id 
    thumb = await db.get_data(db.us, uid, 'thumb')
    if thumb:
       await client.send_photo(chat_id=message.chat.id, photo=thumb)
    else:
        await message.reply_text("**You Don't Have Any Thumbnail ❌**")

@Client.on_message(filters.command(["qual", "quality", "q"]))
async def set_qual(client: Client, message: Message):
    uid = message.from_user.id
    wait = await message.reply("<b><i>Processing...</i></b>")
    if not uid in ADMINS:
        return await wait.edit("You are not an admin!")

    valid = ["240p", "360p", "480p", "720p", "1080p", "1440p", "2160p", "2k", "4k"]
    parts = message.text.split(maxsplit=1)

    if len(parts) < 2:
        return await wait.edit("<b><i>Please provide a quality. Choose from: 240p, 360p, 480p, 720p, 1080p, 1440p/2k, 2160p/4k</i></b>")

    qual = normalize_quality(parts[1].strip().lower())
    

    if qual not in valid:
        return await wait.edit("<b><i>Invalid Quality! Choose from: 240p, 360p, 480p, 720p, 1080p, 1440p/2k, 2160p/4k</i></b>")
    
    await db.set_data(db.us, 1230, 'qual', qual)
    await wait.edit(f"<b><i>Successfully set quality to {qual}</i></b>")

@Client.on_message(filters.command(["wm", "watermaker", "water", "mark"]))
async def set_watermark(client: Client, message: Message):
    uid = message.from_user.id
    wait = await message.reply("<b><i>Processing...</i></b>")
    if not uid in ADMINS:
        return await wait.edit("You are not an admin!")

    parts = message.text.split(maxsplit=1)

    if len(parts) < 2:
        return await wait.edit("<b><i>Please provide a watermark text after the command.</i></b>")

    watermark = parts[1].strip()

    await db.set_data(db.us, 1230, 'watermark', watermark)
    await wait.edit(f"<b><i>Successfully set watermark to:</i></b>\n<code>{watermark}</code>")

@Client.on_message(filters.command(["pos", "position", "p"]))
async def set_position(client: Client, message: Message):
    uid = message.from_user.id
    wait = await message.reply("<b><i>Processing...</i></b>")
    if not uid in ADMINS:
        return await wait.edit("You are not an admin!")

    valid = ["top-right", "top-left", "bottom-right", "bottom-left"]
    parts = message.text.split(maxsplit=1)

    if len(parts) < 2:
        return await wait.edit(
            "<b><i>Please provide a position. Choose from: top-right, top-left, bottom-right, bottom-left</i></b>"
        )

    pos = parts[1].strip().lower()

    if pos not in valid:
        return await wait.edit(
            "<b><i>Invalid position! Choose from: top-right, top-left, bottom-right, bottom-left</i></b>"
        )
    
    await db.set_data(db.us, 1230, 'position', pos)
    await wait.edit(f"<b><i>Successfully set position to {pos}</i></b>")

@Client.on_message(filters.command(["f", "format", "setformat"]))
async def set_format(client: Client, message: Message):
    wait = await message.reply("<b><i>Processing...</i></b>")

    parts = message.text.split(maxsplit=1)

    if len(parts) < 2:
        return await wait.edit(
            "<b><i>Please provide a rename format after the command.</i></b>\n"
            "Example: <code>S{season}E{episode}-{quality}</code>"
        )

    rename_format = parts[1].strip()
    uid = message.from_user.id

    await db.set_data(db.us, uid, 'format', rename_format)
    await wait.edit(
        f"<b><i>Successfully set rename format to:</i></b>\n<code>{rename_format}</code>"
    )

@Client.on_message(filters.command(["m", "meta", "metadata"]))
async def set_metadata(client: Client, message: Message):
    wait = await message.reply("<b><i>Processing...</i></b>")

    # Split command and arguments
    parts = message.text.split(maxsplit=1)

    if len(parts) < 2:
        return await wait.edit(
            "<b><i>Please provide a metadata format after the command.</i></b>\n\n"
        )

    metadata_format = parts[1].strip()
    uid = message.from_user.id

    # Save to DB under 'metadata'
    await db.set_data(db.us, uid, "metadata", metadata_format)

    await wait.edit(
        "<b><i>Successfully set metadata format to:</i></b>\n"
        f"<code>{metadata_format}</code>"

    )

#Repo Developed by @aakash1230 on Telegram
#Dm to create custom powerfull repos
#Dm to Develop good repos in cheap price
#Owner of @Anime_Warior


