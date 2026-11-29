"""Toe Bot entry point: one bot instance serving two configured guilds."""
import asyncio
import logging
import math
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
bot = ToeBot(command_prefix="!", intents=intents, allowed_mentions=discord.AllowedMentions.none())


@bot.event
async def on_message(message: discord.Message):
    """Privately warn non-staff members who post in the configured honeypot channel."""
    if message.guild is None or message.author.bot:
        return
    if message.guild.id != config.FRIEND_GUILD_ID:
        return
    if not config.FRIEND_HONEYPOT_CHANNEL_ID or message.channel.id != config.FRIEND_HONEYPOT_CHANNEL_ID:
        return

    staff_role_id = config.FRIEND_ADMIN_ROLE_ID
    if isinstance(message.author, discord.Member):
        if message.author.guild_permissions.administrator or any(
            role.id == staff_role_id for role in message.author.roles
        ):
            return

    try:
        await message.author.send(
            f"⚠️ You posted in #{message.channel.name} in **{message.guild.name}**. "
            "That channel is reserved for honeypot/security checks. Please do not post there; "
            "use the regular community channels instead. If you think this was a mistake, contact a moderator."
        )
        logger.info("Sent honeypot warning DM to user %s in guild %s", message.author.id, message.guild.id)
    except discord.Forbidden:
        logger.info("Could not DM honeypot warning to user %s (DMs closed)", message.author.id)
    except discord.HTTPException:
        logger.exception("Failed to send honeypot warning DM")

    log_channel_id = config.FRIEND_APPLICATION_LOG_CHANNEL_ID
    log_channel = message.guild.get_channel(log_channel_id) if log_channel_id else None
    if isinstance(log_channel, discord.TextChannel):
        try:
            await log_channel.send(
                f"⚠️ Honeypot notice: {message.author.mention} posted in {message.channel.mention}. "
                "A private warning was attempted.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            logger.exception("Could not post honeypot notice to staff log")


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
