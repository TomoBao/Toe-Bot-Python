"""Environment configuration for Toe Bot's two Discord servers."""
import os
from dotenv import load_dotenv

load_dotenv()


def env_int(name: str, default: int = 0) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


TOKEN = os.getenv("DISCORD_TOKEN", "")
OWNER_ID = env_int("OWNER_ID")
SYNC_ON_STARTUP = os.getenv("SYNC_ON_STARTUP", "false").strip().lower() in {"true", "1", "yes"}
DATABASE_PATH = os.getenv("DATABASE_PATH", "applications.db")
EMBED_COLOR = 0x5865F2

TOMOBAO_GUILD_ID = env_int("TOMOBAO_GUILD_ID")
TOMOBAO_APPLICATION_LOG_CHANNEL_ID = env_int("TOMOBAO_APPLICATION_LOG_CHANNEL_ID")
TOMOBAO_DEVELOPER_ROLE_ID = env_int("TOMOBAO_DEVELOPER_ROLE_ID")
TOMOBAO_ALPHA_TESTER_ROLE_ID = env_int("TOMOBAO_ALPHA_TESTER_ROLE_ID")
TOMOBAO_STAFF_ROLE_ID = env_int("TOMOBAO_STAFF_ROLE_ID")

FRIEND_GUILD_ID = env_int("FRIEND_GUILD_ID")
FRIEND_APPLICATION_LOG_CHANNEL_ID = env_int("FRIEND_APPLICATION_LOG_CHANNEL_ID")
FRIEND_MODERATOR_ROLE_ID = env_int("FRIEND_MODERATOR_ROLE_ID", env_int("FRIEND_ADMIN_ROLE_ID"))
FRIEND_ADMIN_ROLE_ID = env_int("FRIEND_ADMIN_ROLE_ID") if os.getenv("FRIEND_MODERATOR_ROLE_ID") else env_int("FRIEND_STAFF_ROLE_ID")
FRIEND_MEMBER_ROLE_ID = env_int("FRIEND_MEMBER_ROLE_ID")
FRIEND_HONEYPOT_CHANNEL_ID = env_int("FRIEND_HONEYPOT_CHANNEL_ID")

SERVERS = {}
if TOMOBAO_GUILD_ID:
    SERVERS[TOMOBAO_GUILD_ID] = {
        "name": "TomoBao Server",
        "log_channel_id": TOMOBAO_APPLICATION_LOG_CHANNEL_ID,
        "staff_role_id": TOMOBAO_STAFF_ROLE_ID,
        "roles": {
            "Developer": TOMOBAO_DEVELOPER_ROLE_ID,
            "Alpha Tester": TOMOBAO_ALPHA_TESTER_ROLE_ID,
        },
        "application_kinds": ("Developer", "Alpha Tester"),
    }
if FRIEND_GUILD_ID:
    SERVERS[FRIEND_GUILD_ID] = {
        "name": "Friend's Server",
        "log_channel_id": FRIEND_APPLICATION_LOG_CHANNEL_ID,
        "staff_role_id": FRIEND_ADMIN_ROLE_ID,
        "roles": {"Admin": FRIEND_MODERATOR_ROLE_ID},
        "application_kinds": ("Admin",),
    }


def get_server(guild_id: int):
    return SERVERS.get(guild_id)


if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is missing from .env")
if not SERVERS:
    raise RuntimeError("Configure TOMOBAO_GUILD_ID and/or FRIEND_GUILD_ID in .env")
