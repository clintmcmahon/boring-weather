#!/usr/bin/env python3
"""Builds the Boring Weather static site from posts/*.json into _site/.

Usage: python build.py [--posts DIR]

Post file: posts/YYYY-MM-DD.json. scripts/daily.py writes it; AUTHORING.md
describes the fields. Standard library only.
"""
import datetime
import email.utils
import html
import json
import os
import pathlib
import shutil
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent
STATIC = ROOT / "static"
OUT = ROOT / "_site"
# Public address of the site. Set SITE_URL when building (the workflow does this).
# A project site lives under a path, for example https://user.github.io/repo, and
# every internal link needs that path as a prefix.
BASE = os.environ.get("SITE_URL", "https://boringweather.com").rstrip("/")
PREFIX = urllib.parse.urlparse(BASE).path.rstrip("/")
NAME = "Boring Weather"
TAGLINE = "Minnesota forecast. Just the forecast."
DEFAULT_SOURCE = "https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD"

CSS = """
:root { --bg:#fff; --fg:#1c1c1c; --muted:#5f6368; --rule:#e6e6e6; --card:#f4f4f2; --link:#0b57d0;
  --al-bg:#fdecea; --al-bd:#f1b5b0; --al-fg:#8c1d18;
  --warm-bg:#fdf0d5; --warm-fg:#7a4b00; --cold-bg:#e3eefc; --cold-fg:#0b3f85; --even-bg:#ececec; --even-fg:#4a4a4a; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#141414; --fg:#ececec; --muted:#a0a4a8; --rule:#2e2e2e; --card:#1f1f1f; --link:#8ab4f8;
    --al-bg:#3a1b19; --al-bd:#7a3430; --al-fg:#f5b8b3;
    --warm-bg:#3d2e10; --warm-fg:#f1cf8f; --cold-bg:#16304f; --cold-fg:#a9c9f5; --even-bg:#2a2a2a; --even-fg:#c4c4c4; }
}
* { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; }
body { margin:0; background:var(--bg); color:var(--fg);
  font:17px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
main, header, footer { max-width:42rem; margin:0 auto; padding:0 18px; }
header { padding-top:22px; padding-bottom:8px; }
header a { color:var(--fg); text-decoration:none; }
.name { font-size:1.1rem; font-weight:700; }
.tag { color:var(--muted); font-size:.9rem; margin:2px 0 0; }
main { padding-top:8px; padding-bottom:24px; }
a { color:var(--link); }
h1.meta { font-size:.85rem; font-weight:400; color:var(--muted); margin:6px 0 12px; }
h2 { font-size:1.2rem; margin:2rem 0 .5rem; }
h3 { font-size:.9rem; font-weight:600; color:var(--muted); margin:1.25rem 0 .35rem; }
p { margin:0 0 .8rem; }
.alert { background:var(--al-bg); border:1px solid var(--al-bd); border-radius:12px; padding:.8rem 1.1rem; margin:0 0 .9rem; }
.alert .hd { color:var(--al-fg); font-weight:600; margin:0; }
.alert p { margin:.25rem 0 0; font-size:.95rem; }
.alert .more { font-size:.85rem; }
.stormline { background:var(--card); border-radius:12px; padding:.7rem 1.1rem; }
.now { display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; margin:0 0 .5rem; }
.now .big { font-size:2.8rem; font-weight:600; line-height:1; }
.row { display:grid; grid-template-columns:5.2rem 3.6rem 4.4rem minmax(0,1fr); gap:10px; padding:10px 0;
  border-top:1px solid var(--rule); align-items:baseline; }
.row b { font-weight:600; }
.row small { display:block; color:var(--muted); font-size:.72rem; line-height:1.2; }
.chip { display:inline-block; font-size:.8rem; padding:1px 8px; border-radius:8px; white-space:nowrap; }
.chip.warm { background:var(--warm-bg); color:var(--warm-fg); }
.chip.cold { background:var(--cold-bg); color:var(--cold-fg); }
.chip.even { background:var(--even-bg); color:var(--even-fg); }
.tl { display:grid; grid-template-columns:9.5rem minmax(0,1fr); gap:12px; padding:8px 0; border-top:1px solid var(--rule); }
.tl span:first-child { color:var(--muted); font-size:.88rem; }
.cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(9.5rem,1fr)); gap:12px; margin:1rem 0; }
.card { background:var(--card); border-radius:8px; padding:.7rem 1rem; }
.card small { display:block; color:var(--muted); font-size:.8rem; line-height:1.35; }
.card strong { font-size:1.35rem; font-weight:600; }
@media (max-width: 520px) {
  .row { grid-template-columns:auto auto 1fr; gap:4px 14px; }
  .row > span:last-child { grid-column:1 / -1; }
  .row small { display:inline; margin-left:3px; }
  .tl { grid-template-columns:1fr; gap:2px; }
}
.src { color:var(--muted); font-size:.88rem; margin:1.5rem 0 0; }
.archive-wrap { margin-top:2.2em; }
.archive-wrap h2 { font-size:1.1rem; margin:0 0 .5em; }
ul.archive { list-style:none; padding:0; margin:0; }
ul.archive li { padding:6px 0; border-bottom:1px solid var(--rule); }
ul.archive time { color:var(--muted); font-size:.85rem; display:inline-block; min-width:7.5em; }
footer { padding-top:16px; padding-bottom:40px; border-top:1px solid var(--rule); color:var(--muted); font-size:.85rem; }
"""


