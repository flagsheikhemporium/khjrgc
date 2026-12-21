"""Notifications to Discord (webhooks) and/or Telegram (bot). Sending only: nothing is ever received.

Channels:
  top, buy, sell -> new signals and selling moments
  signals        -> summaries, entries and confirmations
  system         -> morning collection report, errors, disk space, insider buys of the day

Messages are written once as Discord embeds; for Telegram they are converted to its HTML format.
Webhook addresses, the bot token and chat ids are secrets: they are never printed or included in errors.
"""

import html
import json
import re
import time
import urllib.error
import urllib.request

from . import config

GREEN, RED, YELLOW, BLUE, GREY = 0x22A55B, 0xD83C3E, 0xE0A100, 0x2563EB, 0x6B7280
_ALLOWED = re.compile(r"^https://(discord\.com|discordapp\.com|ptb\.discord\.com|canary\.discord\.com)/api/webhooks/\d+/[\w-]+$")
_TG_TOKEN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
_TG_CHAT = re.compile(r"^(-?\d{1,20}|@[A-Za-z]\w{3,31})$")
_MD = re.compile(r"([\\*_`~|>])")
TG_LIMIT = 4096   # maximum length of one Telegram message


class NotifyError(Exception):
    pass


def esc(text) -> str:
    """Keeps formatting characters in company and person names from being interpreted."""
    return _MD.sub(r"\\\1", str(text or ""))


CHANNELS = {
    "top": ("top", "Tenbagger Screen ⭐ Top signals (P/B below 0.5)."),
    "buy": ("buy", "New Buy signals."),
    "sell": ("sell", "Selling moments: double (sell half), delisting and invalidation."),
    "signals": ("signals", "Summaries of signal runs, entries and confirmations."),
    "system": ("system", "Morning collection reports, errors and the data quality report."),
}


# ---------- Discord ----------

def _url(channel: str) -> str:
    urls = {
        "signals": config.DISCORD_WEBHOOK_SIGNALS,
        "system": config.DISCORD_WEBHOOK_SYSTEM,
        "top": config.DISCORD_WEBHOOK_TOP,
        "buy": config.DISCORD_WEBHOOK_BUY,
        "sell": config.DISCORD_WEBHOOK_SELL,
    }
    url = (urls.get(channel) or "").strip()
    if not url and channel in ("top", "buy", "sell"):
        url = (config.DISCORD_WEBHOOK_SIGNALS or "").strip()   # fallback channel
    return url


def _post(request, service: str, channel: str, retry_after) -> None:
    """POST with retries. Errors never contain the address, because it is a secret."""
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=20):
                return
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                try:
                    wait = float(retry_after(json.loads(e.read() or b"{}")) or 2)
                except (ValueError, TypeError, AttributeError):
                    wait = 2.0
                time.sleep(min(max(wait, 0.5), 60))
                continue
            if e.code in (500, 502, 503, 504) and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise NotifyError(f"{service} answered HTTP {e.code} (channel {channel})") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise NotifyError(f"{service} did not answer ({type(e).__name__}, channel {channel})") from None


def send_discord(channel: str, content: str = "", embeds=None) -> bool:
    url = _url(channel)
    if not url:
        return False
    if not _ALLOWED.match(url):
        raise NotifyError(f"The webhook address of channel '{channel}' is not a valid Discord webhook address")
    payload = {
        "username": "Pennystock Tool",
        "content": content[:2000],
        "embeds": (embeds or [])[:10],
        "allowed_mentions": {"parse": []},
    }
    # Discord rejects Python's default User-Agent
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "DiscordBot (pennystock-tool, 1.0)"})
    _post(request, "Discord", channel, lambda d: d.get("retry_after"))
    return True


# ---------- Telegram ----------

def _chat(channel: str) -> str:
    chats = {
        "system": config.TELEGRAM_CHAT_SYSTEM,
        "top": config.TELEGRAM_CHAT_TOP,
        "buy": config.TELEGRAM_CHAT_BUY,
        "sell": config.TELEGRAM_CHAT_SELL,
    }
    return (chats.get(channel) or "").strip() or (config.TELEGRAM_CHAT_ID or "").strip()


_LINK = re.compile(r"\[([^\[\]]+)\]\((https?://[^\s()]+)\)")


