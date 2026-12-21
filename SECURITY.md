# Security

## Reporting a problem

Please do not open a public issue for a vulnerability. Use **Security > Report a vulnerability** on the GitHub page of the
repository. (Maintainers: turn it on in *Settings > Security > Private vulnerability reporting*.)
Never include real keys, webhook addresses or tokens in a report.

## How the app is protected

- Listens on `127.0.0.1:8000` only. The installer checks this and fails if it is not so.
- Passwords hashed with Argon2, mandatory TOTP two-factor codes that work once, account lock and per-address attempt limits.
- Sessions expire after 1 hour idle and 12 hours in total. CSRF protection, strict Content Security Policy, no third-party scripts.
- Runs as its own user without a shell, in a systemd sandbox that can write only to `/var/lib/pennystock`.
- Outgoing requests go only to the services listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Your contact details go to
  the SEC only, because it requires them.
- Discord and Telegram are send-only. Their addresses are validated, and secrets are removed from error messages.

## Your part

1. **Never open port 8000** to the internet and never change the address to `0.0.0.0`. Use an SSH tunnel or Cloudflare Tunnel + Access.
2. Keep secrets only in `/etc/pennystock/pennystock.env`. Not in the repository, a chat, a screenshot or an issue.
3. Use SSH keys, turn off password sign-in, and turn on automatic security updates ([docs/INSTALL.md](docs/INSTALL.md)).
4. Set `PENNYSTOCK_BEHIND_CLOUDFLARE=1` **only** behind a Cloudflare Tunnel. With any other proxy a visitor could forge that
   header and get around the attempt limit.
5. Back up the database somewhere safe. It holds your password hash and 2FA secret, so treat the copy as a secret.

## If a secret leaks

Deleting a commit or a message is not enough: assume the secret has been copied, and replace it.

| Secret | What to do |
|---|---|
| Discord webhook | Channel settings > Integrations > Webhooks > delete it, create a new one |
| Telegram bot token | @BotFather > `/revoke`, choose the bot, use the new token |
| Massive or Gemini key | Delete the key in the service and create a new one |
| App password | `sudo pennystock-cli reset-password NAME` and `sudo pennystock-cli logout-all` |
| 2FA secret or database copy | Also `sudo pennystock-cli reset-totp NAME` |

Then update `/etc/pennystock/pennystock.env` and run `sudo systemctl restart pennystock`.


---

📡 free trading signals — daily picks → [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
