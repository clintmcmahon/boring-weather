#!/usr/bin/env python3
"""Daily Boring Weather post: fetch NWS data, have Claude write the pages, check, save.

Environment:
  ANTHROPIC_API_KEY  required
  NWS_CONTACT        required. Goes in the User-Agent so the NWS can reach you
                     (an email address or a URL).
  ANTHROPIC_MODEL    optional, default claude-sonnet-5-5
  BW_DATE            optional YYYY-MM-DD, default today in America/Chicago

Usage: python scripts/daily.py [--dry-run]

Exit codes: 0 = post written (or already exists), 1 = nothing written, reason printed.
Standard library only.
"""
import datetime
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

API = "https://api.weather.gov"
LAT, LON = 44.9778, -93.2650  # downtown Minneapolis
OFFICE = "MPX"
TZ = zoneinfo.ZoneInfo("America/Chicago")
MAX_AGE_HOURS = 12
MAX_WORDS = 450
AFD_PAGE = "https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD"
ALERT_PAGE = f"https://forecast.weather.gov/MapClick.php?lat={LAT}&lon={LON}"
JARGON = ["PWAT", "advection", "KMSP", "VFR", "MVFR", "TAF", "vorticity", "isentropic", "QPF", "GEFS", "NBM"]


class Skip(Exception):
    """Nothing should be published today, and the reason is not a bug."""


# ---------------------------------------------------------------- fetching

def get_json(url, ua):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/geo+json"})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Could not fetch {url}: {last}")


