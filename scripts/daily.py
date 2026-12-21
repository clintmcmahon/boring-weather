#!/usr/bin/env python3
"""Daily Boring Weather post: fetch NWS and NOAA data, have Claude write the prose, check, save.

The program computes every number it can (current conditions, normals, the vs-normal
chips, temperature changes, snow totals). Claude writes only the sentences around them.

Environment:
  ANTHROPIC_API_KEY  required (not needed with --check-sources)
  NWS_CONTACT        required. Goes in the User-Agent so the NWS can reach you
                     (an email address or a URL).
  ANTHROPIC_MODEL    optional, default claude-sonnet-5-5
  BW_DATE            optional YYYY-MM-DD, default today in America/Chicago

Usage: python scripts/daily.py [--dry-run] [--check-sources]

  --check-sources  fetch every source, print what came back, call nothing else
  --dry-run        write the post to stdout instead of posts/

Exit codes: 0 = post written (or already exists), 1 = nothing written, reason printed.
Standard library only.
"""
import csv
import datetime
import io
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
OBS_STATION = "KMSP"
NORMALS_URL = "https://www.ncei.noaa.gov/data/normals-daily/1991-2020/access/USW00014922.csv"
TZ = zoneinfo.ZoneInfo("America/Chicago")
UTC = datetime.timezone.utc
MAX_AGE_HOURS = 12
MAX_OBS_AGE_HOURS = 3
MAX_WORDS = 900
AFD_PAGE = "https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD"
ALERT_PAGE = f"https://forecast.weather.gov/MapClick.php?lat={LAT}&lon={LON}"
JARGON = ["PWAT", "advection", "advective", "KMSP", "VFR", "MVFR", "IFR", "LIFR", "TAF", "vorticity", "isentropic",
          "QPF", "GEFS", "NBM", "p-type", "CWA", "negatively tilted", "PROB30"]
STORM_EVENT = re.compile(r"storm|blizzard|tornado", re.I)
PRECIP_WORD = re.compile(r"\b(snow|rain|drizzle|sleet|freezing|mix|showers?|storms?|flurries|thunderstorms?|dry)\b", re.I)
TIME_WORD = re.compile(r"\b\d{1,2}(:\d\d)?\s?[ap]\.?m\b|\bnoon\b|\bmidnight\b|\bmorning\b|\bafternoon\b|\bevening\b|\bovernight\b", re.I)
DETAIL_TIME = re.compile(r"\b\d{1,2}\s?(am|pm)\b|\bnoon\b|\bmidnight\b|\bmorning\b|\bafternoon\b|\bevening\b|\bovernight\b", re.I)
DETAIL_PRECIP = re.compile(r"snow|rain|drizzle|sleet|freezing|showers|thunderstorm|flurries", re.I)
COMPASS = ["north", "north-northeast", "northeast", "east-northeast", "east", "east-southeast", "southeast",
           "south-southeast", "south", "south-southwest", "southwest", "west-southwest", "west", "west-northwest",
           "northwest", "north-northwest"]


class Skip(Exception):
    """Nothing should be published today, and the reason is not a bug."""


# ---------------------------------------------------------------- fetching

def _open(url, ua, accept):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": accept})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Could not fetch {url}: {last}")


def get_json(url, ua):
    return json.loads(_open(url, ua, "application/geo+json"))


def get_text(url, ua):
    return _open(url, ua, "text/csv,text/plain,*/*").decode("utf-8", "replace")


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
            "is_day": bool(p.get("isDaytime")),
            "temperature": p.get("temperature"),
            "unit": p.get("temperatureUnit", "F"),
            "wind": f"{p.get('windDirection', '')} {p.get('windSpeed', '')}".strip(),
            "short": p.get("shortForecast", ""),
            "detail": p.get("detailedForecast", ""),
            "precip_chance": pop,
        })
    return out


def c_to_f(c):
    return None if c is None else round(c * 9 / 5 + 32)


def compass(deg):
    return COMPASS[int((deg % 360) / 22.5 + 0.5) % 16]


