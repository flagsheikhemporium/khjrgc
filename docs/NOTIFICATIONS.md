# Notifications: Discord or Telegram

Use either one, both or neither. The app only sends; nobody can control it through a chat. Do [INSTALL.md](INSTALL.md) steps 1-5 first.

**A webhook address and a bot token are passwords.** Anyone who has one can post in its name. Paste them only into
`/etc/pennystock/pennystock.env` on your server.

## Discord

1. In Discord press **+** and create your own server (*Create My Own > For me and my friends*). Do not invite anyone.
2. Create a text channel, for example `#signals`.
3. Channel settings (gear) > **Integrations > Webhooks > New Webhook > Copy Webhook URL**.
4. On the server open the settings:

```bash
sudo nano /etc/pennystock/pennystock.env
```

5. Paste the address after `PENNYSTOCK_DISCORD_WEBHOOK_SIGNALS=`. Save with Ctrl+O, Enter, Ctrl+X.
6. Optional: own channels with their own webhooks, see the table below.
7. Go to **Test** below.

## Telegram

1. In Telegram open **@BotFather** (with the blue tick), send `/newbot`, and choose a name and a username ending in `bot`.
   BotFather answers with the token. It looks like `123456789:AA...`.
2. Open your new bot and press **Start**, or send it any message. A bot cannot write to you before this.
3. Find your chat id. Run this on your server and paste the token when asked; it is not shown or saved:

```bash
read -rsp "Bot token: " T; echo; printf 'url = "https://api.telegram.org/bot%s/getUpdates"\n' "$T" | curl -s -K - | python3 -c 'import json,sys; [print(c["id"], c["type"], c.get("title") or c.get("first_name","")) for c in {m["chat"]["id"]: m["chat"] for u in json.load(sys.stdin).get("result",[]) for m in [u.get("message") or u.get("channel_post") or u.get("my_chat_member")] if m}.values()]'; unset T
```

   It prints a line such as `987654321 private Jane`. The number is your chat id. If nothing is printed, send the bot another message and try again.
   Do not use "get my id" bots or websites that ask for your token.

4. Open the settings and fill in `PENNYSTOCK_TELEGRAM_BOT_TOKEN=` and `PENNYSTOCK_TELEGRAM_CHAT_ID=`:

```bash
sudo nano /etc/pennystock/pennystock.env
```

5. Go to **Test** below.

**Group or channel instead of a private chat:** add the bot to a private group, or to a private channel as an administrator with only the
right to post messages. Write a message there and run the command above again. Their ids are negative numbers (`-100...`); include the minus sign.
In a group the message must start with `/`, for example `/start`, because bots do not see other messages.
In BotFather, `/setjoingroups` > *Disable* stops others from adding your bot to their groups.

## Test

```bash
sudo systemctl restart pennystock && sudo pennystock-cli notify-test
```

Each channel you configured is listed with its result, and a test message arrives in the chat.

| Result | Meaning |
|---|---|
| HTTP 401 or 404 | The webhook or token is wrong or has been deleted. Copy it again, without spaces |
| HTTP 400 (Telegram) | The chat id is wrong, or you have not pressed **Start** |
| HTTP 403 (Telegram) | The bot is blocked or is not a member of the chat |
| not configured | The setting is empty. Fine if you do not use it |

## Which message goes where

| Message | Discord setting `PENNYSTOCK_DISCORD_WEBHOOK_` | Telegram setting `PENNYSTOCK_TELEGRAM_` |
|---|---|---|
| Main channel: summaries, calendar, risk warnings | `SIGNALS` | `CHAT_ID` |
| New Top signals (P/B below 0.5) | `TOP` | `CHAT_TOP` |
| New Buy signals | `BUY` | `CHAT_BUY` |
| Sell levels, delistings, invalidations | `SELL` | `CHAT_SELL` |
| Collection reports and data quality | `SYSTEM` | `CHAT_SYSTEM` |

If `TOP`, `BUY` or `SELL` is empty, those messages go to the main channel. `SYSTEM` messages go to Telegram's main chat when
`CHAT_SYSTEM` is empty; in Discord they are sent only if `SYSTEM` is set.

The fear & greed gauge and AI summaries are never sent.
