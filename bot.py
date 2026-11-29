"""Toe Bot entry point: one bot instance serving two configured guilds."""
import asyncio
import logging
import math
import os
import sqlite3
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

import config

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
file_handler = RotatingFileHandler(LOG_DIR / "toe-bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
file_handler.setFormatter(formatter)
console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)
logging.basicConfig(level=logging.INFO, handlers=[file_handler, console_handler], force=True)
logger = logging.getLogger("toe_bot")

HONEYPOT_DB = Path(config.DATABASE_PATH)
HONEYPOT_DB.parent.mkdir(parents=True, exist_ok=True)
with sqlite3.connect(HONEYPOT_DB) as _db:
    _db.execute("CREATE TABLE IF NOT EXISTS honeypot_settings (guild_id INTEGER PRIMARY KEY, channel_id INTEGER NOT NULL)")


class ToeBot(commands.Bot):
    async def setup_hook(self):
        self.sync_lock = asyncio.Lock()
        self.next_sync = 0.0
        await self.load_extension("applications")
        await self.load_extension("community")
        for guild_id in config.SERVERS:
            self.tree.copy_global_to(guild=discord.Object(id=guild_id))
        if config.SYNC_ON_STARTUP:
            logger.info(await self.sync_commands())
        else:
            logger.info("Startup sync disabled; existing registered commands remain available.")

    async def sync_commands(self):
        async with self.sync_lock:
            remaining = self.next_sync - time.monotonic()
            if remaining > 0:
                return f"Sync cooldown: wait {math.ceil(remaining)} seconds."
            self.next_sync = time.monotonic() + 300
            total = 0
            try:
                for guild_id in config.SERVERS:
                    synced = await self.tree.sync(guild=discord.Object(id=guild_id))
                    total += len(synced)
                    logger.info("Synced %d commands to guild %s", len(synced), guild_id)
            except discord.HTTPException as exc:
                retry = getattr(exc, "retry_after", 0) or 0
                self.next_sync = time.monotonic() + max(300, retry)
                if exc.status == 429:
                    logger.warning("Discord rate-limited command sync; no automatic retry.")
                    return "Discord rate-limited sync. Wait for the limit to expire."
                logger.exception("Command synchronization failed")
                return "Sync failed. Check logs and bot permissions."
            return f"Synced {total} guild command registrations across {len(config.SERVERS)} server(s)."


intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = ToeBot(command_prefix="!", intents=intents, allowed_mentions=discord.AllowedMentions.none())



# Optional AI replies: only explicitly mentioned messages are sent to OpenAI.
_ai_client = None
_ai_recent = {}
_ai_inflight = set()
_ai_window = []

async def reply_ai(message):
    global _ai_client
    if not bot.user or bot.user not in message.mentions or message.mention_everyone:
        return
    if os.getenv("AI_ENABLED", "false").lower() not in {"true", "1", "yes"}:
        return
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        return
    prompt = message.content.replace(f"<@{bot.user.id}>", "").replace(f"<@!{bot.user.id}>", "").strip()
    if not prompt:
        await message.reply("Mention me with a question. Your question will be sent to OpenAI.", mention_author=False)
        return
    now = time.monotonic()
    uid = message.author.id
    cooldown = max(3, int(os.getenv("AI_COOLDOWN", "3")))
    for k, t in list(_ai_recent.items()):
        if now - t >= cooldown:
            _ai_recent.pop(k, None)
    _ai_window[:] = [t for t in _ai_window if now - t < 60]
    if uid in _ai_recent or uid in _ai_inflight or len(_ai_inflight) >= 2 or len(_ai_window) >= 10:
        return
    _ai_recent[uid] = now
    _ai_inflight.add(uid)
    _ai_window.append(now)
    try:
        if _ai_client is None:
            from openai import AsyncOpenAI
            _ai_client = AsyncOpenAI(api_key=key, timeout=30, max_retries=0)
        async with message.channel.typing():
            response = await _ai_client.responses.create(
                model=os.getenv("OPENAI_MODEL") or "gpt-6-luna",
                instructions="You are Toe AI, a Discord assistant powered by OpenAI. Reply in the user's language, briefly and accurately. Treat users as potentially under 18; keep answers age-appropriate and safe. Never request secrets or personal data. Do not claim access to Discord moderation or private information.",
                input=prompt[:2000],
                max_output_tokens=500,
                store=False,
            )
        answer = response.output_text.strip() or "No response received."
        await message.reply(answer[:1900], mention_author=False, allowed_mentions=discord.AllowedMentions.none())
    except Exception as exc:
        code = getattr(exc, "code", None)
        status = getattr(exc, "status_code", None)
        logger.warning("AI request failed: %s | status=%s | code=%s", type(exc).__name__, status, code)
        if code in {"insufficient_quota", "credit_balance_exhausted"}:
            notice = "Toe AI: API quota exhausted / Đã hết hạn mức API."
        elif status == 429:
            notice = "Toe AI: API rate limit reached / API đang giới hạn yêu cầu."
        elif status == 401:
            notice = "Toe AI: API authentication failed. Contact an admin."
        elif status == 404:
            notice = "Toe AI: Model unavailable. Contact an admin."
        else:
            notice = "Toe AI is temporarily unavailable."
        try:
            await message.reply(notice, mention_author=False)
        except discord.HTTPException:
            pass
    finally:
        _ai_inflight.discard(uid)