def esc(s):
    return html.escape(str(s), quote=True)


# ---------------------------------------------------------------- parsing

def _need(cond, name, msg):
    if not cond:
        raise ValueError(f"{name}: {msg}")


def _str(v):
    return isinstance(v, str) and v.strip() != ""


def parse(path):
    name = path.name
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{name}: not valid JSON ({e})") from e
    _need(isinstance(d, dict), name, "top level must be an object")
    _need(_str(d.get("title")), name, "missing title")
    alerts = d.get("alerts", [])
    _need(isinstance(alerts, list), name, "alerts must be a list")
    for a in alerts:
        _need(isinstance(a, dict) and all(_str(a.get(k)) for k in ("event", "headline", "text", "url")),
              name, "each alert needs event, headline, text and url")
    storm = d.get("storm")
    if storm is None:
        _need(_str(d.get("storm_line")), name, "no storm: storm_line is required")
    else:
        _need(isinstance(storm, dict) and _str(storm.get("track")) and _str(storm.get("how_sure")),
              name, "storm needs track and how_sure")
        _need(isinstance(storm.get("timeline"), list) and storm["timeline"], name, "storm needs a timeline")
        for t in storm["timeline"]:
            _need(isinstance(t, dict) and _str(t.get("when")) and _str(t.get("what")), name, "timeline items need when and what")
        for c in storm.get("amounts", []):
            _need(isinstance(c, dict) and _str(c.get("label")) and _str(c.get("value")), name, "amount cards need label and value")
    now = d.get("now")
    _need(isinstance(now, dict) and _str(now.get("summary")), name, "now.summary is required")
    _need(isinstance(now.get("paragraphs"), list) and now["paragraphs"], name, "now.paragraphs is required")
    secs = d.get("sections")
    _need(isinstance(secs, list) and secs, name, "sections is required")
    for s in secs:
        _need(isinstance(s, dict) and _str(s.get("heading")) and isinstance(s.get("rows"), list) and s["rows"],
              name, "each section needs a heading and rows")
        for r in s["rows"]:
            _need(isinstance(r, dict) and _str(r.get("label")) and _str(r.get("text")) and r.get("kind") in ("high", "low")
                  and isinstance(r.get("temp"), (int, float)), name, "rows need label, kind, temp and text")
    return {
        "date": datetime.date.fromisoformat(path.stem),
        "title": d["title"],
        "issued": d.get("issued", ""),
        "source": d.get("source") or DEFAULT_SOURCE,
        "alerts": alerts,
        "storm": storm,
        "storm_line": d.get("storm_line", ""),
        "now": now,
        "sections": secs,
        "closing": d.get("closing", ""),
    }


# ---------------------------------------------------------------- rendering

def long_date(d):
    return f"{d.strftime('%A, %B')} {d.day}, {d.year}"


def path_for(d):
    return f"/{d.year:04d}/{d.month:02d}/{d.day:02d}/"


