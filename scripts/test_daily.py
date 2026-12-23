"""Offline tests for scripts/daily.py and build.py. Run: python -m unittest discover -s scripts -v

The fixture is the real NWS Twin Cities discussion issued 523 AM CST Mon Dec 21 2026.
"""
import datetime
import html
import io
import json
import urllib.error
from unittest import mock
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build  # noqa: E402
import daily  # noqa: E402

AFD = (ROOT / "tests" / "fixtures" / "afd_2026-12-21.txt").read_text()
TODAY = datetime.date(2026, 12, 21)
ISSUED = datetime.datetime(2026, 12, 21, 5, 23, tzinfo=daily.TZ)
POST = ROOT / "tests" / "fixtures" / "posts" / "2026-12-21.md"


def daily_short(body):
    return daily.first_section(body)


def page_html(text=AFD):
    return ("<html><body><div class='nav'><a href='/'>Home</a></div>"
            f"<pre class=\"glossaryProduct\">{html.escape(text)}</pre><pre>other</pre></body></html>")


class Fetching(unittest.TestCase):
    def test_extract_product_from_page(self):
        text = daily.extract_product(page_html())
        self.assertIn("Area Forecast Discussion", text)
        self.assertIn("Winter Storm Watch", text)
        self.assertIn("won`t", text)

    def test_extract_unescapes_entities_and_strips_tags(self):
        wrapped = "<pre>Area Forecast Discussion <a href='x'>link</a> 5 &lt; 6 &amp; more</pre>"
        self.assertEqual(daily.extract_product(wrapped), "Area Forecast Discussion link 5 < 6 & more")

    def test_page_without_discussion_is_rejected(self):
        with self.assertRaises(ValueError):
            daily.extract_product("<html><pre>Not the product</pre></html>")

    def test_issue_time(self):
        self.assertEqual(daily.issued_from(AFD), ISSUED)
        self.assertEqual(daily.issued_from("1023 AM CST Mon Dec 21 2026").hour, 10)
        self.assertEqual(daily.issued_from("1210 PM CST Mon Dec 21 2026").hour, 12)
        with self.assertRaises(ValueError):
            daily.issued_from("no time here")

    def test_utc_hours_get_local_time(self):
        out = daily.annotate_zulu("by 09z-12z and spread", TODAY)
        self.assertIn("09z [3 a.m. local]", out)
        self.assertIn("12z [6 a.m. local]", out)

    def test_prompt(self):
        msg = daily.build_user_message(AFD, ISSUED, TODAY)
        self.assertIn("Monday, December 21, 2026", msg)
        self.assertIn("[3 a.m. local]", msg)


class Checks(unittest.TestCase):
    def check(self, title, body):
        return daily.check_post(title, body, AFD, ISSUED, TODAY)

    def test_published_post_passes_the_checks(self):
        post = build.parse(POST)
        self.assertEqual(self.check(post["title"], post["body"]), [])

    def test_invented_number_rejected(self):
        self.assertTrue(any("Number 1000" in p for p in self.check("Storm", "## A\nExpect 1000 inches.")))

    def test_exclamation_rejected(self):
        self.assertTrue(any("exclamation" in p for p in self.check("Storm", "## A\nBig snow!")))

    def test_short_version_must_include_totals(self):
        body = "## The short version\nA storm is coming.\n\n## The storm\nNear or above 6 inches of snow."
        self.assertTrue(any("short version must include" in p for p in self.check("Storm", body)))
        ok = "## The short version\nA storm is coming with near or above 6 inches of snow.\n\n## The storm\nDetails."
        self.assertFalse(any("short version must include" in p for p in self.check("Storm", ok)))

    def test_published_post_is_short(self):
        post = build.parse(POST)
        self.assertLess(len(post["body"].split()), 600)
        self.assertIn("6 inches", daily_short(post["body"]))

    def test_glossary_section_rejected(self):
        self.assertTrue(any("glossary" in p for p in self.check("Storm", "## A\nok\n\n## Words explained\n- term: meaning")))

    def test_needs_headings(self):
        self.assertTrue(any("headings" in p for p in self.check("Storm", "Just a paragraph.")))

    def test_title_limit(self):
        self.assertTrue(any("Title" in p for p in self.check("One two three four five six seven eight nine", "## A\nok")))

    def test_length_limit(self):
        self.assertTrue(any("words" in p for p in self.check("Storm", "## A\n" + "word " * 1000)))

    def test_split_response(self):
        self.assertEqual(daily.split_response("TITLE: Snow Wednesday\n\n## A\nText"), ("Snow Wednesday", "## A\nText"))
        with self.assertRaises(ValueError):
            daily.split_response("## A\nNo title")

    def test_assemble_round_trips_through_the_site_generator(self):
        text = daily.assemble("Snow Wednesday", "## A\nText", ISSUED)
        self.assertIn("issued: 5:23 AM CST", text)
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "2026-12-21.md"
            path.write_text(text)
            self.assertEqual(build.parse(path)["title"], "Snow Wednesday")


