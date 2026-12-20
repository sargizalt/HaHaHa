"""
Telegram MAX BASS bot: send a song (any audio/video format), get back 3 versions
with maximum, punchy bass: normal, sped up and slowed.

SETUP
  1. Install ffmpeg:  apt install -y ffmpeg
  2. pip install "python-telegram-bot>=20"
  3. export BOT_TOKEN=your_token_here     (the token goes in the export command, NOT in this file)
     (optional) export ALLOWED_USERS=12345,67890
  4. python bass_bot_max.py
"""
import asyncio
import os
import tempfile
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

TOKEN = os.environ["BOT_TOKEN"]
ALLOWED = {int(u) for u in os.environ.get("ALLOWED_USERS", "").split(",") if u.strip()}

# ---- MAX PUNCHY BASS CHAIN ----
# 1. volume       : big headroom drop so the heavy boosts below don't hard-clip
# 2. highpass     : cut inaudible sub-rumble (<25 Hz) that wastes headroom and muddies the mix
# 3. bass         : the maximum shelf boost (20 dB) from ~90 Hz down
# 4. equalizer 60 : extra sub-bass weight
# 5. equalizer 120: the "punch" region, kick drum thump
# 6. acompressor  : slow attack lets the kick's first hit through (punch) while taming the sustain
# 7. alimiter     : final safety so peaks never clip
BASS = (
    "volume=0.5,"
    "highpass=f=25,"
    "bass=g=20:f=80:w=0.7,"
    "equalizer=f=60:width_type=o:width=1.5:g=6,"
    "equalizer=f=110:width_type=o:width=1:g=4,"
    "acompressor=threshold=-14dB:ratio=3:attack=25:release=150:makeup=2,"
    "loudnorm=I=-9:TP=-1.0:LRA=7,"
    "aresample=44100,"
    "alimiter=limit=0.95"
)


def resample_speed(factor: float) -> str:
    # Changes speed AND pitch together (the classic sped up / slowed sound).
    return f"aresample=44100,asetrate={int(44100 * factor)},aresample=44100"


VERSIONS = [
    ("normal", BASS),
    ("sped up", f"{resample_speed(1.25)},{BASS}"),
    ("slowed", f"{resample_speed(0.85)},{BASS}"),
]


async def run_ffmpeg(src: Path, dst: Path, audio_filter: str):
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-i", str(src), "-vn", "-af", audio_filter,
        "-c:a", "libmp3lame", "-q:a", "2", str(dst),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(err.decode()[-500:])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Send me a song (any audio or video file) and I'll send back 3 MAX BASS versions: "
        "normal, sped up and slowed. 🔊🔥\n\nTurn your volume down a bit first, it hits hard!")


async def handle_song(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if ALLOWED and msg.from_user.id not in ALLOWED:
        return await msg.reply_text("Sorry, this bot is private.")

    media = msg.audio or msg.voice or msg.video or msg.video_note or msg.document
    if media is None:
        return await msg.reply_text("Please send an audio or video file.")
    if media.file_size and media.file_size > 20 * 1024 * 1024:
        return await msg.reply_text("That file is over 20 MB, which is the most Telegram lets bots download.")

    file_name = getattr(media, "file_name", None)
    title = msg.audio.title if msg.audio and msg.audio.title else Path(file_name or "song").stem
    performer = msg.audio.performer if msg.audio else None
    status = await msg.reply_text("Got it, cooking... 🔥")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src = tmp / "input"
        await (await media.get_file()).download_to_drive(src)

        try:
            for label, flt in VERSIONS:
                await status.edit_text(f"Making the {label} version...")
                out = tmp / f"{label.replace(' ', '_')}.mp3"
                await run_ffmpeg(src, out, flt)
                with out.open("rb") as f:
                    await msg.reply_audio(f, title=f"{title} ({label}, MAX bass)",
                                          performer=performer, filename=f"{title} - {label}.mp3")
        except Exception as e:
            print("ffmpeg error:", e)
            return await status.edit_text("I couldn't read that file as audio. Is it a song or a video with sound?")

    await status.edit_text("Done! 🎧")


def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(
        filters.AUDIO | filters.VOICE | filters.VIDEO | filters.VIDEO_NOTE | filters.Document.ALL,
        handle_song))
    app.run_polling()


if __name__ == "__main__":
    main()