def url_for(d):
    return PREFIX + path_for(d)


def chip(delta):
    if delta is None:
        return ""
    if delta > 0:
        return f'<i class="chip warm">+{delta}</i>'
    if delta < 0:
        return f'<i class="chip cold">&minus;{abs(delta)}</i>'
    return '<i class="chip even">normal</i>'


def render_row(r):
    cap = "high" if r["kind"] == "high" else "low"
    return (
        f'<div class="row"><b>{esc(r["label"])}</b>'
        f'<span>{esc(round(r["temp"]))}&deg;<small>{cap}</small></span>'
        f'<span>{chip(r.get("delta"))}</span><span>{esc(r["text"])}</span></div>'
    )


def render_storm(s):
    out = ["<h2>The storm</h2>", "<h3>Where it's coming from</h3>", f"<p>{esc(s['track'])}</p>", "<h3>What it does here</h3>"]
    for t in s["timeline"]:
        out.append(f'<div class="tl"><span>{esc(t["when"])}</span><span>{esc(t["what"])}</span></div>')
    cards = s.get("amounts", [])
    if cards:
        out.append('<div class="cards">')
        for c in cards:
            note = f"<small>{esc(c['note'])}</small>" if c.get("note") else ""
            out.append(f'<div class="card"><small>{esc(c["label"])}</small><strong>{esc(c["value"])}</strong>{note}</div>')
        out.append("</div>")
    out.append(f"<p><b>How sure:</b> {esc(s['how_sure'])}</p>")
    return "\n".join(out)


def render_post(p):
    out = []
    issued = f" &middot; Updated {esc(p['issued'])}" if p["issued"] else ""
    out.append(f'<h1 class="meta">{esc(long_date(p["date"]))}{issued}</h1>')
    for a in p["alerts"]:
        out.append(
            f'<div class="alert" role="alert"><p class="hd">{esc(a["headline"])}</p><p>{esc(a["text"])}</p>'
            f'<p class="more"><a href="{esc(a["url"])}">Read the official alert</a></p></div>'
        )
    if p["storm"]:
        out.append(render_storm(p["storm"]))
    else:
        out.append(f'<p class="stormline"><b>Storm watch:</b> {esc(p["storm_line"])}</p>')
    now = p["now"]
    out.append("<h2>Right now</h2>")
    temp = now.get("temp")
    big = f'<span class="big">{esc(round(temp))}&deg;</span>' if isinstance(temp, (int, float)) else ""
    feels = ""
    if isinstance(now.get("feels_like"), (int, float)):
        feels = f"It feels like {round(now['feels_like'])} outside. "
    out.append(f'<div class="now">{big}<span>{esc(feels + now["summary"])}</span></div>')
    out.extend(f"<p>{esc(t)}</p>" for t in now["paragraphs"])
    for s in p["sections"]:
        out.append(f"<h2>{esc(s['heading'])}</h2>")
        if s.get("lead"):
            out.append(f"<p>{esc(s['lead'])}</p>")
        out.extend(render_row(r) for r in s["rows"])
    if p["closing"]:
        out.append(f'<p style="margin-top:1rem">{esc(p["closing"])}</p>')
    out.append(
        f'<p class="src">Written by an AI from the <a href="{esc(p["source"])}">NWS Twin Cities forecast discussion</a>, '
        "the NWS point forecast, current observations, and NOAA climate normals. "
        f'<time datetime="{p["date"].isoformat()}">{esc(long_date(p["date"]))}</time>.</p>'
    )
    return "\n".join(out)


