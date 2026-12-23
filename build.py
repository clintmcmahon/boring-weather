#!/usr/bin/env python3
"""Builds the Boring Weather static site from posts/*.md into _site/.

Usage: python build.py [--posts DIR]

Post file: posts/YYYY-MM-DD.md

    title: Winter storm Tuesday night through Wednesday
    issued: 5:23 AM CST
    source: https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD
    ---
    ## Heading
    A paragraph.

    - A list item

Standard library only.
"""
import datetime
import email.utils
import html
import os
import pathlib
import re
import shutil
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent
STATIC = ROOT / "static"
OUT = ROOT / "_site"
# Public address of the site. Set SITE_URL when building (the workflow does this).
BASE = os.environ.get("SITE_URL", "https://boringweather.com").rstrip("/")
PREFIX = urllib.parse.urlparse(BASE).path.rstrip("/")
NAME = "Boring Weather"
TAGLINE = "Minnesota forecast. Just the forecast."
DEFAULT_SOURCE = "https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD"

CSS = """
body { max-width:40rem; margin:0 auto; padding:1.25rem 1rem 2rem; background:#f6f4ee; color:#2b2b2b;
  font:18px/1.7 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
h1 { font-size:1.6rem; line-height:1.25; margin:1.2rem 0 .3rem; }
h2 { font-size:1.25rem; margin:2rem 0 .4rem; }
p { margin:0 0 1rem; }
.site { font-size:1rem; margin:0; }
.site a { color:#2b2b2b; font-weight:bold; text-decoration:none; }
.strip { display:flex; gap:.25rem; list-style:none; margin:0 0 1.5rem; padding:0; }
.strip li { flex:1 1 0; min-width:0; text-align:center; padding:.5rem .1rem; border:1px solid #d8d4c8; border-radius:4px; display:flex; flex-direction:column; gap:.1rem; }
.strip .d { font-size:.8rem; font-weight:600; }
.strip .i { font-size:1.6rem; line-height:1.3; }
.strip .t { font-size:.95rem; }
.strip .t b, .strip .t span { display:block; }
.strip .t span { color:#5e5b54; }
.strip .c { font-size:.68rem; line-height:1.25; color:#5e5b54; }
.meta, .src, footer { color:#5e5b54; font-size:.9rem; }
ul { padding-left:1.3rem; }
li { margin-bottom:.4rem; }
a { color:#1a5aa6; }
ul.archive { list-style:none; padding:0; }
footer { margin-top:2.5rem; padding-top:1rem; border-top:1px solid #d8d4c8; }
"""


def esc(s):
    return html.escape(str(s), quote=True)


def inline(s):
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(s))


def md(text):
    """Headings (## ), paragraphs, bullet lists (- ) and **bold**. Everything else is escaped text."""
    out, para, items = [], [], []

    def flush():
        if para:
            out.append("<p>" + " ".join(para) + "</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")
            items.clear()

    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            flush()
        elif s.startswith("## "):
            flush()
            out.append(f"<h2>{inline(s[3:])}</h2>")
        elif s.startswith("- "):
            if para:
                flush()
            items.append(inline(s[2:]))
        else:
            if items:
                flush()
            para.append(inline(s))
    flush()
    return "\n".join(out)


def parse(path):
    text = path.read_text(encoding="utf-8")
    head, sep, body = text.partition("\n---\n")
    if not sep:
        raise ValueError(f"{path.name}: missing '---' line between header and body")
    meta = {}
    for line in head.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()
    if not meta.get("title"):
        raise ValueError(f"{path.name}: missing title")
    if not body.strip():
        raise ValueError(f"{path.name}: empty body")
    strip = []
    for chunk in filter(None, (c.strip() for c in meta.get("strip", "").split(";"))):
        f = [x.strip() for x in chunk.split("|")]
        if len(f) == 5:
            strip.append(dict(zip(("label", "icon", "high", "low", "cond"), f)))
    return {
        "strip": strip,
        "date": datetime.date.fromisoformat(path.stem),
        "title": meta["title"],
        "issued": meta.get("issued", ""),
        "source": meta.get("source") or DEFAULT_SOURCE,
        "body": body.strip(),
    }


def long_date(d):
    return f"{d.strftime('%A, %B')} {d.day}, {d.year}"


def path_for(d):
    return f"/{d.year:04d}/{d.month:02d}/{d.day:02d}/"


def url_for(d):
    return PREFIX + path_for(d)


def render_strip(days):
    if not days:
        return ""
    cells = "".join(
        f'<li><span class="d">{esc(x["label"])}</span><span class="i" aria-hidden="true">{esc(x["icon"])}</span>'
        f'<span class="t"><b>{esc(x["high"] or "–")}°</b> <span>{esc(x["low"] or "–")}°</span></span>'
        f'<span class="c">{esc(x["cond"])}</span></li>'
        for x in days)
    return f'<ul class="strip" aria-label="Highs, lows and conditions for the next six days">{cells}</ul>'


def render_post(p):
    issued = f" NWS forecast discussion issued {esc(p['issued'])}." if p["issued"] else ""
    return "\n".join([
        render_strip(p.get("strip", [])),
        f"<h1>{esc(p['title'])}</h1>",
        f'<p class="meta">{esc(long_date(p["date"]))}.{issued}</p>',
        md(p["body"]),
        f'<p class="src">Source: <a href="{esc(p["source"])}">NWS Twin Cities forecast discussion</a>. '
        "Summarized by an AI. For warnings and emergencies, use the National Weather Service directly.</p>",
    ])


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
<p class="site"><a href="{PREFIX}/">{NAME}</a> &middot; {TAGLINE}</p>
<main>
{body_html}
</main>
<footer>
<p>{NAME} summarizes the National Weather Service Twin Cities forecast discussion in plain language. For warnings and emergencies, use <a href="https://www.weather.gov/mpx/">weather.gov/mpx</a> or NOAA Weather Radio. <a href="{PREFIX}/feed.xml">RSS</a></p>
</footer>
</body>
</html>
"""


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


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
            f"<description>{esc(md(p['body']))}</description></item>"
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
        for path in sorted(posts_dir.glob("*.md")):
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
        title = f"{p['title']} | {NAME}"
        write(OUT / path_for(p["date"]).strip("/") / "index.html",
              page(title, render_post(p), path_for(p["date"]), p["title"]))

    if posts:
        main_html = render_post(posts[0])
        if len(posts) > 1:
            rows = "\n".join(
                f'<li>{p["date"].strftime("%b")} {p["date"].day}, {p["date"].year}: <a href="{url_for(p["date"])}">{esc(p["title"])}</a></li>'
                for p in posts[1:]
            )
            main_html += f'\n<h2>Earlier forecasts</h2>\n<ul class="archive">\n{rows}\n</ul>'
        desc = posts[0]["title"]
    else:
        main_html = "<p>The first forecast is coming soon.</p>"
        desc = TAGLINE
    write(OUT / "index.html", page(f"{NAME}: Minnesota weather forecast, just the forecast", main_html, "/", desc))
    write(OUT / "feed.xml", feed(posts))
    write(OUT / "404.html",
          page(f"Not found | {NAME}", f'<h1>Not found</h1><p><a href="{PREFIX}/">Go to the latest forecast.</a></p>', "/404.html", "Page not found"))
    print(f"Built {len(posts)} post(s) into {OUT}")


if __name__ == "__main__":
    main()