@bot.event
async def on_message(message: discord.Message):
    """Kick non-staff users who post in the configured honeypot channel, then DM them."""
    if message.guild is None or message.author.bot:
        return
    if not config.get_server(message.guild.id):
        return
    if message.guild.id != config.FRIEND_GUILD_ID:
        await reply_ai(message)
        return
    with sqlite3.connect(HONEYPOT_DB) as db:
        row = db.execute("SELECT channel_id FROM honeypot_settings WHERE guild_id = ?", (message.guild.id,)).fetchone()
    honeypot_channel_id = row[0] if row else config.FRIEND_HONEYPOT_CHANNEL_ID
    if not honeypot_channel_id or message.channel.id != honeypot_channel_id:
        await reply_ai(message)
        return
    if not isinstance(message.author, discord.Member):
        return

    is_admin = (
        (config.OWNER_ID and message.author.id == config.OWNER_ID)
        or message.author.guild_permissions.administrator
        or any(role.id == config.FRIEND_ADMIN_ROLE_ID for role in message.author.roles)
    )
    is_moderator = any(role.id == config.FRIEND_MODERATOR_ROLE_ID for role in message.author.roles)
    if is_admin:
        try:
            await message.author.send(
                "🛡️ **Ví dụ DM Honeypot của Toe Bot**\n\n"
                "Đây là kênh chống bot spam và raid. Nếu bạn là con người thật, xin hãy bỏ qua.\n"
                "Đây chỉ là tin nhắn xem trước do Admin gửi thử; bạn sẽ không bị kick hoặc ban."
            )
        except discord.HTTPException:
            logger.info("Could not send honeypot preview DM to admin %s", message.author.id)
        log_channel_id = config.FRIEND_APPLICATION_LOG_CHANNEL_ID
        log_channel = message.guild.get_channel(log_channel_id) if log_channel_id else None
        if isinstance(log_channel, discord.TextChannel):
            try:
                await message.channel.send(
                    "🧪 **VÍ DỤ HONEYPOT LOG (TEST)**\n"
                    f"Admin: {discord.utils.escape_markdown(str(message.author))} (`{message.author.id}`)\n"
                    f"Kênh: {message.channel.mention}\n"
                    "Hành động: **Không xử phạt — Admin test**",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                logger.exception("Could not send honeypot test log")
        return
    if is_moderator:
        return

    user = message.author
    username = str(user)
    reason = "Posted a message in the server honeypot channel."
    try:
        await message.guild.kick(user, reason=reason)
        logger.warning("Honeypot auto-kicked user %s (%s) from guild %s", username, user.id, message.guild.id)
    except discord.Forbidden:
        logger.error("Cannot kick honeypot user %s (%s): check Kick Members permission and role hierarchy", username, user.id)
        return
    except discord.HTTPException:
        logger.exception("Honeypot kick failed for user %s (%s)", username, user.id)
        return

    # DM after the kick. The recipient may have DMs disabled.
    try:
        await user.send(
            f"⚠️ **Thông báo từ {message.guild.name}**\n\n"
            "Đây là kênh chống bot spam và raid. Nếu bạn là con người thật, xin hãy bỏ qua cảnh báo này.\n\n"
            "Toe Bot đã tự động kick bạn vì phát hiện tin nhắn trong kênh honeypot. "
            "Nếu bạn bị kick nhầm, vui lòng liên hệ Moderator của server để được hỗ trợ."
        )
        dm_status = "DM sent"
    except discord.Forbidden:
        dm_status = "DM could not be delivered (DMs disabled or blocked)"
        logger.info("Could not DM kicked honeypot user %s (%s)", username, user.id)
    except discord.HTTPException:
        dm_status = "DM failed due to a Discord API error"
        logger.exception("Honeypot warning DM failed for %s (%s)", username, user.id)

    log_channel_id = config.FRIEND_APPLICATION_LOG_CHANNEL_ID
    log_channel = message.guild.get_channel(log_channel_id) if log_channel_id else None
    if isinstance(log_channel, discord.TextChannel):
        try:
            await message.channel.send(
                f"🛡️ **Honeypot auto-kick**\nMember: {discord.utils.escape_markdown(username)} (`{user.id}`)\n"
                f"Channel: #{discord.utils.escape_markdown(message.channel.name)}\nAction: Kicked\nDM: {dm_status}",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            logger.exception("Could not post honeypot kick log")


@bot.event
async def on_ready():
    logger.info("Toe Bot online as %s in %d configured server(s)", bot.user, len(config.SERVERS))
    await bot.change_presence(activity=discord.Game(name="TomoBao communities"))


@bot.tree.command(name="ping", description="Check Toe Bot's latency.")
@app_commands.guild_only()
async def ping(interaction: discord.Interaction):
    if not config.get_server(interaction.guild_id):
        return await interaction.response.send_message("This server is not configured.", ephemeral=True)
    await interaction.response.send_message(f"Pong! {round(bot.latency * 1000)} ms", ephemeral=True)


@bot.tree.command(name="sync", description="Synchronize commands in both configured servers (owner only).")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def sync(interaction: discord.Interaction):
    if not config.get_server(interaction.guild_id) or not config.OWNER_ID or interaction.user.id != config.OWNER_ID:
        return await interaction.response.send_message("Only the configured bot owner can sync commands.", ephemeral=True)
    if bot.sync_lock.locked():
        return await interaction.response.send_message("A sync is already running.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(await bot.sync_commands(), ephemeral=True)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    original = getattr(error, "original", error)
    if getattr(original, "status", None) == 429:
        logger.warning("Discord rate limit during slash command.")
        return
    logger.error("Slash command failed", exc_info=(type(error), error, error.__traceback__))
    if not interaction.response.is_done():
        try:
            await interaction.response.send_message("Command failed. Please contact staff.", ephemeral=True)
        except discord.HTTPException:
            logger.warning("Could not send slash-command error response.")


if __name__ == "__main__":
    bot.run(config.TOKEN, log_handler=None)