class ApiCall(unittest.TestCase):
    def test_http_error_surfaces_the_reason(self):
        body = io.BytesIO(b'{"error":{"type":"invalid_request_error","message":"Your credit balance is too low"}}')
        err = urllib.error.HTTPError("https://api.anthropic.com/v1/messages", 400, "Bad Request", {}, body)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as cm:
                daily.call_claude("sys", "user", "key", "model")
        self.assertIn("HTTP 400", str(cm.exception))
        self.assertIn("credit balance is too low", str(cm.exception))

    def test_request_has_no_sampling_parameters(self):
        seen = {}

        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake(req, timeout=0):
            seen.update(json.loads(req.data))
            return Resp(b'{"content":[{"type":"text","text":"TITLE: x"}]}')

        with mock.patch("urllib.request.urlopen", side_effect=fake):
            self.assertEqual(daily.call_claude("sys", "user", "key", "claude-sonnet-5-5"), "TITLE: x")
        self.assertNotIn("temperature", seen)
        self.assertEqual(seen["model"], "claude-sonnet-5-5")


def _period(start, day, temp, cond):
    return {"startTime": start, "isDaytime": day, "temperature": temp, "shortForecast": cond}


class Strip(unittest.TestCase):
    PERIODS = [
        _period("2026-12-23T06:00:00-06:00", True, 31, "Chance Snow Showers"),
        _period("2026-12-23T18:00:00-06:00", False, 18, "Snow Likely"),
        _period("2026-12-24T06:00:00-06:00", True, 20, "Mostly Sunny"),
        _period("2026-12-24T18:00:00-06:00", False, 5, "Clear"),
    ]

    def test_pairs_highs_and_lows_by_day(self):
        days = daily.strip_from_periods(self.PERIODS, datetime.date(2026, 12, 23))
        self.assertEqual([(d["label"], d["high"], d["low"]) for d in days], [("Today", 31, 18), ("Thu", 20, 5)])

    def test_tonight_only_has_no_high(self):
        days = daily.strip_from_periods(self.PERIODS[1:], datetime.date(2026, 12, 23))
        self.assertIsNone(days[0]["high"])
        self.assertEqual(days[0]["low"], 18)

    def test_emoji(self):
        self.assertEqual(daily.emoji_for("Freezing Rain"), "\U0001f9ca")
        self.assertEqual(daily.emoji_for("Snow Showers Likely"), "\U0001f328\ufe0f")
        self.assertEqual(daily.emoji_for("Partly Cloudy"), "\u26c5")
        self.assertEqual(daily.emoji_for("Sunny"), "\u2600\ufe0f")

    def test_strip_survives_save_and_renders_first(self):
        days = daily.strip_from_periods(self.PERIODS, datetime.date(2026, 12, 23))
        issued = datetime.datetime(2026, 12, 23, 5, 0, tzinfo=daily.TZ)
        text = daily.assemble("Snow today", "## Short\n\nBody.", issued, days)
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "2026-12-23.md"
            path.write_text(text, encoding="utf-8")
            post = build.parse(path)
        self.assertEqual(len(post["strip"]), 2)
        html_out = build.render_post(post)
        self.assertTrue(html_out.startswith('<ul class="strip"'))
        self.assertIn("31\u00b0", html_out)

    def test_no_strip_when_forecast_missing(self):
        issued = datetime.datetime(2026, 12, 23, 5, 0, tzinfo=daily.TZ)
        self.assertNotIn("strip:", daily.assemble("t", "## a\n\nb", issued))
        self.assertNotIn('class="strip"', build.render_post({**build.parse(POST), "strip": []}))


