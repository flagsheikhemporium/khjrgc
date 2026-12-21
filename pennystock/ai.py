# free signals: https://194-242-56-10.sslip.io/m/gh
"""AI analysis of the annual report (Google Gemini, FREE tier). EXTRA INFORMATION, does not affect signals.

How quality is ensured:
  1. The source is the company's latest 10-K/20-F and the 10-Q filed after it, cleaned to text.
  2. The AI gets fixed questions (QUESTIONS) and must answer in a fixed JSON format:
     a short answer + a VERBATIM quote from the report + the section name.
  3. The program checks every quote against the source text. If the quote is not found, the answer is not shown
     (the AI cannot make things up unnoticed). Figures for signals always come from the app's own database, never from AI.
  4. The analysis is made once per report, and again only when a new 10-K/10-Q appears.

Security: the key is read from the server's settings file and sent in a header (not in the URL, not in logs).
Only the public SEC report and a generic instruction are sent to Google: no signal data, no email, no name.
On the free tier Google may use the submitted text to develop its services.
"""

import datetime as dt
import json
import re
import time

from . import config
from .db import db
from .fetch import FetchError, get

API = "https://generativelanguage.googleapis.com/v1beta"
PROMPT_VERSION = "ai-2026-11-25"
MAX_CHARS = 600_000          # about 150,000 tokens: faster answers and fits the free tier's per-minute limit
ANNUAL_CHARS = 460_000       # from the annual report (risk factors, MD&A and notes are in the first part)
QUARTER_CHARS = 140_000      # from the latest quarterly report
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; research-client)", "Content-Type": "application/json"}

# (key, question shown on the page, instruction for the AI)
QUESTIONS = [
    ("why_cheap", "Why might the stock be cheap?",
     "What problems does management itself name as the biggest challenges (declining sales, losses, debt, lost customers, industry decline)?"),
    ("debt", "When does debt mature?",
     "Which debt, loans, notes or credit facilities mature within the next 24 months? Give dates and amounts."),
    ("covenants", "Loan covenants",
     "Are there financial covenants, and is the company close to breaching them or did it get waivers?"),
    ("cash_quality", "Quality of cash flow",
     "Is operating cash flow recurring from the core business, or driven by one-time items (asset sales, working capital release, tax refunds)?"),
    ("customers", "Largest customers",
     "Which customers account for a large share of revenue, and how long are the contracts?"),
    ("dilution", "Dilution risk",
     "Is there an at-the-market (ATM) program, shelf registration, warrants, convertible notes or plans to issue shares?"),
    ("going_concern", "Going concern doubt",
     "Is there substantial doubt about the ability to continue as a going concern, or liquidity warnings?"),
    ("plans", "Management's plans",
     "What does management plan: buybacks, dividends, asset sales, cost cuts, refinancing, strategic review or sale of the company?"),
    ("catalysts", "Possible catalysts for a rise",
     "What concrete events could increase the value (contracts, asset sales, debt repayment, new products, sale of company)?"),
    ("legal", "Lawsuits and regulators",
     "Are there material lawsuits, investigations or regulatory actions?"),
    ("related", "Related-party transactions",
     "Are there material related-party transactions with management, directors or large owners?"),
    ("red_flags", "Other warning signs",
     "Any other warning signs: auditor change, material weakness in internal controls, restatements, delayed filings, management turnover?"),
]

SYSTEM = (
    "You are a careful equity analyst reading a US company's SEC filing for a private investor. "
    "Answer ONLY from the provided filing text. Never use outside knowledge. "
    "For every question: write a short, clear answer in plain English (max 2 sentences), "
    "copy ONE exact supporting quote from the filing (verbatim English, 10-40 words, copied character for "
    "character), and name the section (e.g. 'Item 1A Risk Factors', 'Item 7 MD&A', 'Note 8 Debt'). "
    "If the filing does not address the question, set found=false, answer 'Not mentioned in the report.' and leave "
    "quote empty. Do not guess numbers. Then write a summary (max 5 sentences) of why the stock may "
    "be cheap and what matters most, and list 2-4 things to check in the next report (short)."
)


def _schema() -> dict:
    item = {"type": "OBJECT", "properties": {
        "key": {"type": "STRING"}, "found": {"type": "BOOLEAN"}, "answer": {"type": "STRING"},
        "quote": {"type": "STRING"}, "section": {"type": "STRING"}},
        "required": ["key", "found", "answer", "quote", "section"]}
    return {"type": "OBJECT", "properties": {
        "answers": {"type": "ARRAY", "items": item},
        "summary": {"type": "STRING"},
        "watch_next": {"type": "ARRAY", "items": {"type": "STRING"}}},
        "required": ["answers", "summary", "watch_next"]}