def obs_from(geojson, now):
    """Latest observation as plain numbers, or None when it is missing or stale."""
    p = geojson.get("properties", {})

    def val(k):
        return (p.get(k) or {}).get("value")

    ts = p.get("timestamp")
    if not ts or now - parse_time(ts) > datetime.timedelta(hours=MAX_OBS_AGE_HOURS):
        return None
    temp = c_to_f(val("temperature"))
    if temp is None:
        return None
    feels = c_to_f(val("windChill"))
    if feels is None:
        feels = c_to_f(val("heatIndex"))
    if feels == temp:
        feels = None
    wind_mph = None
    ws = val("windSpeed")
    if ws is not None:
        unit = ((p.get("windSpeed") or {}).get("unitCode") or "")
        wind_mph = round(ws * (2.23694 if "m_s" in unit else 0.621371))
    wd = val("windDirection")
    return {
        "time": ts, "temp": temp, "feels_like": feels,
        "sky": (p.get("textDescription") or "").strip(),
        "wind_mph": wind_mph, "wind_from": compass(wd) if wd is not None else None,
    }


def parse_normals(text, min_rows=300):
    """NCEI daily normals CSV -> {'MM-DD': (normal_high, normal_low)} in degrees F."""
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        date = (row.get("DATE") or "").strip()
        hi, lo = row.get("DLY-TMAX-NORMAL"), row.get("DLY-TMIN-NORMAL")
        if not date or not hi or not lo:
            continue
        try:
            h, l = float(hi), float(lo)
        except ValueError:
            continue
        if h < -900 or l < -900:
            continue
        out[date[-5:]] = (h, l)
    if len(out) < min_rows:
        raise RuntimeError(f"Normals file has {len(out)} usable days; expected a full year")
    return out


def fetch_all(ua, now):
    listing = get_json(f"{API}/products/types/AFD/locations/{OFFICE}", ua)
    entry = latest_product(listing)
    issued = parse_time(entry["issuanceTime"])
    if now - issued > datetime.timedelta(hours=MAX_AGE_HOURS):
        raise Skip(f"Latest discussion was issued {issued.astimezone(TZ):%b %d %I:%M %p}, more than {MAX_AGE_HOURS} hours ago")
    text = get_json(f"{API}/products/{entry['id']}", ua).get("productText", "")
    if "Area Forecast Discussion" not in text:
        raise Skip("The latest product is not a full forecast discussion")
    alerts = alerts_from(get_json(f"{API}/alerts/active?point={LAT},{LON}", ua))
    points = get_json(f"{API}/points/{LAT},{LON}", ua)
    periods = periods_from(get_json(points["properties"]["forecast"], ua))
    if not periods:
        raise RuntimeError("NWS returned no forecast periods")
    try:
        obs = obs_from(get_json(f"{API}/stations/{OBS_STATION}/observations/latest", ua), now)
    except RuntimeError:
        obs = None
    try:
        normals = parse_normals(get_text(NORMALS_URL, ua))
    except RuntimeError as e:
        raise Skip(f"No NOAA normals, so temperatures can't be compared to normal: {e}") from e
    return {"afd": text, "issued": issued, "alerts": alerts, "periods": periods, "obs": obs, "normals": normals}


# ---------------------------------------------------------------- derived numbers

def local_start(p):
    return parse_time(p["start"]).astimezone(TZ)


def normal_for(p, normals):
    """Normal high for a day period, normal low for a night period, rounded to a whole degree."""
    st = local_start(p)
    d = st.date()
    if not p["is_day"] and st.hour >= 12:
        d += datetime.timedelta(days=1)
    hi, lo = normals[f"{d.month:02d}-{d.day:02d}"]
    return round(hi if p["is_day"] else lo)


def right_now_count(periods):
    """The current period and the night after it are written up under Right now."""
    return 2 if periods[0]["is_day"] else 1


def build_rows(periods, normals):
    rows = []
    for i, p in enumerate(periods[right_now_count(periods):], start=1):
        st = local_start(p)
        nrm = normal_for(p, normals)
        rows.append({
            "id": f"R{i}",
            "label": st.strftime("%a") + ("" if p["is_day"] else " night"),
            "kind": "high" if p["is_day"] else "low",
            "temp": p["temperature"],
            "normal": nrm,
            "delta": p["temperature"] - nrm,
            "date": st.date(),
            "weekday": st.strftime("%A"),
            "detail": p["detail"],
            "precip_chance": p["precip_chance"],
        })
    return rows


