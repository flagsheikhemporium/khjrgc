# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Pennystock Tool dashboard web application."""

import hmac
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import auth, config
from .db import init_db

BASE_DIR = Path(__file__).resolve().parent

# Ensure correct file types even if the server has no /etc/mime.types
import mimetypes  # noqa: E402

mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/javascript", ".js")



@asynccontextmanager
async def _lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _utc(ts):
    if not ts:
        return ""
    import datetime as _dt
    return _dt.datetime.fromtimestamp(int(ts), _dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


from .fmt import num as _int, usd as _usd  # noqa: E402


def _price(value):
    if value is None:
        return "–"
    v = float(value)
    decimals = 2 if v >= 1 else 4 if v < 0.1 else 3
    return f"${v:.{decimals}f}"


def _pct(value):
    if value is None:
        return "–"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.1f}%"


def _date(value):
    if not value or len(str(value)) < 10:
        return value or "–"
    s = str(value)
    return s[:10]


from . import __version__  # noqa: E402

templates.env.globals["app_version"] = __version__

from .filters import qs as _qs  # noqa: E402

templates.env.globals["qs"] = _qs

from .metrics import form_name as _form_name  # noqa: E402

templates.env.filters.update(
    utc=_utc, num=_int, usd=_usd, price=_price, pct=_pct, date=_date, form_name=_form_name,
)

