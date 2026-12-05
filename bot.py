
import os
import asyncio
import tempfile
import logging
from collections import defaultdict

import discord
from discord.ext import commands
from gtts import gTTS
import yt_dlp

from keep_alive import keep_alive


# ==========================================
# CONFIGURATION
# ==========================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

logger = logging.getLogger("bothere")

BOT_TOKEN = os.getenv("BOT_TOKEN")
raw_channel_id = os.getenv("VOICE_CHANNEL_ID")

try:
    TARGET_VOICE_CHANNEL_ID = (
        int(raw_channel_id.strip()) if raw_channel_id else None
    )
except (ValueError, AttributeError):
    logger.error("Invalid VOICE_CHANNEL_ID")
    TARGET_VOICE_CHANNEL_ID = None


intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.members = True

# ไม่ได้ใช้ Presence ในโค้ด จึงไม่จำเป็นต้องเปิด
intents.presences = False


# ==========================================
# BOT CLASS
# ==========================================

class BothereBot(commands.Bot):

    def __init__(self):
        super().__init__(
            command_prefix="!",
            intents=intents
        )

        self.voice_task = None
        self.audio_locks = defaultdict(asyncio.Lock)

    async def setup_hook(self):

        logger.info("Bot setup started")

        # Sync Slash Commands ครั้งเดียวต่อการเริ่มต้น
        try:
            await self.tree.sync()
            logger.info("Slash commands synced successfully")

        except discord.HTTPException as e:
            logger.error(f"Command sync failed: {e}")

        # เริ่มระบบ Auto Voice เพียง Task เดียว
        if self.voice_task is None or self.voice_task.done():
            self.voice_task = asyncio.create_task(
                connect_to_voice()
            )

    async def on_ready(self):
        logger.info(
            f"Logged in as {self.user} (ID: {self.user.id})"
        )


bot = BothereBot()


# ==========================================
# AUDIO FUNCTIONS
# ==========================================

def create_temp_audio():
    fd, path = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    return path