def group_rows(rows, today):
    """Rows within two days of today, then everything after. Empty groups are dropped."""
    first = [r for r in rows if (r["date"] - today).days <= 2]
    rest = [r for r in rows if (r["date"] - today).days > 2]
    groups = []
    for g in (first, rest):
        if g:
            a, b = g[0]["weekday"], g[-1]["weekday"]
            groups.append({"heading": a if a == b else f"{a} through {b}", "rows": g})
    return groups


def temp_changes(rows):
    """Change between consecutive daily highs, as [('Tue to Wed', -14), ...]."""
    highs = [r for r in rows if r["kind"] == "high"]
    return [(f"{a['label']} to {b['label']}", b["temp"] - a["temp"]) for a, b in zip(highs, highs[1:])]


SNOW_RANGE = re.compile(r"snow accumulation of (\d+(?:\.\d+)?) to (\d+(?:\.\d+)?) inch", re.I)


def snow_total(periods):
    """Sum of the explicit NWS snow ranges in the next four days. None when there are none."""
    lo = hi = 0.0
    parts = []
    for p in periods[:8]:
        m = SNOW_RANGE.search(p["detail"])
        if m:
            lo += float(m.group(1))
            hi += float(m.group(2))
            parts.append(f"{p['name']} {m.group(1)} to {m.group(2)}")
    if not parts:
        return None
    return {"low": lo, "high": hi, "parts": parts}


def fmt_num(x):
    return str(int(x)) if float(x) == int(x) else str(x)


ZULU = re.compile(r"\b(\d{1,2})z\b", re.I)


def zulu_local(hour, today):
    d = datetime.datetime(today.year, today.month, today.day, int(hour), tzinfo=UTC).astimezone(TZ)
    return d.strftime("%I %p").lstrip("0").replace(" AM", " a.m.").replace(" PM", " p.m.")


def annotate_zulu(text, today):
    """Adds local clock time after every UTC hour such as 09z, so the writer never converts."""
    return ZULU.sub(lambda m: f"{m.group(0)} [{zulu_local(m.group(1), today)} local]", text)


# ---------------------------------------------------------------- prompting

def fmt_local(dt):
    return dt.astimezone(TZ).strftime("%I:%M %p %Z").lstrip("0")


def signed(n):
    return f"+{n}" if n > 0 else (str(n) if n < 0 else "0 (normal)")


