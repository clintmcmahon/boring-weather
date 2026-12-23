#!/usr/bin/env python3
"""Daily Boring Weather post: fetch the NWS Twin Cities forecast discussion, have Claude
summarize it in plain language, check the result, and save posts/YYYY-MM-DD.md.

Environment:
  ANTHROPIC_API_KEY  required
  ANTHROPIC_MODEL    optional, default claude-sonnet-5-5
  BW_DATE            optional YYYY-MM-DD, default today in America/Chicago

Usage: python scripts/daily.py [--dry-run] [--fetch-only] [--force]

  --fetch-only  fetch and print the discussion, call nothing else
  --dry-run     print the post instead of saving it
  --force       rewrite today's post even if the discussion hasn't changed. Without it, an
                existing post is rewritten only when the NWS has issued a newer discussion
                than the one the post was built from. The old post is kept if the new one fails.

Exit codes: 0 = post written (or already exists), 1 = nothing written, reason printed.
Standard library only.
"""
import datetime
import html
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
import zoneinfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

AFD_PAGE = "https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD&format=CI&version=1&glossary=0"
AFD_LINK = "https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD"
API = "https://api.weather.gov"
UA = "BoringWeather/1.0 (https://github.com/clintmcmahon/boring-weather)"
TZ = zoneinfo.ZoneInfo("America/Chicago")
UTC = datetime.timezone.utc
MAX_AGE_HOURS = 12
MAX_WORDS = 600


class Skip(Exception):
    """Nothing should be published today, and the reason is not a bug."""


# ---------------------------------------------------------------- fetching

def fetch(url, accept="*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Could not fetch {url}: {last}")


def extract_product(page_html):
    """The forecast discussion text inside the page's <pre> block."""
    for m in re.finditer(r"<pre[^>]*>(.*?)</pre>", page_html, re.S | re.I):
        text = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
        if "Area Forecast Discussion" in text:
            return text
    raise ValueError("No forecast discussion found in the page")


def from_api():
    """Fallback: the same product through api.weather.gov."""
    listing = json.loads(fetch(f"{API}/products/types/AFD/locations/MPX", "application/geo+json"))
    items = listing.get("@graph") or []
    if not items:
        raise RuntimeError("NWS returned no forecast discussions")
    newest = max(items, key=lambda i: i["issuanceTime"])
    text = json.loads(fetch(f"{API}/products/{newest['id']}", "application/geo+json")).get("productText", "")
    if "Area Forecast Discussion" not in text:
        raise ValueError("API product is not a full forecast discussion")
    return text.strip()


ISSUED = re.compile(r"^(\d{1,2})(\d{2}) ([AP]M) [A-Z]{3} \w{3} (\w{3}) (\d{1,2}) (\d{4})\s*$", re.M)


def issued_from(text):
    """The header time such as '523 AM CST Mon Dec 21 2026', as a Chicago-time datetime."""
    m = ISSUED.search(text)
    if not m:
        raise ValueError("Could not find the issue time in the discussion")
    hh, mm, ap, mon, day, year = m.groups()
    d = datetime.datetime.strptime(f"{year} {mon} {day} {int(hh)}:{mm} {ap}", "%Y %b %d %I:%M %p")
    return d.replace(tzinfo=TZ)


def get_discussion(now):
    try:
        text = extract_product(fetch(AFD_PAGE, "text/html"))
    except (RuntimeError, ValueError) as e:
        print(f"Page failed ({e}); trying api.weather.gov", file=sys.stderr)
        text = from_api()
    issued = issued_from(text)
    if now - issued > datetime.timedelta(hours=MAX_AGE_HOURS):
        raise Skip(f"The latest discussion was issued {issued:%b %d %I:%M %p}, more than {MAX_AGE_HOURS} hours ago")
    return text, issued


# ---------------------------------------------------------------- prompting

ZULU = re.compile(r"\b(\d{1,2})z\b", re.I)


POINT = "44.9778,-93.2650"  # Minneapolis, the same point as the NWS page Clint reads
STRIP_DAYS = 6


def emoji_for(text):
    t = text.lower()
    for words, icon in (
        (("thunder",), "\u26c8\ufe0f"),
        (("freezing", "sleet", "ice", "wintry"), "\U0001f9ca"),
        (("snow", "flurr", "blizzard"), "\U0001f328\ufe0f"),
        (("rain", "shower", "drizzle"), "\U0001f327\ufe0f"),
        (("fog", "haze", "smoke"), "\U0001f32b\ufe0f"),
        (("mostly cloudy",), "\U0001f325\ufe0f"),
        (("partly", "mostly sunny", "mostly clear"), "\u26c5"),
        (("cloud", "overcast"), "\u2601\ufe0f"),
        (("sunny", "clear"), "\u2600\ufe0f"),
        (("wind", "breezy"), "\U0001f4a8"),
    ):
        if any(w in t for w in words):
            return icon
    return "\u2601\ufe0f"


