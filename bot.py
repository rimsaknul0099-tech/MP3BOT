
"""Telegram bot: ទម្លាក់ link YouTube -> ទទួលបាន MP3 128kbps"""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import asyncio

import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
from yt_dlp import YoutubeDL
from dotenv import load_dotenv
load_dotenv(override=True)

BOT_TOKEN = os.getenv("BOT_TOKEN")
MAX_SIZE = 50 * 1024 * 1024        # Telegram bot ផ្ញើ file បានត្រឹម 50MB
MAX_DURATION = 50 * 60             # 50 នាទី (128kbps ≈ 1MB/នាទី)
download_slots = asyncio.Semaphore(3)  # ទាញយកព្រមគ្នាបានអតិបរមា 3

YOUTUBE_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.|music\.)?"
    r"(?:youtube\.com/(?:watch\?(?:\S*?&)?v=|shorts/|live/)|youtu\.be/)"
    r"([\w-]{11})"
)

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # កុំឲ្យ token ចេញក្នុង log
log = logging.getLogger("ytmp3")


class UserError(Exception):
    """បញ្ហាដែលត្រូវប្រាប់អ្នកប្រើ"""


def safe_filename(title: str, max_bytes: int = 180) -> str:
    """លុបតួអក្សរហាមឃាត់ ហើយកាត់ឈ្មោះវែងពេក (រក្សាអក្សរខ្មែរ)"""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", title).strip(" .")
    name = name.encode("utf-8")[:max_bytes].decode("utf-8", "ignore").strip()
    return name or "audio"


def download_mp3(url: str, folder: str):
    opts = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"},
            {"key": "FFmpegMetadata"},
        ],
    }
    secret = "/etc/secrets/cookies.txt"
    if os.path.exists(secret):
        opts["cookiefile"] = shutil.copy(secret, folder)
    
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("is_live"):
            raise UserError("មិនអាចទាញយកវីដេអូកំពុង Live បានទេ។")
        if (info.get("duration") or 0) > MAX_DURATION:
            raise UserError("វីដេអូវែងពេក (អតិបរមា 50 នាទី)។")
        info = ydl.extract_info(url, download=True)

    mp3 = Path(folder) / f"{info['id']}.mp3"
    if not mp3.exists():
        raise UserError("បំប្លែងជា MP3 មិនបានសម្រេច។")
    if mp3.stat().st_size > MAX_SIZE:
        raise UserError("File ធំជាង 50MB មិនអាចផ្ញើតាម Telegram បានទេ។")
    return mp3, info


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("👋 សួស្តី! ទម្លាក់ link YouTube មក ខ្ញុំនឹងផ្ញើ MP3 128kbps ជូន។")


async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    match = YOUTUBE_RE.search(message.text or message.caption or "")
    if not match:
        if message.chat.type == "private":
            await message.reply_text("សូមផ្ញើ link YouTube ។")
        return

    url = f"https://www.youtube.com/watch?v={match.group(1)}"
    status = await message.reply_text("⏳ កំពុងទាញយក...")
    try:
        async with download_slots:
            with tempfile.TemporaryDirectory() as folder:  # លុបដោយស្វ័យប្រវត្តិ
                mp3, info = await asyncio.to_thread(download_mp3, url, folder)
                title = info.get("title") or info["id"]
                await status.edit_text("📤 កំពុងផ្ញើ...")
                with mp3.open("rb") as audio:
                    await message.reply_audio(
                        audio=audio,
                        filename=f"{safe_filename(title)}.mp3",
                        title=title,
                        performer=info.get("uploader"),
                        duration=int(info.get("duration") or 0),
                        caption=f"🎵 {title}"[:1024],
                    )
        await status.delete()
    except UserError as e:
        await status.edit_text(f"❌ {e}")
    except Exception:
        log.exception("Failed: %s", url)
        await status.edit_text("❌ មានបញ្ហា មិនអាចទាញយកបានទេ។ សូមសាកល្បងម្តងទៀត។")

class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

def run_web():
    port = int(os.getenv("PORT", "10000"))
    HTTPServer(("0.0.0.0", port), Health).serve_forever()

def main():
    if not BOT_TOKEN:
        raise SystemExit("សូមកំណត់ BOT_TOKEN ជាមុនសិន")
    if not shutil.which("ffmpeg"):
        raise SystemExit("រកមិនឃើញ FFmpeg សូមតំឡើងវាសិន")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .concurrent_updates(True)
        .read_timeout(60)
        .write_timeout(60)
        .media_write_timeout(300)
        .build()
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, handle_link))
    log.info("Bot កំពុងដំណើរការ...")
    threading.Thread(target=run_web, daemon=True).start()
    app.run_polling()    


if __name__ == "__main__":
    main()