def page(title, body_html, canonical, description):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{BASE}{canonical}">
<link rel="alternate" type="application/rss+xml" title="{NAME}" href="{PREFIX}/feed.xml">
<link rel="stylesheet" href="{PREFIX}/style.css">
</head>
<body>
<header>
<div class="name"><a href="{PREFIX}/">{NAME}</a></div>
<p class="tag">{TAGLINE}</p>
</header>
<main>
{body_html}
</main>
<footer>
<p>{NAME} summarizes the National Weather Service Twin Cities forecast discussion. Posts are written by an AI from that text and other NWS data, and the source is linked on every post. For warnings and emergencies, use <a href="https://www.weather.gov/mpx/">weather.gov/mpx</a> or NOAA Weather Radio.</p>
<p><a href="{PREFIX}/feed.xml">RSS</a></p>
</footer>
</body>
</html>
"""


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def feed_html(p):
    out = [f"<p><strong>{esc(a['headline'])}</strong> {esc(a['text'])}</p>" for a in p["alerts"]]
    if p["storm"]:
        out.append(f"<h2>The storm</h2><p>{esc(p['storm']['track'])}</p>")
        out.extend(f"<p><strong>{esc(t['when'])}</strong> {esc(t['what'])}</p>" for t in p["storm"]["timeline"])
        out.append(f"<p>How sure: {esc(p['storm']['how_sure'])}</p>")
    else:
        out.append(f"<p>Storm watch: {esc(p['storm_line'])}</p>")
    out.append("<h2>Right now</h2>")
    out.append(f"<p>{esc(p['now']['summary'])}</p>")
    out.extend(f"<p>{esc(t)}</p>" for t in p["now"]["paragraphs"])
    for s in p["sections"]:
        out.append(f"<h2>{esc(s['heading'])}</h2>")
        out.extend(f"<p><strong>{esc(r['label'])} {round(r['temp'])}&deg;</strong> {esc(r['text'])}</p>" for r in s["rows"])
    return "\n".join(out)


def feed(posts):
    now = email.utils.format_datetime(datetime.datetime.now(datetime.timezone.utc))
    items = []
    for p in posts[:20]:
        dt = datetime.datetime.combine(p["date"], datetime.time(12, 0), datetime.timezone.utc)
        link = BASE + path_for(p["date"])
        items.append(
            "<item>"
            f"<title>{esc(p['title'])}</title><link>{link}</link>"
            f'<guid isPermaLink="true">{link}</guid>'
            f"<pubDate>{email.utils.format_datetime(dt)}</pubDate>"
            f"<description>{esc(feed_html(p))}</description></item>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
        f"<title>{NAME}</title><link>{BASE}/</link><description>{esc(TAGLINE)}</description>"
        f"<language>en-us</language><lastBuildDate>{now}</lastBuildDate>"
        + "".join(items)
        + "</channel></rss>\n"
    )


def main():
    posts_dir = ROOT / "posts"
    if "--posts" in sys.argv:
        posts_dir = pathlib.Path(sys.argv[sys.argv.index("--posts") + 1]).resolve()
    posts = []
    if posts_dir.exists():
        for path in sorted(posts_dir.glob("*.json")):
            posts.append(parse(path))
    posts.sort(key=lambda p: p["date"], reverse=True)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    write(OUT / "style.css", CSS.strip() + "\n")
    if STATIC.exists():
        for f in STATIC.iterdir():
            if f.is_file():
                shutil.copy(f, OUT / f.name)

    for p in posts:
        title = f"Minnesota forecast for {long_date(p['date'])} | {NAME}"
        write(OUT / path_for(p["date"]).strip("/") / "index.html",
              page(title, render_post(p), path_for(p["date"]), p["title"]))

    if posts:
        latest = posts[0]
        main_html = render_post(latest)
        if len(posts) > 1:
            rows = "\n".join(
                f'<li><time datetime="{p["date"].isoformat()}">{p["date"].strftime("%b")} {p["date"].day}, {p["date"].year}</time>'
                f'<a href="{url_for(p["date"])}">{esc(p["title"])}</a></li>'
                for p in posts[1:]
            )
            main_html += f'\n<section class="archive-wrap"><h2>Earlier forecasts</h2><ul class="archive">\n{rows}\n</ul></section>'
        desc = latest["title"]
    else:
        main_html = "<p>The first forecast is coming soon.</p>"
        desc = TAGLINE
    write(OUT / "index.html", page(f"{NAME}: Minnesota weather forecast, just the forecast", main_html, "/", desc))
    write(OUT / "feed.xml", feed(posts))
    write(OUT / "404.html",
          page(f"Not found | {NAME}", f'<h1 class="meta">Not found</h1><p><a href="{PREFIX}/">Go to today\'s forecast.</a></p>', "/404.html", "Page not found"))
    print(f"Built {len(posts)} post(s) into {OUT}")


if __name__ == "__main__":
    main()