def parse_time(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def latest_product(listing):
    """listing: response of /products/types/AFD/locations/MPX. Returns the newest entry."""
    items = listing.get("@graph") or []
    if not items:
        raise RuntimeError("NWS returned no forecast discussions")
    return max(items, key=lambda i: parse_time(i["issuanceTime"]))


def alerts_from(geojson):
    out = []
    for f in geojson.get("features", []):
        p = f.get("properties", {})
        out.append({
            "event": p.get("event", ""),
            "headline": p.get("headline", ""),
            "area": p.get("areaDesc", ""),
            "onset": p.get("onset") or p.get("effective") or "",
            "ends": p.get("ends") or p.get("expires") or "",
            "description": p.get("description", ""),
            "instruction": p.get("instruction") or "",
        })
    return out


def periods_from(forecast):
    props = forecast.get("properties", {})
    out = []
    for p in props.get("periods", []):
        pop = (p.get("probabilityOfPrecipitation") or {}).get("value")
        out.append({
            "name": p.get("name", ""),
            "start": p.get("startTime", ""),
            "temperature": p.get("temperature"),
            "unit": p.get("temperatureUnit", "F"),
            "wind": f"{p.get('windDirection', '')} {p.get('windSpeed', '')}".strip(),
            "short": p.get("shortForecast", ""),
            "detail": p.get("detailedForecast", ""),
            "precip_chance": pop,
        })
    return out


def fetch_all(ua, now):
    listing = get_json(f"{API}/products/types/AFD/locations/{OFFICE}", ua)
    entry = latest_product(listing)
    issued = parse_time(entry["issuanceTime"])
    age = now - issued
    if age > datetime.timedelta(hours=MAX_AGE_HOURS):
        raise Skip(f"Latest discussion was issued {issued.astimezone(TZ):%b %d %I:%M %p}, more than {MAX_AGE_HOURS} hours ago")
    product = get_json(f"{API}/products/{entry['id']}", ua)
    text = product.get("productText", "")
    if "Area Forecast Discussion" not in text:
        raise Skip("The latest product is not a full forecast discussion")
    alerts = alerts_from(get_json(f"{API}/alerts/active?point={LAT},{LON}", ua))
    points = get_json(f"{API}/points/{LAT},{LON}", ua)
    forecast = get_json(points["properties"]["forecast"], ua)
    periods = periods_from(forecast)
    if not periods:
        raise RuntimeError("NWS returned no forecast periods")
    return {"afd": text, "issued": issued, "alerts": alerts, "periods": periods}


# ---------------------------------------------------------------- prompting

def fmt_local(dt):
    return dt.astimezone(TZ).strftime("%I:%M %p %Z").lstrip("0")


def build_user_message(data, today):
    parts = [f"Today is {today:%A, %B} {today.day}, {today.year} in America/Chicago.", ""]
    parts.append(
        "Write today's post from ONLY the data below. Do not use any other knowledge about the weather. "
        "Output exactly this and nothing else: a first line `TITLE: <headline, 8 words or fewer>`, then the pages "
        "in the format AUTHORING.md describes (each page starts with `=== Page title`). Do not write the header "
        "fields; the program adds them."
    )
    parts += ["", f"## AREA FORECAST DISCUSSION (issued {fmt_local(data['issued'])})", data["afd"].strip(), ""]
    parts.append("## ACTIVE ALERTS FOR MINNEAPOLIS")
    if data["alerts"]:
        for a in data["alerts"]:
            parts += [
                f"Event: {a['event']}",
                f"Headline: {a['headline']}",
                f"Area: {a['area']}",
                f"Starts: {fmt_local(parse_time(a['onset'])) if a['onset'] else 'unknown'}",
                f"Ends: {fmt_local(parse_time(a['ends'])) if a['ends'] else 'unknown'}",
                f"Details: {a['description']}",
                f"Instructions: {a['instruction']}",
                "",
            ]
        parts.append("An alert is in effect. Page 1 must lead with it, using the event name above.")
    else:
        parts.append("None in effect.")
    parts += ["", "## POINT FORECAST PERIODS (Minneapolis)"]
    for p in data["periods"][:14]:
        parts.append(
            f"{p['name']}: {p['temperature']}{p['unit']}, wind {p['wind']}, precip chance {p['precip_chance']}%. "
            f"{p['detail']}"
        )
    return "\n".join(parts)


def call_claude(system, user, key, model):
    body = json.dumps({
        "model": model, "max_tokens": 2500, "temperature": 0.2,
        "system": system, "messages": [{"role": "user", "content": user}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def split_response(text):
    """Returns (title, body). Raises ValueError on the wrong shape."""
    lines = text.strip().splitlines()
    if not lines or not lines[0].upper().startswith("TITLE:"):
        raise ValueError("Response must start with 'TITLE: ...'")
    title = lines[0].split(":", 1)[1].strip()
    body = "\n".join(lines[1:]).strip()
    if not body.startswith("==="):
        raise ValueError("Body must start with '=== Page title'")
    return title, body


# ---------------------------------------------------------------- checking

NUM = re.compile(r"\d+(?:\.\d+)?")


def numbers_in(text):
    return set(NUM.findall(text))


def time_numbers(iso):
    if not iso:
        return set()
    d = parse_time(iso).astimezone(TZ)
    h12 = d.hour % 12 or 12
    return {str(h12), str(d.day)} | ({str(d.minute)} if d.minute else set())


def allowed_numbers(data, today):
    pool = numbers_in(data["afd"])
    for p in data["periods"]:
        pool |= numbers_in(p["detail"]) | numbers_in(p["wind"])
        if p["temperature"] is not None:
            pool.add(str(p["temperature"]))
        if p["precip_chance"] is not None:
            pool.add(str(p["precip_chance"]))
    for a in data["alerts"]:
        pool |= numbers_in(a["description"]) | numbers_in(a["instruction"]) | numbers_in(a["headline"])
        pool |= time_numbers(a["onset"]) | time_numbers(a["ends"])
    pool |= time_numbers(data["issued"].isoformat())
    for k in range(0, 9):
        d = today + datetime.timedelta(days=k)
        pool.add(str(d.day))
    # Knots in the aviation section convert to mph in posts (1 kt is about 1.15 mph).
    for n in list(pool):
        if re.fullmatch(r"\d+", n):
            v = int(n) * 1.15
            pool |= {str(int(v)), str(round(v)), str(int(v) + 1)}
    return pool


def check_post(title, body, data, today):
    """Returns a list of problems. Empty list means the post may be saved."""
    problems = []
    words = len(body.split())
    if words > MAX_WORDS:
        problems.append(f"Body has {words} words; the limit is {MAX_WORDS}")
    if len(title.split()) > 8:
        problems.append("Title is longer than 8 words")
    if "!" in title + body:
        problems.append("No exclamation marks")
    for term in JARGON:
        if re.search(rf"\b{term}\b", body, re.I):
            problems.append(f"Agency shorthand left in: {term}")
    allowed = allowed_numbers(data, today)
    for n in sorted(numbers_in(body) - allowed, key=float):
        problems.append(f"Number {n} does not appear in the source data")
    first_page = body.split("\n=== ")[0] if body.count("=== ") else body
    for a in data["alerts"]:
        if a["event"].lower() not in first_page.lower():
            problems.append(f"Active alert '{a['event']}' is missing from page 1")
    return problems


def assemble(title, body, data):
    alert = bool(data["alerts"])
    head = [
        f"title: {title}",
        f"issued: {fmt_local(data['issued'])}",
        f"source: {AFD_PAGE}",
        f"alert: {'true' if alert else 'false'}",
        f"alert_url: {ALERT_PAGE if alert else ''}",
        "---",
    ]
    return "\n".join(head) + "\n" + body.strip() + "\n"


# ---------------------------------------------------------------- main

def main(argv):
    dry = "--dry-run" in argv
    ua_contact = os.environ.get("NWS_CONTACT", "").strip()
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not ua_contact or not key:
        print("NWS_CONTACT and ANTHROPIC_API_KEY must both be set", file=sys.stderr)
        return 1
    now = datetime.datetime.now(datetime.timezone.utc)
    today = datetime.date.fromisoformat(os.environ["BW_DATE"]) if os.environ.get("BW_DATE") else now.astimezone(TZ).date()
    out = ROOT / "posts" / f"{today.isoformat()}.md"
    if out.exists():
        print(f"{out.name} already exists; nothing to do")
        return 0
    try:
        data = fetch_all(f"BoringWeather/1.0 ({ua_contact})", now)
    except Skip as e:
        print(f"Not publishing: {e}", file=sys.stderr)
        return 1
    system = (ROOT / "AUTHORING.md").read_text(encoding="utf-8")
    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    user = build_user_message(data, today)
    problems = []
    for attempt in range(2):
        prompt = user if not problems else user + "\n\nYour previous draft was rejected for these reasons. Fix them:\n- " + "\n- ".join(problems)
        try:
            title, body = split_response(call_claude(system, prompt, key, model))
        except ValueError as e:
            problems = [str(e)]
            continue
        problems = check_post(title, body, data, today)
        if not problems:
            text = assemble(title, body, data)
            if dry:
                print(text)
                return 0
            out.parent.mkdir(exist_ok=True)
            out.write_text(text, encoding="utf-8")
            try:  # the site generator is the final format check
                import build
                build.parse(out)
            except Exception as e:  # noqa: BLE001
                out.unlink()
                problems = [f"Site generator rejected the post: {e}"]
                continue
            print(f"Wrote {out}")
            return 0
    print("Not publishing. Last draft failed these checks:\n- " + "\n- ".join(problems), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