def _tg_html(text) -> str:
    """Converts the Discord formatting used in this app (**bold**, *italic*, [text](url)) to Telegram HTML."""
    text = str(text or "")
    stash = []

    def keep(m):   # escaped characters (\\*) are set aside so that they are not read as formatting
        stash.append(html.escape(m.group(1), quote=False))
        return f"\x00{len(stash) - 1}\x00"

    text = re.sub(r"\\([\\*_`~|>])", keep, text.replace("\x00", ""))
    text = html.escape(text, quote=False)
    text = _LINK.sub(lambda m: f'<a href="{m.group(2).replace(chr(34), "%22")}">{m.group(1)}</a>', text)
    text = re.sub(r"\*\*([^\n]+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n<>]+?)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<![\w/])_([^_\n<>]+)_(?![\w/])", r"<i>\1</i>", text)
    text = re.sub(r"`([^`\n<>]+)`", r"<code>\1</code>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], text)


def _tg_messages(content: str = "", embeds=None) -> list:
    """Message texts in Telegram HTML, each within the length limit. Split between lines, so tags stay intact."""
    blocks = []
    if content:
        blocks.append([_tg_html(line) for line in content.split("\n")])
    for e in (embeds or [])[:10]:
        lines = []
        if e.get("title"):
            title = f"<b>{_tg_html(e['title']).replace('<b>', '').replace('</b>', '')}</b>"
            lines.append(title)
        if e.get("description"):
            lines += [_tg_html(x) for x in str(e["description"]).split("\n")]
        for f in e.get("fields") or []:
            lines += ["", f"<b>{_tg_html(f['name']).replace('<b>', '').replace('</b>', '')}</b>"]
            lines += [_tg_html(x) for x in str(f["value"]).split("\n")]
        if e.get("url"):
            lines += ["", f'<a href="{html.escape(str(e["url"]), quote=True)}">Open in Pennystock Tool</a>']
        if (e.get("footer") or {}).get("text"):
            lines.append(f"<i>{html.escape(str(e['footer']['text']), quote=False)}</i>")
        blocks.append(lines)

    out = []
    for lines in blocks:
        current = ""
        for line in lines:
            if len(line) > TG_LIMIT:   # very long single line: send as plain text so that no tag is cut
                line = html.escape(html.unescape(re.sub(r"<[^>]+>", "", line))[:TG_LIMIT // 2], quote=False)[:TG_LIMIT - 10]
                line = re.sub(r"&[a-z]*$", "", line) + "…"
            if len(current) + len(line) + 1 > TG_LIMIT:
                out.append(current)
                current = line
            else:
                current = f"{current}\n{line}" if current else line
        if current.strip():
            out.append(current)
    return [m for m in out if m.strip()]


def send_telegram(channel: str, content: str = "", embeds=None) -> bool:
    token, chat = (config.TELEGRAM_BOT_TOKEN or "").strip(), _chat(channel)
    if not token or not chat:
        return False
    if not _TG_TOKEN.match(token):
        raise NotifyError("PENNYSTOCK_TELEGRAM_BOT_TOKEN is not in the form given by @BotFather")
    if not _TG_CHAT.match(chat):
        raise NotifyError(f"The Telegram chat id of channel '{channel}' is not valid (a number or @channelname)")
    for i, text in enumerate(_tg_messages(content, embeds)):
        if i:
            time.sleep(1.1)   # Telegram allows about one message a second per chat
        payload = {"chat_id": chat, "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": config.HTTP_USER_AGENT})
        _post(request, "Telegram", channel, lambda d: (d.get("parameters") or {}).get("retry_after"))
    return True


SERVICES = {"discord": send_discord, "telegram": send_telegram}


# ---------- sending ----------

def is_configured(channel: str) -> bool:
    return bool(_ALLOWED.match(_url(channel))
                or (_TG_TOKEN.match((config.TELEGRAM_BOT_TOKEN or "").strip()) and _TG_CHAT.match(_chat(channel))))


def send(channel: str, content: str = "", embeds=None) -> list:
    """Sends to every configured service. Returns the names of the services used (empty = none configured).

    A failure in one service does not prevent sending to the other.
    """
    used, errors = [], []
    for name, func in SERVICES.items():
        try:
            if func(channel, content, embeds):
                used.append(name)
        except NotifyError as e:
            errors.append(str(e))
    if errors:
        raise NotifyError("; ".join(errors))
    return used


def safe_send(channel: str, content: str = "", embeds=None) -> None:
    """Sending that never crashes a collection run."""
    try:
        used = send(channel, content, embeds)
        if used:
            print(f"[notify] sent to channel {channel} ({', '.join(used)})", flush=True)
    except NotifyError as e:
        print(f"[notify] ERROR: {e}", flush=True)
    except Exception as e:  # noqa: BLE001 - only the type: the text could contain an address
        print(f"[notify] ERROR: {type(e).__name__}", flush=True)


# ---------- formatting ----------

from .fmt import num as _n, usd as _usd  # noqa: E402,F401


def _price(value) -> str:
    if value is None:
        return "–"
    decimals = 2 if value >= 1 else 4 if value < 0.1 else 3
    return f"${value:,.{decimals}f}"


def _date(value) -> str:
    s = str(value or "")
    return s[:10] if len(s) >= 10 else (s or "–")


# ---------- reports ----------

TITLES = {
    "universe": "Stock list", "prices": "Daily prices", "sec-filings": "SEC filings", "form4": "Insider trades",
    "companies": "Company data and financials", "text-flags": "Text search: risk mentions",
    "metrics": "Metrics and risk flags", "signals": "Tenbagger Screen and new signals", "signals-track": "Signal tracking", "quality": "Data quality",
}


def _runs_since(started: int) -> list:
    from .db import db
    with db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT name, ok, rows, message, started, finished FROM collector_runs WHERE started >= ? ORDER BY id",
            (started,),
        )]


