# Installation on a server

Time: about an hour of your own work, after which the first history download runs by itself for several hours.
Copy one box at a time. Text in CAPITALS is for you to replace.

## 1. Get a server

Any provider works. Choose **Debian 13** (or Debian 12 / Ubuntu 24.04), 1-2 GB of memory and at least 20 GB of disk, and add your **SSH key** when you
create it. If you do not have a key, make one on your own computer (Linux, macOS or Windows PowerShell):

```bash
ssh-keygen -t ed25519
```

Press Enter for the default location and choose a passphrase. Give the provider the contents of `id_ed25519.pub`. The file
without `.pub` is private: never share it.

## 2. Secure the server

Sign in as root (`ssh root@SERVER-IP`) and update:

```bash
apt-get update && apt-get -y full-upgrade && apt-get install -y sudo ufw unattended-upgrades git
```

Create your own user and give it your SSH key:

```bash
adduser YOURNAME && usermod -aG sudo YOURNAME
```

```bash
install -d -m 700 -o YOURNAME -g YOURNAME /home/YOURNAME/.ssh && install -m 600 -o YOURNAME -g YOURNAME /root/.ssh/authorized_keys /home/YOURNAME/.ssh/authorized_keys
```

**Keep the root window open**, open a second window and check that `ssh YOURNAME@SERVER-IP` and then `sudo whoami` work (answer: `root`).
Only then turn off root and password sign-in:

```bash
printf 'PermitRootLogin no\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n' | sudo tee /etc/ssh/sshd_config.d/10-hardening.conf && sudo sshd -t && sudo systemctl restart ssh
```

Close everything except SSH, and turn on automatic security updates:

```bash
sudo ufw default deny incoming && sudo ufw limit 22/tcp && sudo ufw enable
```

```bash
sudo dpkg-reconfigure -plow unattended-upgrades
```

Check once more in a new window that you can still sign in. If not, undo in the old window with
`sudo rm /etc/ssh/sshd_config.d/10-hardening.conf && sudo systemctl restart ssh`.

## 3. Install the app

```bash
git clone https://github.com/Finland93/pennystock-tool-with-signals.git
```

```bash
cd pennystock-tool-with-signals && sudo bash deploy/install.sh
```

The last line must be `INSTALLATION COMPLETE`. Notes about missing keys are normal at this point.

## 4. Add your settings

1. **Massive key (required):** create a free account at massive.com and copy the API key from the dashboard. The free plan allows
   5 requests a minute and 2 years of history, which is what the app is built for.
2. **SEC contact (required):** your name and e-mail, for example `Jane Doe jane@example.com`. The SEC asks this of every program.
   It is sent to the SEC only.
3. **Gemini key (optional):** aistudio.google.com > *Get API key*. Do not connect billing, so that it stays free. Only public
   annual reports are sent, but on the free tier Google may use the text to develop its services.
4. **Discord or Telegram (optional):** [NOTIFICATIONS.md](NOTIFICATIONS.md).

Open the settings file, fill in the values straight after the `=` signs, then save with Ctrl+O, Enter, Ctrl+X:

```bash
sudo nano /etc/pennystock/pennystock.env
```

```bash
sudo systemctl restart pennystock
```

## 5. Create your user

You need an authenticator app on your phone (Aegis, Google Authenticator, 1Password or similar).

```bash
sudo pennystock-cli create-user YOURNAME
```

Choose a long password, scan the QR code and type the 6-digit code. The QR code is a secret: do not photograph or share it.

## 6. Fetch the history

```bash
sudo systemctl start --no-block pennystock-backfill
```

This takes several hours because of the free plan's rate limits. Follow it (stop watching with Ctrl+C, the download continues):

```bash
sudo journalctl -fu pennystock-backfill
```

When it has finished, run the first daily collection. From then on it runs by itself at 06:00 UTC:

```bash
sudo systemctl start --no-block pennystock-daily
```

Check the state at any time:

```bash
sudo pennystock-cli status
```

The first run can bring several signals at once, because every company that passes today is new to the app. After that, signals are rare.

## 7. Open the dashboard

### Option A: SSH tunnel (simplest and safest)

On **your own computer**, leave this running:

```bash
ssh -N -L 8000:127.0.0.1:8000 YOURNAME@SERVER-IP
```

Open http://localhost:8000 in your browser and sign in. No port is open to the internet. Use Chrome, Edge or Firefox: Safari does
not accept secure cookies on plain `localhost`, so it needs option B.

### Option B: your own domain through Cloudflare

For access from a phone or without a tunnel window. You need a domain in a free Cloudflare account.

1. In Cloudflare, create a **Tunnel**, choose Debian, and run the install command it shows on the server. The command contains a secret token.
2. **Before** adding the address, create an **Access** application (Zero Trust > Access > Applications > Self-hosted) for
   `stocks.YOUR-DOMAIN`, with one *Allow* policy that includes only your own e-mail address.
3. Add a route (public hostname) to the tunnel: `stocks.YOUR-DOMAIN` to `http://localhost:8000`.
4. In `/etc/pennystock/pennystock.env` set `PENNYSTOCK_PUBLIC_URL=https://stocks.YOUR-DOMAIN` and `PENNYSTOCK_BEHIND_CLOUDFLARE=1`,
   then `sudo systemctl restart pennystock`.
5. Open the address in a private window: you must see Cloudflare's sign-in **first** and the app's own sign-in after it.

Do not publish the app without Access in front of it.

## Updating

```bash
cd ~/pennystock-tool-with-signals && git pull && sudo bash deploy/install.sh
```

Your settings and database are kept.

## Backup

Make a consistent copy of the database while the app is running:

```bash
sudo sh -c 'umask 077; python3 -c "import sqlite3; s=sqlite3.connect(\"/var/lib/pennystock/pennystock.sqlite3\"); d=sqlite3.connect(\"/root/pennystock-backup.sqlite3\"); s.backup(d)"'
```

It contains your password hash and 2FA secret: keep it private. Note your keys in a password manager, not in the backup.

## Troubleshooting

| Problem | Try |
|---|---|
| `INSTALLATION COMPLETE` does not appear | Read the line that starts with `ERROR`. Log: `sudo journalctl -u pennystock -n 50` |
| Sign-in page does not open | Is the tunnel window open? On the server: `systemctl status pennystock` |
| Sign-in returns to the same page | Use Chrome, Edge or Firefox, and `localhost`, not `127.0.0.1` |
| Code is refused | Check that the clocks of the phone and the server (`timedatectl`) are right. Each code works once |
| Account locked | Wait, or `sudo pennystock-cli unlock YOURNAME` |
| Forgot the password or lost the phone | `sudo pennystock-cli reset-password YOURNAME`, `sudo pennystock-cli reset-totp YOURNAME` |
| No prices | `sudo pennystock-cli collect prices` and read the error; usually the Massive key |
| No filings or figures | `PENNYSTOCK_SEC_USER_AGENT` must contain a name and an e-mail |
| No messages | `sudo pennystock-cli notify-test` |
| No signals | Often correct: few companies pass. `sudo pennystock-cli k10-why TICKER 2026-12` explains one company |
| Data quality shows red | Normal before the first history download. Afterwards read the *System* page |

## Removing everything

```bash
sudo systemctl disable --now pennystock pennystock-daily.timer pennystock-ai.timer
```

```bash
sudo rm -rf /opt/pennystock /etc/pennystock /var/lib/pennystock /etc/systemd/system/pennystock* /usr/local/bin/pennystock-cli && sudo userdel pennystock && sudo systemctl daemon-reload
```

The second command permanently deletes the database and your settings.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