def build_user_message(data, groups, today):
    obs, periods, normals = data["obs"], data["periods"], data["normals"]
    n_now = right_now_count(periods)
    p = [f"Today is {today:%A, %B} {today.day}, {today.year} in America/Chicago.", ""]
    p.append("Write today's post from ONLY the data below. Do not use any other knowledge about the weather. "
             "Output one JSON object exactly as AUTHORING.md describes and nothing else.")

    p += ["", "## CURRENT OBSERVATION (Minneapolis-St. Paul airport)"]
    if obs:
        wind = f"{obs['wind_from']} {obs['wind_mph']} mph" if obs["wind_mph"] is not None and obs["wind_from"] else "not reported"
        p += [f"Temperature: {obs['temp']}F (the program shows this number big; do not repeat it as a headline)",
              f"Feels like: {obs['feels_like']}F" if obs["feels_like"] is not None else "Feels like: none published (say nothing about it)",
              f"Sky: {obs['sky'] or 'not reported'}", f"Wind: {wind}", f"Observed at {fmt_local(parse_time(obs['time']))}"]
    else:
        p.append("No current observation is available. Write the summary from the first forecast period instead.")

    p += ["", "## RIGHT NOW PERIODS (write these up under Right now)"]
    for q in periods[:n_now]:
        nrm = normal_for(q, normals)
        kind = "high" if q["is_day"] else "low"
        p.append(f"{q['name']}: {kind} {q['temperature']}F, normal {kind} {nrm}F, difference {signed(q['temperature'] - nrm)}. "
                 f"Wind {q['wind']}. Precip chance {q['precip_chance']}%. {q['detail']}")

    p += ["", "## SECTIONS AND ROWS (the program draws the temperature and vs-normal chip; you write one text per row)"]
    for i, g in enumerate(groups, 1):
        p.append(f"SECTION {i}: {g['heading']}")
        for r in g["rows"]:
            p.append(f"{r['id']} | {r['label']} | {r['kind']} {r['temp']}F | normal {r['normal']}F | {signed(r['delta'])} | NWS: {r['detail']}")
    ch = temp_changes([r for g in groups for r in g["rows"]])
    if ch:
        p += ["", "## CHANGE BETWEEN DAILY HIGHS (degrees F)"] + [f"{k}: {signed(v)}" for k, v in ch]
    st = snow_total(periods)
    if st:
        p += ["", "## SNOW TOTAL FROM THE NWS RANGES",
              f"{fmt_num(st['low'])} to {fmt_num(st['high'])} inches, the sum of: " + "; ".join(st["parts"]) +
              ". Say it is our sum of the NWS ranges."]

    p += ["", f"## AREA FORECAST DISCUSSION (issued {fmt_local(data['issued'])}; UTC hours have local times added in brackets)",
          annotate_zulu(data["afd"].strip(), today), ""]
    p.append("## ACTIVE ALERTS FOR MINNEAPOLIS")
    if data["alerts"]:
        for a in data["alerts"]:
            p += [f"Event: {a['event']}", f"Headline: {a['headline']}", f"Area: {a['area']}",
                  f"Starts: {fmt_local(parse_time(a['onset'])) if a['onset'] else 'unknown'}",
                  f"Ends: {fmt_local(parse_time(a['ends'])) if a['ends'] else 'unknown'}",
                  f"Details: {a['description']}", f"Instructions: {a['instruction']}", ""]
        p.append("An alert is in effect. Write one entry in `alerts` per alert above, in the same order, and fill in `storm`.")
    else:
        p.append("None in effect.")
    return "\n".join(p)