def strip_from_periods(periods, today):
    """One entry per calendar day: high from the daytime period, low from the night period, as the NWS lists them."""
    days = {}
    for p in periods:
        date = p["startTime"][:10]
        day = days.setdefault(date, {"high": None, "low": None, "cond": None})
        if p.get("isDaytime"):
            day["high"] = p["temperature"]
            day["cond"] = p["shortForecast"]
        else:
            day["low"] = p["temperature"]
            day["cond"] = day["cond"] or p["shortForecast"]
    out = []
    for date in sorted(days):
        if date < today.isoformat():
            continue
        d = days[date]
        label = "Today" if not out else datetime.date.fromisoformat(date).strftime("%a")
        out.append({"label": label, "cond": d["cond"] or "", "high": d["high"], "low": d["low"]})
    return out[:STRIP_DAYS]


def get_strip(today):
    """Highs, lows and conditions for today and the next five days. Returns [] when the NWS forecast can't be read."""
    try:
        point = json.loads(fetch(f"{API}/points/{POINT}", "application/geo+json"))
        data = json.loads(fetch(point["properties"]["forecast"], "application/geo+json"))
        return strip_from_periods(data["properties"]["periods"], today)
    except (RuntimeError, ValueError, KeyError) as e:
        print(f"No temperature strip: {e}", file=sys.stderr)
        return []


def strip_line(days):
    def num(v):
        return "" if v is None else str(v)
    clean = lambda t: re.sub(r"[|;\n]", " ", t).strip()
    return "; ".join(f"{clean(d['label'])}|{emoji_for(d['cond'])}|{num(d['high'])}|{num(d['low'])}|{clean(d['cond'])}" for d in days)


def zulu_local(hour, today):
    d = datetime.datetime(today.year, today.month, today.day, int(hour), tzinfo=UTC).astimezone(TZ)
    return d.strftime("%I %p").lstrip("0").replace(" AM", " a.m.").replace(" PM", " p.m.")


def annotate_zulu(text, today):
    """Adds local clock time after every UTC hour such as 09z, so the writer never converts."""
    return ZULU.sub(lambda m: f"{m.group(0)} [{zulu_local(m.group(1), today)} local]", text)


def build_user_message(text, issued, today):
    return (
        f"Today is {today:%A, %B} {today.day}, {today.year} in America/Chicago. "
        "Summarize the forecast discussion below as AUTHORING.md describes. Use only what it says.\n\n"
        f"## FORECAST DISCUSSION (issued {issued:%I:%M %p}; UTC hours have local times added in brackets)\n"
        + annotate_zulu(text, today)
    )