class NoBullets(unittest.TestCase):
    def test_lists_are_rejected(self):
        body = "## The short version\n\nSnow of 5 inches.\n\n- Snow: 5 inches\n"
        problems = daily.check_post("Snow", body, "5 inches", datetime.datetime(2026, 12, 23, 5, tzinfo=daily.TZ), datetime.date(2026, 12, 23))
        self.assertTrue(any("bullet" in p for p in problems))


class Refreshing(unittest.TestCase):
    def test_header_records_the_exact_issue_time(self):
        text = daily.assemble("Snow Wednesday", "## A\nText", ISSUED)
        self.assertIn("issued_at: 2026-12-21T05:23:00-06:00", text)
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "2026-12-21.md"
            path.write_text(text)
            self.assertEqual(daily.existing_issued(path), ISSUED)
            self.assertEqual(build.parse(path)["issued"], "5:23 AM CST")

    def test_post_without_issued_at_reads_as_unknown(self):
        self.assertIsNone(daily.existing_issued(POST))

    def test_newer_discussion_compares_later(self):
        newer = ISSUED + datetime.timedelta(hours=6)
        self.assertTrue(newer > ISSUED)
        self.assertFalse(ISSUED >= newer)


class Saving(unittest.TestCase):
    def test_force_overwrite_replaces_the_post(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "2026-12-21.md"
            out.write_text(daily.assemble("Old title", "## A\nold", ISSUED))
            daily.save_post(out, daily.assemble("New title", "## A\nnew", ISSUED))
            self.assertEqual(build.parse(out)["title"], "New title")

    def test_bad_overwrite_keeps_the_old_post(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "2026-12-21.md"
            good = daily.assemble("Old title", "## A\nold", ISSUED)
            out.write_text(good)
            with self.assertRaises(ValueError):
                daily.save_post(out, "title: x\nno separator\n")
            self.assertEqual(out.read_text(), good)

    def test_bad_new_post_leaves_no_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "2026-12-21.md"
            with self.assertRaises(ValueError):
                daily.save_post(out, "title: x\nno separator\n")
            self.assertFalse(out.exists())


class Site(unittest.TestCase):
    def test_markdown_subset(self):
        h = build.md("## Heading\n\nA **bold** line\nsame paragraph.\n\n- one\n- two\n\nAfter list.")
        self.assertIn("<h2>Heading</h2>", h)
        self.assertIn("<p>A <strong>bold</strong> line same paragraph.</p>", h)
        self.assertIn("<ul><li>one</li><li>two</li></ul>", h)
        self.assertIn("<p>After list.</p>", h)

    def test_html_is_escaped(self):
        self.assertNotIn("<script>", build.md("## <script>x</script>\n\n<script>alert(1)</script>"))

    def test_rendered_post(self):
        h = build.render_post(build.parse(POST))
        self.assertIn("<h1>Winter storm Tuesday night through Wednesday</h1>", h)
        self.assertNotIn("Words explained", h)
        self.assertIn("an early heads-up", h)
        self.assertIn("NWS forecast discussion issued 5:23 AM CST", h)

    def test_parse_rejects_bad_files(self):
        for text in ("title: x\nno separator\n", "title:\n---\nbody\n", "title: x\n---\n\n"):
            with tempfile.TemporaryDirectory() as d:
                path = pathlib.Path(d) / "2026-12-21.md"
                path.write_text(text)
                with self.assertRaises(ValueError):
                    build.parse(path)


if __name__ == "__main__":
    unittest.main()
