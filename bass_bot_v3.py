"""
Telegram BASS BOT v3
Send a song (any audio or video file) and get back:
  - 3 bass boosted versions: normal, sped up, slowed
  - a visualizer video of the normal version (set VISUALIZER = False below to turn it off)

SETUP
  1. apt install -y ffmpeg
  2. pip install "python-telegram-bot>=20"
  3. export BOT_TOKEN=your_token_here     (the token goes in the export command, NOT in this file)
     (optional) export ALLOWED_USERS=12345,67890
  4. python bass_bot_v3.py

HOW THE BASS WORKS (and why the old versions sounded ghosted)
  Old versions boosted the whole song by a huge amount. Loud songs then overloaded the limiter,
  which turned down EVERYTHING else (vocals, instruments), so the song sounded quiet and hollow.
  This version keeps the original song and adds a separate bass layer on top:
    1. copy the song, keep only the lows (below ~110 Hz) and boost them
    2. soft-clip that layer: this keeps it under control AND adds harmonics, so you can
       actually hear the bass on phone speakers and earbuds, not just feel it
    3. mix it with the original (slightly turned down to leave room) and apply a final limiter
  Result: louder than the original, much more bass, and the vocals stay clear.
"""
import asyncio
import os
import tempfile
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

TOKEN = os.environ["BOT_TOKEN"]
ALLOWED = {int(u) for u in os.environ.get("ALLOWED_USERS", "").split(",") if u.strip()}

# ---------------- tweak these ----------------
VISUALIZER = True    # send a visualizer video of the normal version
BASS_POWER = 6       # strength of the bass layer. 3 = light, 6 = strong (default), 9 = extreme
DRY_VOLUME = 0.8     # volume of the original song under the bass layer (lower = more room for bass)
# ---------------------------------------------


def bass_graph(speed: float = 1.0) -> str:
    """ffmpeg filter graph: optional speed/pitch change, then the parallel bass layer."""
    pre = ""
    if speed != 1.0:
        # Changing the sample rate changes speed AND pitch (the classic sped up / slowed sound).
        pre = f"aresample=44100,asetrate={int(44100 * speed)},aresample=44100,"
    return (
        f"[0:a]{pre}asplit=2[dry][wet];"
        f"[dry]volume={DRY_VOLUME}[d];"
        "[wet]lowpass=f=110,"
        "equalizer=f=60:width_type=o:width=1.5:g=4,"
        f"volume={BASS_POWER},"
        "asoftclip=type=tanh,"
        "lowpass=f=150,"
        "volume=0.7[b];"
        "[d][b]amix=inputs=2:duration=first:dropout_transition=0,volume=2,"
        "alimiter=limit=0.95:level=disabled:release=200[out]"
    )


VERSIONS = [
    ("normal", 1.0),
    ("sped up", 1.25),
    ("slowed", 0.85),
]


async def ffmpeg(*args: str, timeout: int = 600):
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-loglevel", "error", *args,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError("ffmpeg timed out")
    if proc.returncode != 0:
        raise RuntimeError(err.decode()[-500:])


async def make_version(src: Path, dst: Path, speed: float):
    await ffmpeg("-i", str(src), "-filter_complex", bass_graph(speed), "-map", "[out]",
                 "-c:a", "libmp3lame", "-q:a", "2", "-ar", "44100", str(dst))


async def make_visualizer(audio: Path, dst: Path):
    vis = ("[0:a]showwaves=s=640x360:mode=cline:rate=24:colors=magenta|cyan:scale=sqrt,"
           "format=yuv420p[v]")
    await ffmpeg("-i", str(audio), "-filter_complex", vis, "-map", "[v]", "-map", "0:a",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "32",
                 "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dst), timeout=900)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Send me a song (any audio or video file) and I'll send back 3 bass boosted versions: "
        "normal, sped up and slowed" + (", plus a visualizer video" if VISUALIZER else "") + ". 🔊🔥")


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

        normal_mp3 = None
        try:
            for label, speed in VERSIONS:
                await status.edit_text(f"Making the {label} version...")
                out = tmp / f"{label.replace(' ', '_')}.mp3"
                await make_version(src, out, speed)
                if label == "normal":
                    normal_mp3 = out
                with out.open("rb") as f:
                    await msg.reply_audio(f, title=f"{title} ({label}, bass boosted)",
                                          performer=performer, filename=f"{title} - {label}.mp3")
        except Exception as e:
            print("ffmpeg error:", e)
            return await status.edit_text("I couldn't read that file as audio. Is it a song or a video with sound?")

        if VISUALIZER and normal_mp3:
            try:
                await status.edit_text("Rendering the visualizer video...")
                vid = tmp / "visualizer.mp4"
                await make_visualizer(normal_mp3, vid)
                if vid.stat().st_size < 49 * 1024 * 1024:  # Telegram's upload limit for bots is 50 MB
                    with vid.open("rb") as f:
                        await msg.reply_video(f, caption=f"{title} (bass boosted)", supports_streaming=True)
                else:
                    await msg.reply_text("The visualizer video was too big for Telegram, so I skipped it.")
            except Exception as e:
                print("visualizer error:", e)
                await msg.reply_text("I couldn't make the visualizer video, but your audio versions are above.")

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