def collection_report(kind: str, started: int) -> None:
    """Report of the morning run or history backfill to the system channel."""
    try:
        content, embeds = build_collection_report(kind, started)
    except Exception as e:  # noqa: BLE001 - a report must not crash the collection
        print(f"[notify] building the report failed: {type(e).__name__}: {e}", flush=True)
        return
    safe_send("system", content, embeds)


def build_collection_report(kind: str, started: int):
    from . import jobs, queries

    runs = _runs_since(started)
    status = jobs.status()
    failed = [r for r in runs if not r["ok"]]
    title = {"daily": "☀️ Morning collection", "backfill": "📚 History backfill done"}.get(kind, kind) + f" · {time.strftime('%Y-%m-%d', time.gmtime())}"

    fields = []
    for r in runs:
        base = r["name"].replace("-backfill", "")
        name = TITLES.get(base, base) + (" (history)" if r["name"].endswith("-backfill") else "")
        duration = (r["finished"] or r["started"]) - r["started"]
        if r["ok"]:
            value = f"✅ {_n(r['rows'])} rows · {duration} s\n{esc(r['message'] or '')}"
        else:
            value = f"❌ **Error**\n{esc(r['message'] or '')}"
        fields.append({"name": name, "value": value[:1024], "inline": False})

    c = status["counts"]
    fields.append({
        "name": "Data",
        "value": (f"Tracking **{_n(c.get(f'Tracked (under ${config.SCOPE_MAX_PRICE:g})'))}** stocks · "
                  f"price days {_n(c.get('Price days'))} · latest trading day {_date(c.get('Latest price day'))}\n"
                  f"Database {status['db_mb']} MB · free disk {status['disk_free_gb']} GB ({status['disk_used_pct']}% used)"),
        "inline": False,
    })
    embeds = [{
        "title": title,
        "url": f"{config.PUBLIC_URL}/system",
        "color": RED if failed else GREEN,
        "fields": fields[:25],
        "footer": {"text": "Pennystock Tool · System"},
    }]

    # Latest open-market insider buys: filed on the latest SEC day
    last_day = c.get("Latest SEC day")
    buys = [b for b in queries.insider_buys(days=14, limit=300) if last_day and b["filed"] == last_day]
    if buys:
        buys.sort(key=lambda b: (b["cluster"], b["value"]), reverse=True)
        lines = []
        for b in buys[:12]:
            cluster = " 🔷 cluster" if b["cluster"] else ""
            lines.append(
                f"**{esc(b['ticker'])}** {_price(b['last_close'])}{cluster} · {esc(b['owner_name'])} ({esc(b['role'])}) "
                f"bought {_n(b['shares'])} shares at {_price(b['price'])} = **{_usd(b['value'])}** · {_date(b['tx_date'])}"
            )
        more = f"\n… and {len(buys) - 12} more" if len(buys) > 12 else ""
        embeds.append({
            "title": f"🔎 Open-market insider buys · filed {_date(last_day)} · {len(buys)}",
            "url": f"{config.PUBLIC_URL}/insiders?days=7",
            "description": ("\n".join(lines) + more + "\n\n*Raw data, not a signal. Insider buys are shown as extra information (👥) in Tenbagger Screen signals.*")[:4096],
            "color": BLUE,
        })

    if status["disk_used_pct"] >= 80:
        embeds.append({"title": "⚠️ Disk space running low", "color": YELLOW,
                       "description": f"{status['disk_used_pct']}% of the disk is in use."})

    content = "❗ There were errors in the collection." if failed else ""
    return content, embeds


def test_message() -> dict:
    """A test message to every channel of every configured service. Returns the state by service and channel."""
    result = {}
    own = {
        "discord": {"top": config.DISCORD_WEBHOOK_TOP, "buy": config.DISCORD_WEBHOOK_BUY, "sell": config.DISCORD_WEBHOOK_SELL},
        "telegram": {"top": config.TELEGRAM_CHAT_TOP, "buy": config.TELEGRAM_CHAT_BUY, "sell": config.TELEGRAM_CHAT_SELL,
                     "system": config.TELEGRAM_CHAT_SYSTEM},
    }
    for service, func in SERVICES.items():
        for channel, (label, desc) in CHANNELS.items():
            key = f"{service}:{channel}"
            ready = _url(channel) if service == "discord" else (config.TELEGRAM_BOT_TOKEN.strip() and _chat(channel))
            if not ready:
                result[key] = "not configured"
                continue
            if channel in own[service] and not (own[service][channel] or "").strip():
                result[key] = "no separate address, messages go to the main channel"
                continue
            try:
                func(channel, embeds=[{
                    "title": f"✅ Pennystock Tool is connected: {label}",
                    "description": "This channel receives: " + desc,
                    "url": config.PUBLIC_URL,
                    "color": GREEN,
                }])
                result[key] = "OK"
                time.sleep(0.5)
            except NotifyError as e:
                result[key] = f"ERROR: {e}"
    return result
