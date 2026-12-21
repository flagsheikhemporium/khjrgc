# free signals: https://194-242-56-10.sslip.io/m/gh
"""Settings.

Read first from /etc/pennystock/pennystock.env (if readable); environment variables then
override the values of the file.
"""

import os
from pathlib import Path

ENV_FILE = Path(os.environ.get("PENNYSTOCK_ENV_FILE", "/etc/pennystock/pennystock.env"))


def _load_env_file(path: Path) -> dict:
    values = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


_FILE = _load_env_file(ENV_FILE)


def _get(key: str, default: str) -> str:
    return os.environ.get(key, _FILE.get(key, default))


DATA_DIR = Path(_get("PENNYSTOCK_DATA_DIR", "/var/lib/pennystock"))
DB_PATH = DATA_DIR / "pennystock.sqlite3"

# A session expires if it is not used within this time (seconds)
SESSION_IDLE_SECONDS = int(_get("PENNYSTOCK_SESSION_IDLE", "3600"))
# Absolute maximum age of a session (seconds)
SESSION_MAX_SECONDS = int(_get("PENNYSTOCK_SESSION_MAX", "43200"))

# Cookies require HTTPS (or localhost). Turn off only for local testing.
COOKIE_SECURE = _get("PENNYSTOCK_COOKIE_SECURE", "1") == "1"

# Set to 1 only when the dashboard is published through a Cloudflare Tunnel: sign-in limits then use the
# visitor address that Cloudflare reports. Behind any other proxy a visitor could forge that header.
BEHIND_CLOUDFLARE = _get("PENNYSTOCK_BEHIND_CLOUDFLARE", "0") == "1"

# The SEC requires contact details in every automated request, e.g. "Jane Doe jane@example.com".
# Sent to the SEC only.
SEC_USER_AGENT = _get("PENNYSTOCK_SEC_USER_AGENT", "")
# Free Massive (formerly Polygon.io) API key for daily prices
MASSIVE_API_KEY = _get("PENNYSTOCK_MASSIVE_API_KEY", "")
# Sent to every other service: never contains contact details
HTTP_USER_AGENT = "PennystockTool/1.0"

# Discord webhooks (secret). Empty = nothing is sent to Discord.
DISCORD_WEBHOOK_SIGNALS = _get("PENNYSTOCK_DISCORD_WEBHOOK_SIGNALS", "")
DISCORD_WEBHOOK_SYSTEM = _get("PENNYSTOCK_DISCORD_WEBHOOK_SYSTEM", "")
# Extra channels (optional; if empty, the message goes to the signals channel)
DISCORD_WEBHOOK_TOP = _get("PENNYSTOCK_DISCORD_WEBHOOK_TOP", "")     # Top: Tenbagger Screen with P/B < 0.5
DISCORD_WEBHOOK_BUY = _get("PENNYSTOCK_DISCORD_WEBHOOK_BUY", "")     # Buy: other new signals
DISCORD_WEBHOOK_SELL = _get("PENNYSTOCK_DISCORD_WEBHOOK_SELL", "")   # Sell: doubles, delistings, invalidations

# Telegram bot (secret token from @BotFather) and the chat that receives the messages.
# Empty = nothing is sent to Telegram. Discord and Telegram can be used together.
TELEGRAM_BOT_TOKEN = _get("PENNYSTOCK_TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = _get("PENNYSTOCK_TELEGRAM_CHAT_ID", "")
# Extra chats (optional; if empty, the message goes to TELEGRAM_CHAT_ID)
TELEGRAM_CHAT_SYSTEM = _get("PENNYSTOCK_TELEGRAM_CHAT_SYSTEM", "")
TELEGRAM_CHAT_TOP = _get("PENNYSTOCK_TELEGRAM_CHAT_TOP", "")
TELEGRAM_CHAT_BUY = _get("PENNYSTOCK_TELEGRAM_CHAT_BUY", "")
TELEGRAM_CHAT_SELL = _get("PENNYSTOCK_TELEGRAM_CHAT_SELL", "")

# Address of the dashboard, used for links in messages
PUBLIC_URL = _get("PENNYSTOCK_PUBLIC_URL", "http://localhost:8000").rstrip("/")

# Stocks whose latest close is below this are tracked
SCOPE_MAX_PRICE = float(_get("PENNYSTOCK_SCOPE_MAX_PRICE", "5"))

SESSION_COOKIE = "__Host-pst_session" if COOKIE_SECURE else "pst_session"
LOGIN_CSRF_COOKIE = "__Host-pst_login" if COOKIE_SECURE else "pst_login"

# AI analysis (ai.py): FREE Google Gemini API key (aistudio.google.com). Empty = no analysis.
# On the free tier Google may use the submitted text to develop its services: only public SEC reports
# are sent, never signal data or personal data.
GEMINI_API_KEY = _get("PENNYSTOCK_GEMINI_API_KEY", "")
# Optional: force a model (e.g. gemini-2.5-flash). Empty = the newest Flash is chosen automatically.
GEMINI_MODEL = _get("PENNYSTOCK_GEMINI_MODEL", "")
# Maximum number of analyses per day (the free tier allows roughly 20 requests a day per Flash model)
AI_DAILY_LIMIT = int(_get("PENNYSTOCK_AI_DAILY_LIMIT", "60"))   # ceiling; the real limit comes from Google (HTTP 429), then the model is switched