LOGIN_ERROR = "Sign-in failed. Check your details and try again in a moment."

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
    "object-src 'none'; frame-src https://s.tradingview.com https://www.tradingview.com"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    h = response.headers
    h["Content-Security-Policy"] = CSP
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    h["Cross-Origin-Opener-Policy"] = "same-origin"
    h["Cross-Origin-Resource-Policy"] = "same-origin"
    h["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    h["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/static/"):
        # "private": a proxy such as Cloudflare does not cache the file, but the browser may
        h["Cache-Control"] = "private, max-age=3600"
    else:
        h["Cache-Control"] = "no-store"
    return response


def client_ip(request: Request) -> str:
    # The app listens on 127.0.0.1 only, so requests come only from a local proxy or an SSH tunnel.
    # The Cloudflare header is trusted only when the setting says so: behind any other proxy a visitor could forge it.
    ip = request.headers.get("cf-connecting-ip") if config.BEHIND_CLOUDFLARE else None
    if ip:
        return ip.strip()[:64]
    return request.client.host if request.client else "unknown"


def current_session(request: Request):
    return auth.get_session(request.cookies.get(config.SESSION_COOKIE))


def _set_cookie(response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        path="/",
        secure=config.COOKIE_SECURE,
        httponly=True,
        samesite="strict",
    )


def _login_page(request: Request, error: str = "", status_code: int = 200):
    token = secrets.token_urlsafe(32)
    response = templates.TemplateResponse(
        request, "login.html", {"csrf": token, "error": error}, status_code=status_code
    )
    _set_cookie(response, config.LOGIN_CSRF_COOKIE, token, 900)
    return response


# ---------- routes ----------

@app.get("/healthz", include_in_schema=False)
def healthz():
    return PlainTextResponse("ok")


@app.get("/robots.txt", include_in_schema=False)
def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


@app.get("/login")
def login_get(request: Request):
    if current_session(request):
        return RedirectResponse("/", status_code=303)
    return _login_page(request)


@app.post("/login")
def login_post(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    code: str = Form(""),
    csrf: str = Form(""),
):
    cookie_token = request.cookies.get(config.LOGIN_CSRF_COOKIE, "")
    if not cookie_token or not csrf or not hmac.compare_digest(cookie_token, csrf):
        return _login_page(request, LOGIN_ERROR, 400)

    ip = client_ip(request)
    user_id, reason = auth.authenticate(username[:64], password[:1024], code[:16], ip)
    if user_id is None:
        auth.audit("login-fail", f"ip={ip} user={username[:64]} reason={reason}")
        return _login_page(request, LOGIN_ERROR, 401)

    auth.audit("login-ok", f"ip={ip} user={username[:64]}")
    token = auth.create_session(user_id)
    response = RedirectResponse("/", status_code=303)
    _set_cookie(response, config.SESSION_COOKIE, token, config.SESSION_MAX_SECONDS)
    response.delete_cookie(config.LOGIN_CSRF_COOKIE, path="/", secure=config.COOKIE_SECURE, httponly=True, samesite="strict")
    return response


@app.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    session = current_session(request)
    if session and csrf and hmac.compare_digest(session["csrf_token"], csrf):
        auth.delete_session(request.cookies.get(config.SESSION_COOKIE))
        auth.audit("logout", f"user={session['username']}")
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(config.SESSION_COOKIE, path="/", secure=config.COOKIE_SECURE, httponly=True, samesite="strict")
    return response


def _page(request: Request, template: str, active: str, **context):
    """A page that requires sign-in. Returns a redirect to sign-in if there is no session."""
    session = current_session(request)
    if not session:
        return RedirectResponse("/login", status_code=303)
    from . import filters
    return templates.TemplateResponse(
        request,
        template,
        {"username": session["username"], "csrf": session["csrf_token"], "active": active,
         "scope_max": config.SCOPE_MAX_PRICE, "watched_ciks": filters.watched_set(), "mood_now": _mood_now(),
         **context},
    )


def _mood_now():
    """Fear & greed meter of the sidebar. An error does not break the page."""
    from . import mood
    try:
        return mood.latest()
    except Exception:   # noqa: BLE001
        return None


@app.get("/")
def home(request: Request):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters, queries, strategy
    buys = queries.insider_buys(days=30, limit=50000)
    companies = queries.companies_with_buys(buys)
    # Best candidates now: today's Tenbagger Screen list (signals first, then near misses)
    candidates = filters.gems("X", "all", "all", "score", "desc")["rows"][:8]
    from . import views
    sl = views.signal_list("all", "X")
    wl = filters.watchlist("added", "desc")
    movers = sorted((r for r in wl["rows"] if r["change_pct"] is not None),
                    key=lambda r: abs(r["change_pct"]), reverse=True)[:6]
    return _page(
        request, "home.html", "home",
        o=queries.overview(),
        buys_count=len(buys),
        companies=companies[:8],
        company_count=len(companies),
        cluster_count=sum(1 for c in companies if c["cluster"]),
        candidates=candidates, movers=movers, wl=wl,
        validated=True, exit_rule=strategy.EXITS["E"]["label"],
        sig=sl["compare"], sig_open=sl["stats"]["open"], aiov=_ai_overview(), focus=_focus(), lesson=_lesson(),
    )


def _lesson(theme=None):
    """Lesson of the day from great investors (changes daily)."""
    from . import quotes
    return quotes.of_day(theme=theme)


def _focus():
    """Home page "Research these first": warnings on open signals and the watchlist. An error does not break the home page."""
    from . import intel
    from .db import db as _db
    try:
        with _db() as conn:
            return intel.focus_list(conn)
    except Exception:   # noqa: BLE001
        return None


def _ai_overview():
    """AI section of the home page. An error does not break the home page."""
    from . import ai
    try:
        return ai.overview()
    except Exception:   # noqa: BLE001
        return None


def _dir(value: str) -> str:
    return "asc" if value == "asc" else "desc"


@app.get("/insiders")
def insiders(request: Request, days: int = 30, band: str = "all", cluster: int = 0, senior: int = 0,
             clean: int = 0, minval: str = "0", sort: str = "date", dir: str = "desc"):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters
    days = days if days in (7, 30, 90, 365) else 30
    band = filters.pick(band, filters.BANDS, "all")
    minval = filters.pick(minval, filters.MIN_VALUES, "0")
    sort = filters.pick(sort, filters.INSIDER_SORTS, "date")
    params = {"days": days, "band": band, "cluster": int(bool(cluster)), "senior": int(bool(senior)),
              "clean": int(bool(clean)), "minval": minval, "sort": sort, "dir": _dir(dir)}
    res = filters.insiders(days, band, bool(cluster), bool(senior), bool(clean), minval, sort, params["dir"])
    return _page(
        request, "insiders.html", "insiders", params=params, days=days,
        buys=res["buys"][:300], buys_total=len(res["buys"]),
        companies=res["companies"][:150], company_total=len(res["companies"]),
        cluster_total=res["cluster_total"], value_total=res["value_total"],
        bands=filters.BANDS, min_values=filters.MIN_VALUES,
    )


@app.get("/companies")
def companies(request: Request, view: str = "all", sort: str = "clean", dir: str = "desc", page: int = 1,
              band: str = "all", q: str = "", insider: int = 0, flag: str = ""):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters, metrics
    view = filters.pick(view, filters.COMPANY_VIEWS, "all")
    sort = filters.pick(sort, filters.COMPANY_SORTS, "clean")
    band = filters.pick(band, filters.BANDS, "all")
    flag = flag if flag in metrics.FLAG_INFO else ""
    page = max(1, min(page, 1000))
    q = q.strip()[:40]
    params = {"view": view, "sort": sort, "dir": _dir(dir), "band": band, "q": q,
              "insider": int(bool(insider)), "flag": flag}
    data = filters.companies(view, band, q, bool(insider), flag, sort, params["dir"], page)
    return _page(request, "companies.html", "companies", data=data, params=params, page=page,
                 bands=filters.BANDS, views=filters.COMPANY_VIEWS,
                 flag_options=[(k, v[1], v[0]) for k, v in metrics.FLAG_INFO.items()])


@app.get("/c/{cik}")
def company(request: Request, cik: int, s: int = 0):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters, queries, strategy, views
    if not 0 < cik < 10**10:
        return _page(request, "notfound.html", "companies")
    detail = queries.company_detail(cik)
    sigs = views.company_signals(cik)
    if detail is None and not sigs:
        return _page(request, "notfound.html", "companies")
    selected = next((x for x in sigs if x["id"] == s), None)
    ov = None if selected else views.company_now(cik)
    from . import intel
    intel_data = intel.company(cik)
    return _page(request, "company.html", "companies", d=detail or {"m": None, "info": {}, "filings": [],
                 "trades": [], "cik": cik, "edgar_url": "", "profile": {}, "website": None, "research": [], "ticker": None}, sigs=sigs, sel=selected, ov=ov,
                 event_label=strategy.EVENT_LABEL, kind_label=strategy.KIND_LABEL,
                 is_watched=filters.watched(cik), intel=intel_data)


@app.post("/watchlist/{cik}")
def watch_toggle(request: Request, cik: int, csrf: str = Form(""), back: str = Form("")):
    session = current_session(request)
    if not session or not csrf or not hmac.compare_digest(session["csrf_token"], csrf):
        return RedirectResponse("/login", status_code=303)
    from . import filters
    if 0 < cik < 10**10:
        filters.toggle_watch(cik)
    target = back if back.startswith("/") and not back.startswith("//") else f"/c/{cik}"
    return RedirectResponse(target, status_code=303)


@app.get("/watchlist")
def watchlist_page(request: Request, sort: str = "added", dir: str = "desc", tag: str = ""):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters
    sort = filters.pick(sort, filters.WATCH_SORTS, "added")
    tag = tag if tag in filters.WATCH_TAGS else ""
    params = {"sort": sort, "dir": _dir(dir), "tag": tag}
    return _page(request, "watchlist.html", "watchlist", wl=filters.watchlist(sort, params["dir"], tag),
                 params=params, tags=filters.WATCH_TAGS)


@app.post("/watchlist/{cik}/note")
def watch_note(request: Request, cik: int, csrf: str = Form(""), tag: str = Form(""), note: Optional[str] = Form(None)):
    session = current_session(request)
    if not session or not csrf or not hmac.compare_digest(session["csrf_token"], csrf):
        return RedirectResponse("/login", status_code=303)
    from . import filters
    filters.update_watch(cik, tag, note)
    return RedirectResponse(f"/watchlist#w{cik}", status_code=303)


@app.get("/search")
def search(request: Request, q: str = ""):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters
    results = filters.search(q)
    exact = [r for r in results if (r["ticker"] or "").upper() == q.strip().upper()]
    if len(exact) == 1:
        return RedirectResponse(f"/c/{exact[0]['cik']}", status_code=303)
    return _page(request, "search.html", "", q=q.strip()[:40], results=results)


@app.get("/api/c/{cik}/chart")
def company_chart(request: Request, cik: int, s: int = 0):
    if not current_session(request):
        return JSONResponse({"error": "sign in"}, status_code=401)
    from . import views
    return JSONResponse(views.chart_data(cik, s or None))


@app.post("/signals/{sid}/journal")
def journal(request: Request, sid: int, csrf: str = Form(""), took: str = Form(""),
            price: str = Form(""), note: str = Form("")):
    session = current_session(request)
    if not session or not csrf or not hmac.compare_digest(session["csrf_token"], csrf):
        return RedirectResponse("/login", status_code=303)
    from . import views
    cik = views.signal_cik(sid)
    if cik is None:
        return RedirectResponse("/signals", status_code=303)
    try:
        price_val = float(price.replace(",", ".")) if price.strip() else None
    except ValueError:
        price_val = None
    took_val = 1 if took == "yes" else 0 if took == "no" else None
    views.save_journal(sid, took_val, price_val, note)
    return RedirectResponse(f"/c/{cik}?s={sid}#journal", status_code=303)


@app.get("/screen")
@app.get("/backtest")
@app.get("/paper")
def removed_pages(request: Request):
    """Retired pages redirect to signals."""
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    return RedirectResponse("/signals", status_code=303)


@app.get("/signals")
def signals_page(request: Request, status: str = "all", sort: str = "date", dir: str = "desc",
                 track: str = "X", price: str = "all", regime: str = "all", extra: str = "all"):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters, signals, strategy, tracks, views
    status = status if status in ("all", "open", "closed") else "all"
    track = filters.pick(track, ("TOP", "BUY", "X"), "X")
    sort = filters.pick(sort, filters.SIGNAL_SORTS, "date")
    price = filters.pick(price, views.SIGNAL_PRICE, "all")
    regime = filters.pick(regime, views.SIGNAL_REGIME, "all")
    extra = filters.pick(extra, views.SIGNAL_EXTRA, "all")
    params = {"status": status, "sort": sort, "dir": _dir(dir), "track": track, "price": price,
              "regime": regime, "extra": extra}
    sl = views.signal_list(status, track, price, regime, extra)
    sl["rows"] = filters.sort_rows(sl["rows"], filters.SIGNAL_SORTS[sort], params["dir"])
    return _page(request, "signals.html", "signals", sl=sl, status=status, params=params,
                 status_label=signals.STATUS_LABEL, exit_label=strategy.EXIT_LABEL, tracks=tracks.TRACKS,
                 archive=views.archive_list(), rules_version=tracks.RULES_VERSION,
                 f_price=views.SIGNAL_PRICE, f_regime=views.SIGNAL_REGIME,
                 f_extra=views.SIGNAL_EXTRA, lesson=_lesson("patience"))


@app.get("/gems")
def gems_page(request: Request, track: str = "X", view: str = "", band: str = "all",
              sort: str = "score", dir: str = "desc"):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import filters, tracks
    track = "X"
    # The screen also shows near misses by default (FCF > 0 and P/B < 1)
    view = filters.pick(view, filters.GEM_VIEWS, "all")
    band = filters.pick(band, filters.BANDS, "all")
    sort = filters.pick(sort, filters.GEM_SORTS, "score")
    params = {"track": track, "view": view, "band": band, "sort": sort, "dir": _dir(dir)}
    g = filters.gems(track, view, band, sort, params["dir"])
    return _page(request, "gems.html", "gems", g=g, params=params, tracks=tracks.TRACKS, views=filters.GEM_VIEWS,
                 bands=filters.BANDS, ti=tracks.TRACKS[track])


@app.get("/calendar")
def calendar_page(request: Request):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import intel
    return _page(request, "calendar.html", "calendar", cal=intel.calendar_page())


@app.get("/mood")
def mood_page(request: Request):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import mood, quotes
    data = mood.page()
    return _page(request, "mood.html", "mood", md=data, test=mood.TEST,
                 quote=quotes.for_level(data["key"] if data else "neutral"))


def _learn_ctx():
    """Shared data of the Learning Centre: topics in study-path order and a map of old /learn#anchor links
    (anchor -> topic page), so that every link redirects to the right page."""
    from . import glossary, quotes
    order = [gid for gid, _t in glossary.PATH]
    groups = sorted(glossary.GROUPS, key=lambda g: order.index(g["id"]) if g["id"] in order else len(order))
    learn_map = {"investor-lessons": "lessons"}
    for g in groups:
        learn_map[g["id"]] = g["id"]
        for t in g["terms"]:
            learn_map[t["id"]] = g["id"]
    for q in quotes.QUOTES:
        learn_map["lesson-" + q[0]] = "lessons"
    return groups, dict(glossary.PATH), learn_map


@app.get("/learn")
def learn(request: Request):
    from . import quotes
    groups, path_text, learn_map = _learn_ctx()
    return _page(request, "learn.html", "learn", groups=groups, path_text=path_text, learn_map=learn_map,
                 n_terms=sum(len(g["terms"]) for g in groups), n_quotes=len(quotes.QUOTES))


@app.get("/learn/lessons")
def learn_lessons(request: Request):
    from . import quotes
    groups, _p, _m = _learn_ctx()
    return _page(request, "learn_lessons.html", "lessons", groups=groups, lessons=quotes.all_by_theme(),
                 investors=quotes.INVESTORS)


@app.get("/learn/{gid}")
def learn_group(request: Request, gid: str):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    groups, path_text, _m = _learn_ctx()
    ids = [g["id"] for g in groups]
    if gid not in ids:
        return RedirectResponse("/learn", status_code=303)
    i = ids.index(gid)
    return _page(request, "learn_group.html", "learn", groups=groups, g=groups[i], path_text=path_text,
                 prev=groups[i - 1] if i > 0 else None, next=groups[i + 1] if i + 1 < len(groups) else None)


@app.get("/system")
def system(request: Request):
    if not current_session(request):
        return RedirectResponse("/login", status_code=303)
    from . import jobs, queries
    return _page(request, "system.html", "system", s=jobs.status(), collectors=queries.COLLECTORS)