def delete_temp_audio(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError as e:
        logger.warning(f"Audio cleanup failed: {e}")


async def wait_until_idle(voice_client):

    while voice_client.is_playing() or voice_client.is_paused():
        await asyncio.sleep(0.5)


async def play_audio_file(voice_client, path):

    if not voice_client or not voice_client.is_connected():
        delete_temp_audio(path)
        raise RuntimeError("Voice client is disconnected")

    await wait_until_idle(voice_client)

    loop = asyncio.get_running_loop()

    try:
        source = discord.FFmpegPCMAudio(path)

        def after_playing(error):
            if error:
                logger.error(f"Audio playback error: {error}")

            loop.call_soon_threadsafe(
                delete_temp_audio, path
            )

        voice_client.play(
            source,
            after=after_playing
        )

    except Exception:
        delete_temp_audio(path)
        raise


# ==========================================
# AUTO VOICE CONNECTION
# ==========================================

async def connect_to_voice():

    await bot.wait_until_ready()

    if not TARGET_VOICE_CHANNEL_ID:
        logger.warning("VOICE_CHANNEL_ID is not configured")
        return

    retry_delay = 60

    while not bot.is_closed():

        try:
            channel = bot.get_channel(
                TARGET_VOICE_CHANNEL_ID
            )

            if channel is None:
                channel = await bot.fetch_channel(
                    TARGET_VOICE_CHANNEL_ID
                )

            if not isinstance(channel, discord.VoiceChannel):
                logger.error("Target channel is not a Voice Channel")
                return

            voice_client = channel.guild.voice_client

            if voice_client and voice_client.is_connected():

                if voice_client.channel.id == channel.id:
                    await asyncio.sleep(60)
                    continue

                await voice_client.move_to(channel)

            else:
                await channel.connect(
                    timeout=30,
                    reconnect=True,
                    self_deaf=True
                )

            logger.info(
                f"Connected to voice channel: {channel.name}"
            )

            retry_delay = 60
            await asyncio.sleep(60)

        except asyncio.CancelledError:
            raise

        except Exception as e:
            logger.error(f"Voice connection error: {e}")

            logger.info(
                f"Retrying voice connection in {retry_delay} seconds"
            )

            await asyncio.sleep(retry_delay)

            retry_delay = min(retry_delay * 2, 300)


# ==========================================
# /say COMMAND
# ==========================================

@bot.tree.command(
    name="say",
    description="พิมพ์ข้อความเพื่อให้บอทพูด"
)
async def say(
    interaction: discord.Interaction,
    text: str
):

    if interaction.guild is None:
        await interaction.response.send_message(
            "คำสั่งนี้ใช้ได้เฉพาะในเซิร์ฟเวอร์!",
            ephemeral=True
        )
        return

    voice_client = interaction.guild.voice_client

    if not voice_client or not voice_client.is_connected():
        await interaction.response.send_message(
            "บอทไม่ได้อยู่ในห้องเสียง!",
            ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)

    path = None

    try:
        async with bot.audio_locks[interaction.guild.id]:

            voice_client = interaction.guild.voice_client

            if not voice_client or not voice_client.is_connected():
                raise RuntimeError("Bot disconnected from voice")

            await wait_until_idle(voice_client)

            path = create_temp_audio()

            tts = gTTS(
                text=text,
                lang="th"
            )

            await asyncio.to_thread(
                tts.save, path
            )

            await play_audio_file(
                voice_client, path
            )

            path = None  # ให้ callback จัดการลบไฟล์

        await interaction.followup.send(
            f"พูดว่า: `{text}`",
            ephemeral=True
        )

    except Exception as e:
        logger.exception(f"TTS Error: {e}")

        await interaction.followup.send(
            "เกิดข้อผิดพลาดในการสร้างเสียง",
            ephemeral=True
        )

    finally:
        if path:
            delete_temp_audio(path)


# ==========================================
# /play COMMAND
# ==========================================

@bot.tree.command(
    name="play",
    description="เปิดเพลงจากลิงก์ YouTube"
)
async def play(
    interaction: discord.Interaction,
    url: str
):

    if interaction.guild is None:
        await interaction.response.send_message(
            "คำสั่งนี้ใช้ได้เฉพาะในเซิร์ฟเวอร์!",
            ephemeral=True
        )
        return

    voice_client = interaction.guild.voice_client

    if not voice_client or not voice_client.is_connected():
        await interaction.response.send_message(
            "บอทไม่ได้อยู่ในห้องเสียง!",
            ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)

    try:
        async with bot.audio_locks[interaction.guild.id]:

            voice_client = interaction.guild.voice_client

            if not voice_client or not voice_client.is_connected():
                raise RuntimeError("Bot disconnected from voice")

            await wait_until_idle(voice_client)

            ydl_options = {
                "format": "bestaudio/best",
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                "extractor_retries": 2
            }

            def extract_audio():
                with yt_dlp.YoutubeDL(ydl_options) as ydl:
                    info = ydl.extract_info(
                        url,
                        download=False
                    )

                    return (
                        info["url"],
                        info.get("title", "Unknown Title")
                    )

            stream_url, title = await asyncio.to_thread(
                extract_audio
            )

            source = discord.FFmpegPCMAudio(
                stream_url,
                options="-vn"
            )

            voice_client.play(source)

        await interaction.followup.send(
            f"🎶 กำลังเล่นเพลง: **{title}**",
            ephemeral=True
        )

    except Exception as e:
        logger.exception(f"Play Error: {e}")

        await interaction.followup.send(
            f"เกิดข้อผิดพลาดในการเล่นเพลง: {e}",
            ephemeral=True
        )


# ==========================================
# /stop COMMAND
# ==========================================

@bot.tree.command(
    name="stop",
    description="หยุดเพลงและเคลียร์คิว"
)
async def stop(interaction: discord.Interaction):

    if interaction.guild is None:
        await interaction.response.send_message(
            "คำสั่งนี้ใช้ได้เฉพาะในเซิร์ฟเวอร์!",
            ephemeral=True
        )
        return

    voice_client = interaction.guild.voice_client

    if voice_client and (
        voice_client.is_playing() or voice_client.is_paused()
    ):

        voice_client.stop()

        await interaction.response.send_message(
            "หยุดเพลงเรียบร้อย!",
            ephemeral=True
        )

    else:
        await interaction.response.send_message(
            "ไม่มีเพลงกำลังเล่นอยู่",
            ephemeral=True
        )


# ==========================================
# VOICE STATE NOTIFICATIONS
# ==========================================

@bot.event
async def on_voice_state_update(
    member: discord.Member,
    before: discord.VoiceState,
    after: discord.VoiceState
):

    if member.bot:
        return

    voice_client = member.guild.voice_client

    if not voice_client or not voice_client.is_connected():
        return

    current_bot_channel = voice_client.channel

    msg = None

    if (
        after.channel == current_bot_channel
        and before.channel != current_bot_channel
    ):

        msg = f"อี {member.display_name} เสร่อเข้ามาแล้ว"

    elif (
        before.channel == current_bot_channel
        and after.channel != current_bot_channel
    ):

        msg = f"อี {member.display_name} อีช้างลากเย็ดไปไหนละอีควย"

    if not msg:
        return

    path = None

    try:
        async with bot.audio_locks[member.guild.id]:

            voice_client = member.guild.voice_client

            if not voice_client or not voice_client.is_connected():
                return

            await wait_until_idle(voice_client)

            path = create_temp_audio()

            tts = gTTS(
                text=msg,
                lang="th"
            )

            await asyncio.to_thread(
                tts.save, path
            )

            await play_audio_file(
                voice_client, path
            )

            path = None

    except Exception as e:
        logger.exception(f"Notify Error: {e}")

    finally:
        if path:
            delete_temp_audio(path)


# ==========================================
# START BOT
# ==========================================

async def main():

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing!")

    await bot.start(BOT_TOKEN)


if __name__ == "__main__":

    keep_alive()

    try:
        asyncio.run(main())

    except discord.LoginFailure:
        logger.critical(
            "Discord Login Failed. Check BOT_TOKEN."
        )

    except discord.HTTPException as e:
        if e.status == 429:
            logger.critical(
                "Discord returned HTTP 429. "
                "Login is blocked by Discord rate limits. "
                "Do not repeatedly restart or redeploy."
            )
        else:
            logger.exception(f"Discord HTTP Error: {e}")

    except KeyboardInterrupt:
        logger.info("Bot stopped")

    finally:
        logger.info("Bot process ended")