def call_claude(system, user, key, model):
    body = json.dumps({
        "model": model, "max_tokens": 3500,
        "system": system, "messages": [{"role": "user", "content": user}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:600]
        raise RuntimeError(f"The Anthropic API returned HTTP {e.code}: {detail}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f"Could not reach the Anthropic API: {e}") from e
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def split_response(text):
    """Returns (title, body). Raises ValueError on the wrong shape."""
    lines = text.strip().splitlines()
    if not lines or not lines[0].upper().startswith("TITLE:"):
        raise ValueError("Response must start with 'TITLE: ...'")
    title = lines[0].split(":", 1)[1].strip()
    body = "\n".join(lines[1:]).strip()
    return title, body


# ---------------------------------------------------------------- checking

NUM = re.compile(r"\d+(?:\.\d+)?")


def numbers_in(text):
    return set(NUM.findall(text))


def allowed_numbers(source, issued, today):
    pool = numbers_in(source)
    pool |= {str(issued.day), str(issued.hour % 12 or 12)}
    for k in range(0, 9):
        pool.add(str((today + datetime.timedelta(days=k)).day))
    for m in ZULU.finditer(source):
        pool |= numbers_in(zulu_local(m.group(1), today))
    # Knots in the aviation section convert to mph (1 kt is about 1.15 mph).
    for n in list(pool):
        if re.fullmatch(r"\d+", n):
            v = int(n) * 1.15
            pool |= {str(int(v)), str(round(v)), str(int(v) + 1)}
    return pool


TOTALS = re.compile(r'\d+\s*(?:"|[- ]?inch)')


def first_section(body):
    parts = re.split(r"^## .*$", body, flags=re.M)
    return parts[1] if len(parts) > 1 else ""


def check_post(title, body, source, issued, today):
    """Returns a list of problems. Empty list means the post may be saved."""
    problems = []
    if not title or len(title.split()) > 8:
        problems.append("Title must be 1 to 8 words")
    if len(body.split()) > MAX_WORDS:
        problems.append(f"Body has {len(body.split())} words; the limit is {MAX_WORDS}")
    if not re.search(r"^## ", body, re.M):
        problems.append("Body needs '## ' section headings")
    if re.search(r"^\s*(?:[-*\u2022]|\d+[.)])\s", body, re.M):
        problems.append("No bullet points or lists; write plain paragraphs, including the totals in the short version")
    if re.search(r"^## .*(glossary|words explained)", body, re.I | re.M):
        problems.append("Explain terms inside the text, not in a glossary section")
    if TOTALS.search(source) and not re.search(r"\binch(?:es)?\b", first_section(body), re.I):
        problems.append("The short version must include the snow, rain or other totals the discussion gives, with numbers and units")
    if "!" in title + body:
        problems.append("No exclamation marks")
    for n in sorted(numbers_in(title + "\n" + body) - allowed_numbers(source, issued, today), key=float):
        problems.append(f"Number {n} does not appear in the discussion")
    return problems


def assemble(title, body, issued, strip=()):
    head = [f"title: {title}", f"issued: {issued.strftime('%I:%M %p %Z').lstrip('0')}",
            f"issued_at: {issued.isoformat()}", f"source: {AFD_LINK}"]
    if strip:
        head.append(f"strip: {strip_line(strip)}")
    head.append("---")
    return "\n".join(head) + "\n" + body.strip() + "\n"


def existing_issued(path):
    """When the discussion behind an existing post was issued, or None for posts without issued_at."""
    for line in path.read_text(encoding="utf-8").split("\n---\n", 1)[0].splitlines():
        if line.lower().startswith("issued_at:"):
            try:
                return datetime.datetime.fromisoformat(line.split(":", 1)[1].strip())
            except ValueError:
                return None
    return None


def save_post(out, text):
    """Write the post and let the site generator validate it. On failure the previous file is restored."""
    old = out.read_text(encoding="utf-8") if out.exists() else None
    out.parent.mkdir(exist_ok=True)
    out.write_text(text, encoding="utf-8")
    try:
        import build
        build.parse(out)
    except Exception as e:  # noqa: BLE001
        if old is None:
            out.unlink()
        else:
            out.write_text(old, encoding="utf-8")
        raise ValueError(f"Site generator rejected the post: {e}") from e


# ---------------------------------------------------------------- main

def main(argv):
    dry = "--dry-run" in argv
    force = "--force" in argv or os.environ.get("BW_FORCE", "").lower() == "true"
    now = datetime.datetime.now(UTC)
    today = datetime.date.fromisoformat(os.environ["BW_DATE"]) if os.environ.get("BW_DATE") else now.astimezone(TZ).date()
    out = ROOT / "posts" / f"{today.isoformat()}.md"
    have = out.exists()
    try:
        source, issued = get_discussion(now)
    except (Skip, RuntimeError, ValueError) as e:
        print(f"Not publishing: {e}", file=sys.stderr)
        # A scheduled refresh that finds nothing new is not a failure when a post already exists.
        return 0 if have and "--fetch-only" not in argv else 1
    if "--fetch-only" in argv:
        print(f"Issued {issued:%Y-%m-%d %I:%M %p}, {len(source)} characters\n")
        print(source)
        return 0
    if have and not force:
        prev = existing_issued(out)
        if prev is not None and prev >= issued:
            print(f"{out.name} is up to date (discussion issued {issued:%I:%M %p}); nothing to do")
            return 0
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        print("ANTHROPIC_API_KEY must be set", file=sys.stderr)
        return 1
    system = (ROOT / "AUTHORING.md").read_text(encoding="utf-8")
    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    user = build_user_message(source, issued, today)
    strip = get_strip(today)
    problems = []
    for attempt in range(3):
        prompt = user if not problems else user + "\n\nYour previous draft was rejected for these reasons. Rewrite it shorter and fix them, cutting well below any limit:\n- " + "\n- ".join(problems)
        try:
            title, body = split_response(call_claude(system, prompt, key, model))
        except ValueError as e:
            problems = [str(e)]
            continue
        except RuntimeError as e:  # API errors such as billing or a rejected request; retrying won't help
            print(f"Not publishing: {e}", file=sys.stderr)
            return 1
        problems = check_post(title, body, source, issued, today)
        if not problems:
            text = assemble(title, body, issued, strip)
            if dry:
                print(text)
                return 0
            try:
                save_post(out, text)
            except ValueError as e:
                problems = [str(e)]
                continue
            print(f"Wrote {out}")
            return 0
    print("Not publishing. Last draft failed these checks:\n- " + "\n- ".join(problems), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
