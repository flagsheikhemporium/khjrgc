#!/usr/bin/env bash
# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
# Pennystock Tool: installs and updates. Usage: sudo bash deploy/install.sh
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP_DIR=/opt/pennystock
DATA_DIR=/var/lib/pennystock
ETC_DIR=/etc/pennystock

if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo: sudo bash $0"
    exit 1
fi

step() { echo; echo "=== $1 ==="; }
fail() { echo; echo "ERROR: $1"; exit 1; }

step "1/8 Required packages"
command -v apt-get >/dev/null || fail "this installer needs Debian or Ubuntu (apt)"
apt-get update -qq
apt-get install -y python3-venv curl iproute2 >/dev/null
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || fail "Python 3.11 or newer is required (Debian 12+, Ubuntu 24.04+)"

step "2/8 Service user pennystock"
if ! id pennystock >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA_DIR" --no-create-home --shell /usr/sbin/nologin pennystock
fi

step "3/8 Directories and permissions"
install -d -m 755 -o root -g root "$APP_DIR"
install -d -m 700 -o pennystock -g pennystock "$DATA_DIR"
install -d -m 750 -o root -g pennystock "$ETC_DIR"
if [ ! -f "$ETC_DIR/pennystock.env" ]; then
    install -m 640 -o root -g pennystock "$SRC/deploy/pennystock.env.example" "$ETC_DIR/pennystock.env"
fi

step "4/8 Code"
rm -rf "$APP_DIR/pennystock.new"
cp -r "$SRC/pennystock" "$APP_DIR/pennystock.new"
find "$APP_DIR/pennystock.new" -name '__pycache__' -type d -prune -exec rm -rf {} +
install -m 644 "$SRC/requirements.txt" "$APP_DIR/requirements.txt"
rm -rf "$APP_DIR/pennystock.old"
if [ -d "$APP_DIR/pennystock" ]; then
    mv "$APP_DIR/pennystock" "$APP_DIR/pennystock.old"
fi
mv "$APP_DIR/pennystock.new" "$APP_DIR/pennystock"
chown -R root:root "$APP_DIR/pennystock"
chmod -R u=rwX,go=rX "$APP_DIR/pennystock"

step "5/8 Python environment (1-3 min the first time)"
if [ ! -x "$APP_DIR/venv/bin/python" ]; then
    python3 -m venv "$APP_DIR/venv"
fi
"$APP_DIR/venv/bin/pip" install --quiet --disable-pip-version-check --upgrade pip
"$APP_DIR/venv/bin/pip" install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt"
"$APP_DIR/venv/bin/python" -m compileall -q "$APP_DIR/pennystock" >/dev/null || true
chown -R root:root "$APP_DIR/venv"

step "6/8 Maintenance command and database"
install -m 755 -o root -g root "$SRC/deploy/pennystock-cli" /usr/local/bin/pennystock-cli
/usr/local/bin/pennystock-cli init
/usr/local/bin/pennystock-cli selftest || fail "selftest failed"

step "7/8 Services and timers"
for unit in pennystock.service pennystock-daily.service pennystock-daily.timer pennystock-backfill.service pennystock-ai.service pennystock-ai.timer; do
    install -m 644 -o root -g root "$SRC/deploy/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable pennystock >/dev/null 2>&1
systemctl enable --now pennystock-daily.timer >/dev/null 2>&1
# AI analysis runs separately, after Google's daily quota has been reset
systemctl enable --now pennystock-ai.timer >/dev/null 2>&1 || echo "NOTE: pennystock-ai.timer did not start (systemctl status pennystock-ai.timer)"
systemctl restart pennystock
echo "Next collection run: $(systemctl show pennystock-daily.timer -p NextElapseUSecRealtime --value)"
echo "Next AI run: $(systemctl show pennystock-ai.timer -p NextElapseUSecRealtime --value)"

if ! grep -q '^PENNYSTOCK_SEC_USER_AGENT=..' "$ETC_DIR/pennystock.env"; then
    echo "NOTE: PENNYSTOCK_SEC_USER_AGENT is missing from $ETC_DIR/pennystock.env (SEC collectors will not work)"
fi
if ! grep -q '^PENNYSTOCK_MASSIVE_API_KEY=..' "$ETC_DIR/pennystock.env"; then
    echo "NOTE: PENNYSTOCK_MASSIVE_API_KEY is missing from $ETC_DIR/pennystock.env (the price collector will not work)"
fi

step "8/8 Checks"
ok=0
for _ in $(seq 1 30); do
    if curl -fsS http://127.0.0.1:8000/healthz >/dev/null 2>&1; then ok=1; break; fi
    sleep 1
done
[ "$ok" -eq 1 ] || { journalctl -u pennystock -n 40 --no-pager; fail "the application did not start"; }

check() {
    local path="$1" expected="$2" got
    got="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:8000$path")"
    if [ "$got" = "$expected" ]; then
        echo "OK    $path -> $got"
    else
        echo "ERROR $path -> $got (expected $expected)"
        ok=0
    fi
}
check /healthz 200
check /login 200
check / 303
check /system 303
check /insiders 303
check /learn 303
check /companies 303
check /c/1 303
check /signals 303
check /gems 303
check /watchlist 303
check /calendar 303
check /mood 303
check "/search?q=a" 303
check /api/c/1/chart 401
check /static/app.js 200
check /static/vendor/lightweight-charts.js 200
check /docs 404
check /openapi.json 404

css_type="$(curl -s -o /dev/null -w '%{http_code} %{content_type}' http://127.0.0.1:8000/static/style.css)"
case "$css_type" in
    "200 text/css"*) echo "OK    /static/style.css -> $css_type" ;;
    *) echo "ERROR /static/style.css -> $css_type (expected 200 text/css)"; ok=0 ;;
esac

if curl -sI http://127.0.0.1:8000/login | grep -qi '^content-security-policy:'; then
    echo "OK    security headers"
else
    echo "ERROR security headers are missing"; ok=0
fi

if ss -tlpn | grep ':8000 ' | grep -q '127.0.0.1:8000'; then
    echo "OK    listens on 127.0.0.1:8000 only"
else
    echo "ERROR the application does not listen on the right address"; ok=0
fi

echo
if [ "$ok" -eq 1 ]; then
    echo "INSTALLATION COMPLETE"
else
    fail "a check failed"
fi