# ---------- quote checking ----------

def _norm(text: str) -> str:
    text = text.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = text.replace("—", "-").replace("–", "-").replace(" ", " ")
    text = re.sub(r"[^a-z0-9%$.,'\- ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def quote_ok(quote: str, source_norm: str) -> bool:
    """A quote is accepted if it is found verbatim in the source, or if at least 8 consecutive words
    of it are found (text made from tables can differ in spacing)."""
    q = _norm(quote or "")
    if len(q) < 15:
        return False
    if q in source_norm:
        return True
    words = q.split(" ")
    n = 8 if len(words) >= 8 else len(words)
    hits = sum(1 for i in range(0, len(words) - n + 1) if " ".join(words[i:i + n]) in source_norm)
    return hits >= max(1, (len(words) - n + 1) // 2)


def verify(result: dict, source: str) -> dict:
    """Marks every answer verified=True/False. Answers without a quote (not mentioned) stay visible."""
    src = _norm(source)
    known = {k for k, _q, _e in QUESTIONS}
    out = []
    for a in result.get("answers") or []:
        if a.get("key") not in known:
            continue
        a["answer"] = (a.get("answer") or "").strip()[:400]
        a["quote"] = (a.get("quote") or "").strip()[:600]
        a["section"] = (a.get("section") or "").strip()[:80]
        a["verified"] = bool(a.get("found")) and quote_ok(a["quote"], src)
        out.append(a)
    result["answers"] = out
    result["summary"] = (result.get("summary") or "").strip()[:1200]
    result["watch_next"] = [w.strip()[:200] for w in (result.get("watch_next") or []) if w and w.strip()][:5]
    return result


# ---------- Gemini ----------

def _headers() -> dict:
    return {**HEADERS, "x-goog-api-key": config.GEMINI_API_KEY}


def rank_models(names: list) -> list:
    """Flash models in order: newest stable first, then Flash-Lite as a backup (separate quota).
    No previews and no image, audio or embedding models."""
    full, lite = [], []
    for n in names:
        m = n.split("/")[-1]
        if "flash" not in m or any(x in m for x in ("image", "tts", "audio", "live", "embedding",
                                                   "preview", "exp", "thinking", "8b")):
            continue
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", m)
        ver = float(v.group(1)) if v else 0.0
        (lite if "lite" in m else full).append((-ver, len(m), m))
    return [m for _v, _l, m in sorted(full)] + [m for _v, _l, m in sorted(lite)]


def pick_model(names: list) -> str:
    """Newest stable Flash model (not lite)."""
    ranked = [m for m in rank_models(names) if "lite" not in m]
    return ranked[0] if ranked else "gemini-2.5-flash"


def _models() -> list:
    """Order of attempts: the configured model or newest Flash, then backup models."""
    if config.GEMINI_MODEL:
        return [config.GEMINI_MODEL]
    data = get(f"{API}/models?pageSize=200", headers=_headers(), retries=2, timeout=30)
    models = json.loads(data or b"{}").get("models", [])
    names = [m["name"] for m in models if "generateContent" in (m.get("supportedGenerationMethods") or [])]
    ranked = rank_models(names)
    # Every model has its own free daily quota: more models = more analyses per day
    full = [m for m in ranked if "lite" not in m][:3]
    lite = [m for m in ranked if "lite" in m][:2]
    return (full + lite) or ["gemini-2.5-flash"]


BUSY = ("HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "TimeoutError")


def _call(model: str, body: dict) -> bytes:
    url = f"{API}/models/{model}:generateContent"
    # If the model does not know a setting (HTTP 400), it is left out and the request retried
    fallbacks = [
        lambda b: b["generationConfig"].update(thinkingConfig={"thinkingBudget": 1024}),   # older models
        lambda b: b["generationConfig"].pop("thinkingConfig", None),
        lambda b: (b["generationConfig"].pop("responseSchema", None),
                   b["contents"][0]["parts"][0].update(text=b["contents"][0]["parts"][0]["text"] + (
                       '\n\nReturn JSON: {"answers": [{"key", "found", "answer", "quote", "section"}], '
                       '"summary": "...", "watch_next": ["..."]}'))),
    ]
    while True:
        try:
            # The response arrives only when the analysis is finished: wait at most 15 min
            return get(url, headers=_headers(), retries=1, timeout=900, data=json.dumps(body).encode(),
                       max_bytes=10_000_000)
        except FetchError as e:
            if "HTTP 400" not in str(e) or not fallbacks:
                raise
            fallbacks.pop(0)(body)


QUOTA = "HTTP 429"


def _generate(models: list, text: str, spent: set = None) -> tuple:
    """Returns (result, model used).
    - Congestion (HTTP 503 etc.): two retries after a pause, then the next model.
    - Quota (HTTP 429): may be the per-minute limit, so one retry after 90 s. If it repeats, the model's
      daily quota is full: the model is added to spent (for the whole run) and the next model is tried,
      because every model has its own quota.
    - Other error: stop at once."""
    spent = set() if spent is None else spent
    prompt = ("Questions (answer each, use these keys):\n"
              + "\n".join(f"- {k}: {en}" for k, _fi, en in QUESTIONS)
              + "\n\n=== FILING TEXT START ===\n" + text + "\n=== FILING TEXT END ===")
    last = None
    for model in models:
        if model in spent:
            continue
        quota_hits = 0
        for attempt in range(3):
            body = {"systemInstruction": {"parts": [{"text": SYSTEM}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                                         "responseSchema": _schema(),
                                         # Light thinking: picking quotes does not need long reasoning
                                         "thinkingConfig": {"thinkingLevel": "low"}}}
            try:
                data = _call(model, body)
            except FetchError as e:
                last = e
                if QUOTA in str(e):
                    quota_hits += 1
                    if quota_hits >= 2:
                        spent.add(model)   # daily quota of this model is full
                        break
                    time.sleep(90)         # the per-minute limit clears
                    continue
                if not any(x in str(e) for x in BUSY):
                    raise
                if attempt < 2:
                    time.sleep(60 * (attempt + 1))   # 1 min, then 2 min
                continue
            resp = json.loads(data or b"{}")
            parts = (((resp.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            raw = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            if not raw.strip():
                raise FetchError("empty response (" + str((resp.get("candidates") or [{}])[0].get("finishReason")) + ")")
            return json.loads(raw), model
    if all(m in spent for m in models):
        raise FetchError(f"{QUOTA}: daily quota full for all models ({', '.join(models)})")
    raise FetchError(f"all models congested ({', '.join(models)}): {last}")


# ---------- source text ----------

def _docs(conn, cik: int) -> list:
    """The latest annual report and the latest quarterly report filed after it."""
    annual = conn.execute(
        "SELECT accession, form, filed, primary_doc FROM sub_filings WHERE cik = ? AND form IN "
        "('10-K', '10-K/A', '20-F', '40-F', '10-KT') AND primary_doc IS NOT NULL ORDER BY filed DESC LIMIT 1",
        (cik,)).fetchone()
    if not annual:
        return []
    docs = [dict(annual)]
    q = conn.execute(
        "SELECT accession, form, filed, primary_doc FROM sub_filings WHERE cik = ? AND form IN ('10-Q', '10-Q/A') "
        "AND primary_doc IS NOT NULL AND filed > ? ORDER BY filed DESC LIMIT 1", (cik, annual["filed"])).fetchone()
    if q:
        docs.append(dict(q))
    return docs


def _source(cik: int, docs: list) -> str:
    from .collectors.customers import DOC_URL, html_to_text
    parts = []
    for d in docs:
        raw = get(DOC_URL.format(cik=cik, acc=d["accession"].replace("-", ""), doc=d["primary_doc"]),
                  max_bytes=60_000_000, timeout=120)
        text = trim(html_to_text((raw or b"").decode("utf-8", errors="replace")),
                    ANNUAL_CHARS if not d["form"].startswith("10-Q") else QUARTER_CHARS)
        parts.append(f"=== {d['form']} filed {d['filed']} ===\n{text}")
    full = "\n\n".join(parts)
    return full[:MAX_CHARS]


def trim(text: str, cap: int) -> str:
    """Limits the length. Sections are not cut out, because in many 10-Ks the financial statements with notes (e.g. debt)
    come only after the exhibit list and signatures. A typical small company's 10-K fits entirely.
    Repeating XBRL leftovers (long number series and tags) are removed first, they waste space."""
    text = re.sub(r"\b(?:us-gaap|dei|srt|ifrs-full):[A-Za-z]+\b", " ", text)
    text = re.sub(r"(?:\b\d{4}-\d{2}-\d{2}\b\s*){3,}", " ", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text[:cap]


def _queue(conn) -> list:
    """ONLY open signals, highest scores first. The watchlist and other
    companies are not analysed."""
    order = [r[0] for r in conn.execute(
        "SELECT cik FROM signals WHERE status IN ('waiting', 'open') ORDER BY score DESC, id")]
    seen, out = set(), []
    for c in order:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _pacific_offset(now_utc: dt.datetime) -> int:
    """California's UTC offset in hours (fallback if there is no time zone database).
    Daylight saving: 2nd Sunday of March 2 am – 1st Sunday of November 2 am local time."""
    y = now_utc.year

    def sunday(month, n):
        d = dt.date(y, month, 1)
        return d + dt.timedelta(days=(6 - d.weekday()) % 7, weeks=n - 1)

    start = dt.datetime.combine(sunday(3, 2), dt.time(10), dt.timezone.utc)   # 02:00 PST = 10:00 UTC
    end = dt.datetime.combine(sunday(11, 1), dt.time(9), dt.timezone.utc)     # 02:00 PDT = 09:00 UTC
    return -7 if start <= now_utc < end else -8


def quota_start(now_utc: dt.datetime = None) -> str:
    """Google's free quota resets at midnight in California.
    Returns the start of the current quota day in UTC in the same format as ai_analysis.created,
    so "created >= quota_start()" = analyses of this quota day."""
    now_utc = (now_utc or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        local = now_utc.astimezone(ZoneInfo("America/Los_Angeles"))
        start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.timezone.utc)
    except Exception:  # noqa: BLE001 - no tzdata: calculate it ourselves
        off = dt.timedelta(hours=_pacific_offset(now_utc))
        local = now_utc + off
        start = dt.datetime.combine(local.date(), dt.time(0), dt.timezone.utc) - off
    return start.isoformat(timespec="seconds")


def collect(limit: int = None, retry_errors: bool = False):
    """retry_errors=True (pennystock-cli collect ai run by hand): companies that failed today are retried at once."""
    if not config.GEMINI_API_KEY:
        return 0, "no Gemini key (PENNYSTOCK_GEMINI_API_KEY): AI analysis skipped"
    limit = config.AI_DAILY_LIMIT if limit is None else limit
    since = quota_start()   # Google's quota day, not the UTC day
    with db() as conn:
        used = conn.execute("SELECT COUNT(*) FROM ai_analysis WHERE created >= ? AND error IS NULL",
                            (since,)).fetchone()[0]
        todo = []
        for cik in _queue(conn):
            docs = _docs(conn, cik)
            if not docs:
                continue
            key = ",".join(d["accession"] for d in docs)
            have = conn.execute("SELECT docs, prompt_version, error, created FROM ai_analysis WHERE cik = ?",
                                (cik,)).fetchone()
            if have and have["docs"] == key and have["prompt_version"] == PROMPT_VERSION:
                if not have["error"] or (have["created"] >= since and not retry_errors):
                    continue   # done, or already failed in this quota day: try in the next one
            todo.append((cik, docs, key))
    budget = max(0, limit - used)
    if not todo or not budget:
        return 0, f"nothing to do (in queue {len(todo)}, today's quota {used}/{limit})"
    models = _models()
    model = models[0]
    done, errors, spent, busy_in_row = 0, [], set(), 0
    for cik, docs, key in todo:
        if done >= budget:
            break
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        try:
            source = _source(cik, docs)
            gen, model = _generate(models, source, spent)
            result = verify(gen, source)
            err = None
        except (FetchError, ValueError, KeyError, IndexError) as e:
            result, err = {}, f"{type(e).__name__}: {e}"[:300]
            errors.append(err)
        if err and all(m in spent for m in models):
            break   # daily quota of all models full: no error stored, the company stays in the queue for the next run
        with db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ai_analysis (cik, docs, model, prompt_version, created, result, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cik, key, model, PROMPT_VERSION, now, json.dumps(result, ensure_ascii=False), err))
        if err and "congested" in err:
            # Google congestion: do not stop the whole run, pause and continue with the next company.
            # Only three congestions in a row end the run; the next run (4 times a day) continues.
            busy_in_row += 1
            if busy_in_row >= 3:
                break
            time.sleep(300)
            continue
        busy_in_row = 0
        done += 0 if err else 1
        time.sleep(65)   # free tier's per-minute token limit: a large report can use the whole minute's quota
    left = max(0, len(todo) - done)
    full = f", quota full: {', '.join(sorted(spent))}" if spent else ""
    return done, (f"{done} analyses ({', '.join(models)}), in queue {left}{full}"
                  + (f", errors {len(errors)}: {errors[0]}" if errors else ""))


# ---------- page ----------

def company(conn, cik: int):
    r = conn.execute("SELECT * FROM ai_analysis WHERE cik = ?", (cik,)).fetchone()
    if not r:
        return None
    r = dict(r)
    res = json.loads(r["result"] or "{}")
    titles = {k: fi for k, fi, _e in QUESTIONS}
    order = {k: i for i, (k, _f, _e) in enumerate(QUESTIONS)}
    answers = sorted((a for a in res.get("answers", []) if a.get("key") in titles), key=lambda a: order[a["key"]])
    for a in answers:
        a["title"] = titles[a["key"]]
    shown = [a for a in answers if a["verified"] or not a.get("found")]
    hidden = sum(1 for a in answers if a.get("found") and not a["verified"])
    docs = []
    for acc in (r["docs"] or "").split(","):
        f = conn.execute("SELECT form, filed FROM sub_filings WHERE accession = ?", (acc,)).fetchone()
        if f:
            docs.append(f"{f['form']} {f['filed'][:10]}")
    return {"answers": [a for a in shown if a.get("found")], "missing": [a for a in shown if not a.get("found")],
            "hidden": hidden, "summary": res.get("summary"), "watch": res.get("watch_next") or [],
            "model": r["model"], "created": r["created"], "docs": docs, "error": r["error"]}


def error_reason(err: str) -> str:
    """Reason of an error in plain language for the home page."""
    e = err or ""
    if "congested" in e or "HTTP 503" in e or "HTTP 502" in e or "HTTP 500" in e:
        return "Google's server is congested"
    if "HTTP 429" in e:
        return "free quota is full"
    if "Timeout" in e or "HTTP 504" in e:
        return "the response took too long"
    if "empty response" in e or "JSONDecodeError" in e or "ValueError" in e:
        return "the response was cut off"
    if "HTTP 4" in e:
        return "request rejected (" + e.split(":")[1].strip()[:20] + ")"
    return "other error"


def overview() -> dict:
    """For the home page: ALL analyses of open signals (successful first, newest first) and failed ones with reasons."""
    since = quota_start()
    with db() as conn:
        open_ciks = {r[0]: r for r in conn.execute(
            "SELECT cik, ticker, name, id, score FROM signals WHERE status IN ('waiting', 'open') ORDER BY id DESC")}
        rows = [dict(r) for r in conn.execute("SELECT cik, created, model, result, error FROM ai_analysis "
                                              "ORDER BY created DESC")]
        done_today = conn.execute("SELECT COUNT(*) FROM ai_analysis WHERE created >= ? AND error IS NULL",
                                  (since,)).fetchone()[0]
    ok, failed = [], []
    for r in rows:
        sig = open_ciks.get(r["cik"])
        if not sig:
            continue   # signal closed: not shown on the home page
        base = {"cik": r["cik"], "ticker": sig["ticker"], "name": sig["name"], "score": sig["score"],
                "created": r["created"], "model": r["model"]}
        if r["error"]:
            failed.append({**base, "reason": error_reason(r["error"])})
            continue
        res = json.loads(r["result"] or "{}")
        found = [a for a in res.get("answers") or [] if a.get("found")]
        ok.append({**base, "summary": (res.get("summary") or "")[:320],
                   "verified": sum(1 for a in found if a.get("verified")), "found": len(found)})
    # Remaining open signals: in queue or without an annual report (e.g. a newly listed foreign company)
    seen = {x["cik"] for x in ok} | {x["cik"] for x in failed}
    queued, no_report = [], []
    with db() as conn:
        for cik, sig in open_ciks.items():
            if cik in seen:
                continue
            item = {"cik": cik, "ticker": sig["ticker"], "score": sig["score"]}
            (queued if _docs(conn, cik) else no_report).append(item)
    queued.sort(key=lambda x: -(x["score"] or 0))
    return {"ok": ok, "failed": failed, "n_done": len(ok), "n_open": len(open_ciks), "queued": queued, "no_report": no_report,
            "waiting": len(queued) + len(failed), "today": done_today, "limit": config.AI_DAILY_LIMIT,
            "enabled": bool(config.GEMINI_API_KEY)}