def call_claude(system, user, key, model):
    body = json.dumps({
        "model": model, "max_tokens": 4000, "temperature": 0.2,
        "system": system, "messages": [{"role": "user", "content": user}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.load(r)
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def parse_response(text):
    """The model's JSON object. Raises ValueError on the wrong shape."""
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e <= s:
        raise ValueError("Response must be one JSON object")
    try:
        d = json.loads(text[s:e + 1])
    except json.JSONDecodeError as err:
        raise ValueError(f"Response is not valid JSON: {err}") from err
    if not isinstance(d, dict):
        raise ValueError("Response must be a JSON object")
    return d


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


def allowed_numbers(data, groups, today):
    pool = numbers_in(data["afd"])
    for q in data["periods"]:
        pool |= numbers_in(q["detail"]) | numbers_in(q["wind"])
        if q["temperature"] is not None:
            pool.add(str(q["temperature"]))
        if q["precip_chance"] is not None:
            pool.add(str(q["precip_chance"]))
    for a in data["alerts"]:
        pool |= numbers_in(a["description"]) | numbers_in(a["instruction"]) | numbers_in(a["headline"])
        pool |= time_numbers(a["onset"]) | time_numbers(a["ends"])
    pool |= time_numbers(data["issued"].isoformat())
    for k in range(0, 9):
        pool.add(str((today + datetime.timedelta(days=k)).day))
    # Program-computed numbers.
    obs = data["obs"]
    if obs:
        for k in ("temp", "feels_like", "wind_mph"):
            if obs[k] is not None:
                pool.add(str(abs(obs[k])))
    for q in data["periods"][:right_now_count(data["periods"])]:
        n = normal_for(q, data["normals"])
        pool |= {str(n), str(abs(q["temperature"] - n))}
    for g in groups:
        for r in g["rows"]:
            pool |= {str(r["normal"]), str(abs(r["delta"])), str(abs(r["temp"]))}
    for _, v in temp_changes([r for g in groups for r in g["rows"]]):
        pool.add(str(abs(v)))
    st = snow_total(data["periods"])
    if st:
        pool |= {fmt_num(st["low"]), fmt_num(st["high"])}
    for m in ZULU.finditer(data["afd"]):
        pool |= numbers_in(zulu_local(m.group(1), today))
    # Knots in the aviation section convert to mph in posts (1 kt is about 1.15 mph).
    for n in list(pool):
        if re.fullmatch(r"\d+", n):
            v = int(n) * 1.15
            pool |= {str(int(v)), str(round(v)), str(int(v) + 1)}
    return pool


def strings_in(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from strings_in(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings_in(v)


def check_post(llm, data, groups, today):
    """Returns a list of problems. Empty list means the post may be saved."""
    problems = []
    rows = [r for g in groups for r in g["rows"]]
    title = llm.get("title")
    if not isinstance(title, str) or not title.strip():
        return ["`title` is required"]
    if len(title.split()) > 8:
        problems.append("Title is longer than 8 words")

    alerts = llm.get("alerts")
    if not isinstance(alerts, list):
        return problems + ["`alerts` must be a list (empty when none are active)"]
    if len(alerts) != len(data["alerts"]):
        problems.append(f"`alerts` needs {len(data['alerts'])} entries, one per active alert, in order")
    else:
        for mine, src in zip(alerts, data["alerts"]):
            if not (isinstance(mine, dict) and isinstance(mine.get("headline"), str) and isinstance(mine.get("text"), str)
                    and mine["headline"].strip() and mine["text"].strip()):
                problems.append("Each alert needs a non-empty `headline` and `text`")
            elif src["event"].lower() not in mine["headline"].lower():
                problems.append(f"Alert headline must contain the event name '{src['event']}'")

    storm = llm.get("storm")
    if storm is None:
        if any(STORM_EVENT.search(a["event"]) for a in data["alerts"]):
            problems.append("An alert is active, so `storm` must be filled in, not null")
        if not isinstance(llm.get("storm_line"), str) or not llm["storm_line"].strip():
            problems.append("`storm` is null, so `storm_line` is required")
    else:
        if not (isinstance(storm, dict) and all(isinstance(storm.get(k), str) and storm[k].strip() for k in ("track", "how_sure"))):
            problems.append("`storm` needs `track` and `how_sure`")
        tl = storm.get("timeline") if isinstance(storm, dict) else None
        if not (isinstance(tl, list) and tl and all(isinstance(t, dict) and t.get("when") and t.get("what") for t in tl)):
            problems.append("`storm.timeline` needs at least one {when, what} entry")

    now = llm.get("now")
    if not (isinstance(now, dict) and isinstance(now.get("summary"), str) and now["summary"].strip()
            and isinstance(now.get("paragraphs"), list) and now["paragraphs"]):
        problems.append("`now` needs `summary` and a non-empty `paragraphs` list")
    elif not re.search(r"\bnormal\b", " ".join(now["paragraphs"]), re.I):
        problems.append("Right now must compare today's high and tonight's low with normal")

    leads = llm.get("section_leads")
    if not (isinstance(leads, list) and len(leads) == len(groups) and all(isinstance(x, str) for x in leads)):
        problems.append(f"`section_leads` must be a list of {len(groups)} strings, one per section")

    texts = llm.get("rows")
    if not isinstance(texts, dict):
        return problems + ["`rows` must be an object keyed by row id"]
    for r in rows:
        t = texts.get(r["id"])
        if not isinstance(t, str) or not t.strip():
            problems.append(f"Row {r['id']} ({r['label']}) has no text")
            continue
        if not PRECIP_WORD.search(t):
            problems.append(f"Row {r['id']} ({r['label']}) must say what falls, or 'no rain or snow'")
        if DETAIL_PRECIP.search(r["detail"]) and DETAIL_TIME.search(r["detail"]) and not TIME_WORD.search(t):
            problems.append(f"Row {r['id']} ({r['label']}) must say when it falls; the NWS gives a time")
    extra = set(texts) - {r["id"] for r in rows}
    if extra:
        problems.append(f"Unknown row ids: {', '.join(sorted(extra))}")

    body = "\n".join(strings_in({k: v for k, v in llm.items() if k != "title"}))
    words = len(body.split())
    if words > MAX_WORDS:
        problems.append(f"Post has {words} words; the limit is {MAX_WORDS}")
    if "!" in title + body:
        problems.append("No exclamation marks")
    for term in JARGON:
        if re.search(rf"\b{re.escape(term)}\b", body, re.I):
            problems.append(f"Agency shorthand left in: {term}")
    allowed = allowed_numbers(data, groups, today)
    for n in sorted(numbers_in(title + "\n" + body) - allowed, key=float):
        problems.append(f"Number {n} does not appear in the source data")
    return problems


def assemble(llm, data, groups):
    obs = data["obs"]
    alerts = [{"event": src["event"], "headline": mine["headline"].strip(), "text": mine["text"].strip(), "url": ALERT_PAGE}
              for mine, src in zip(llm["alerts"], data["alerts"])]
    sections = []
    for g, lead in zip(groups, llm["section_leads"]):
        sections.append({
            "heading": g["heading"], "lead": lead.strip(),
            "rows": [{"label": r["label"], "kind": r["kind"], "temp": r["temp"], "delta": r["delta"],
                      "text": llm["rows"][r["id"]].strip()} for r in g["rows"]],
        })
    post = {
        "title": llm["title"].strip(),
        "issued": fmt_local(data["issued"]),
        "source": AFD_PAGE,
        "alerts": alerts,
        "storm": llm.get("storm"),
        "storm_line": (llm.get("storm_line") or "").strip() if llm.get("storm") is None else "",
        "now": {
            "temp": obs["temp"] if obs else None,
            "feels_like": obs["feels_like"] if obs else None,
            "summary": llm["now"]["summary"].strip(),
            "paragraphs": [t.strip() for t in llm["now"]["paragraphs"]],
        },
        "sections": sections,
        "closing": (llm.get("closing") or "").strip(),
    }
    return json.dumps(post, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------- main

def describe(data, groups, today):
    """Human-readable summary of what every source returned, for --check-sources."""
    obs = data["obs"]
    lines = [
        f"AFD issued {fmt_local(data['issued'])}, {len(data['afd'])} characters",
        f"Alerts in effect: {', '.join(a['event'] for a in data['alerts']) or 'none'}",
        f"Forecast periods: {len(data['periods'])}, first is {data['periods'][0]['name']}",
        f"Observation: {obs}" if obs else "Observation: none usable (the post will omit the big temperature)",
        f"Normals: {len(data['normals'])} days; today {data['normals'][f'{today.month:02d}-{today.day:02d}']}",
        f"Rows: {sum(len(g['rows']) for g in groups)} in sections {[g['heading'] for g in groups]}",
        f"Snow total: {snow_total(data['periods'])}",
    ]
    return "\n".join(lines)


def main(argv):
    dry = "--dry-run" in argv
    check = "--check-sources" in argv
    ua_contact = os.environ.get("NWS_CONTACT", "").strip()
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not ua_contact or (not key and not check):
        print("NWS_CONTACT and ANTHROPIC_API_KEY must both be set", file=sys.stderr)
        return 1
    now = datetime.datetime.now(UTC)
    today = datetime.date.fromisoformat(os.environ["BW_DATE"]) if os.environ.get("BW_DATE") else now.astimezone(TZ).date()
    out = ROOT / "posts" / f"{today.isoformat()}.json"
    if out.exists() and not check:
        print(f"{out.name} already exists; nothing to do")
        return 0
    try:
        data = fetch_all(f"BoringWeather/1.0 ({ua_contact})", now)
    except Skip as e:
        print(f"Not publishing: {e}", file=sys.stderr)
        return 1
    groups = group_rows(build_rows(data["periods"], data["normals"]), today)
    if check:
        print(describe(data, groups, today))
        return 0
    system = (ROOT / "AUTHORING.md").read_text(encoding="utf-8")
    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    user = build_user_message(data, groups, today)
    problems = []
    for attempt in range(2):
        prompt = user if not problems else user + "\n\nYour previous draft was rejected for these reasons. Fix them:\n- " + "\n- ".join(problems)
        try:
            llm = parse_response(call_claude(system, prompt, key, model))
        except ValueError as e:
            problems = [str(e)]
            continue
        problems = check_post(llm, data, groups, today)
        if not problems:
            text = assemble(llm, data, groups)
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
