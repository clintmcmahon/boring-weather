"""Offline tests for scripts/daily.py and build.py. Run: python -m unittest discover -s scripts -v

Fixtures are the real NWS Twin Cities discussion and point forecast for 2026-12-21.
Normals for 12-23 onward in normals_sample.csv are placeholders for the tests.
"""
import copy
import datetime
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build  # noqa: E402
import daily  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
TODAY = datetime.date(2026, 12, 21)
UTC = datetime.timezone.utc

# (name, start, is_day, temp, wind, precip chance, detailed forecast), from the NWS point forecast.
RAW = [
    ("Today", "2026-12-21T06:00", True, 39, "ESE 5 to 15 mph", None,
     "Mostly cloudy, with a high near 39. East southeast wind 5 to 15 mph, with gusts as high as 30 mph."),
    ("Tonight", "2026-12-21T18:00", False, 34, "ESE 5 to 15 mph", 20,
     "A slight chance of drizzle after 5am. Mostly cloudy, with a low around 34. East southeast wind 5 to 15 mph, with gusts as high as 25 mph."),
    ("Tuesday", "2026-12-22T06:00", True, 43, "N 5 to 10 mph", None,
     "A chance of drizzle, mainly after 4pm. Cloudy, with a high near 43. Light and variable wind becoming north northwest 5 to 10 mph in the morning."),
    ("Tuesday Night", "2026-12-22T18:00", False, 25, "NNW 5 to 15 mph", 50,
     "A chance of drizzle before 1am, then a chance of drizzle and snow between 1am and 2am, then a chance of snow after 2am. Cloudy, with a low around 25. North northwest wind 5 to 15 mph. Chance of precipitation is 50%. New snow accumulation of less than a half inch possible."),
    ("Wednesday", "2026-12-23T06:00", True, 29, "NNW 15 to 20 mph", 80,
     "Snow. High near 29. Blustery, with a north northwest wind 15 to 20 mph, with gusts as high as 35 mph. Chance of precipitation is 80%. New snow accumulation of 3 to 5 inches possible."),
    ("Wednesday Night", "2026-12-23T18:00", False, 13, "NW 20 mph", 70,
     "Snow likely. Mostly cloudy, with a low around 13. Blustery, with a northwest wind around 20 mph, with gusts as high as 35 mph. Chance of precipitation is 70%. New snow accumulation of 1 to 3 inches possible."),
    ("Thursday", "2026-12-24T06:00", True, 21, "WNW 15 to 20 mph", 50,
     "A 50 percent chance of snow, mainly before noon. Mostly cloudy, with a high near 21. Blustery, with a west northwest wind 15 to 20 mph, with gusts as high as 35 mph."),
    ("Thursday Night", "2026-12-24T18:00", False, 10, "W 10 to 15 mph", None,
     "Partly cloudy, with a low around 10. West wind 10 to 15 mph, with gusts as high as 30 mph."),
    ("Christmas Day", "2026-12-25T06:00", True, 27, "SW 10 mph", None,
     "Mostly sunny, with a high near 27. Southwest wind around 10 mph."),
    ("Friday Night", "2026-12-25T18:00", False, 18, "W 5 to 10 mph", None,
     "Partly cloudy, with a low around 18. West wind 5 to 10 mph."),
    ("Saturday", "2026-12-26T06:00", True, 29, "WNW 5 to 10 mph", None,
     "Mostly sunny, with a high near 29. West northwest wind 5 to 10 mph."),
    ("Saturday Night", "2026-12-26T18:00", False, 14, "W 5 mph", None,
     "Partly cloudy, with a low around 14. West wind around 5 mph."),
    ("Sunday", "2026-12-27T06:00", True, 28, "W 5 mph", None,
     "Mostly sunny, with a high near 28. West wind around 5 mph."),
]


def periods():
    return [{"name": n, "start": s + ":00-06:00", "is_day": d, "temperature": t, "unit": "F", "wind": w,
             "short": "", "detail": det, "precip_chance": pop} for n, s, d, t, w, pop, det in RAW]


def make_data(alerts=True):
    return {
        "afd": (FIX / "afd_2026-12-21.txt").read_text(),
        "issued": datetime.datetime(2026, 12, 21, 11, 23, tzinfo=UTC),
        "alerts": [{"event": "Winter Storm Watch", "headline": "Winter Storm Watch issued December 21", "area": "Hennepin",
                    "onset": "2026-12-22T18:00:00-06:00", "ends": "2026-12-24T06:00:00-06:00", "description": "", "instruction": ""}]
        if alerts else [],
        "periods": periods(),
        "obs": {"time": "2026-12-21T15:53:00+00:00", "temp": 32, "feels_like": 25, "sky": "Overcast", "wind_mph": 8, "wind_from": "southeast"},
        "normals": daily.parse_normals((FIX / "normals_sample.csv").read_text(), min_rows=1),
    }


def good_llm():
    return json.loads((FIX / "llm_good_2026-12-21.json").read_text())


def groups_for(data):
    return daily.group_rows(daily.build_rows(data["periods"], data["normals"]), TODAY)


class Sources(unittest.TestCase):
    def test_normals_parse_and_round(self):
        n = make_data()["normals"]
        self.assertEqual(n["12-21"], (27.3, 13.3))
        self.assertEqual(n["12-22"], (27.1, 13.1))

    def test_normals_reject_short_file(self):
        with self.assertRaises(RuntimeError):
            daily.parse_normals((FIX / "normals_sample.csv").read_text())

    def test_observation(self):
        geo = {"properties": {"timestamp": "2026-12-21T15:53:00+00:00", "textDescription": "Overcast",
                              "temperature": {"value": 0.0}, "windChill": {"value": -3.9},
                              "windSpeed": {"value": 12.9, "unitCode": "wmoUnit:km_h-1"}, "windDirection": {"value": 130}}}
        now = datetime.datetime(2026, 12, 21, 16, 0, tzinfo=UTC)
        o = daily.obs_from(geo, now)
        self.assertEqual((o["temp"], o["feels_like"], o["wind_mph"], o["wind_from"]), (32, 25, 8, "southeast"))
        self.assertIsNone(daily.obs_from(geo, now + datetime.timedelta(hours=5)))

    def test_observation_without_wind_chill(self):
        geo = {"properties": {"timestamp": "2026-12-21T15:53:00+00:00", "temperature": {"value": 0.0},
                              "windChill": {"value": None}, "heatIndex": {"value": None}}}
        o = daily.obs_from(geo, datetime.datetime(2026, 12, 21, 16, 0, tzinfo=UTC))
        self.assertIsNone(o["feels_like"])


class Derived(unittest.TestCase):
    def test_rows_normals_and_deltas(self):
        rows = daily.build_rows(periods(), make_data()["normals"])
        self.assertEqual(len(rows), 11)
        by = {r["id"]: r for r in rows}
        self.assertEqual((by["R1"]["label"], by["R1"]["normal"], by["R1"]["delta"]), ("Tue", 27, 16))
        self.assertEqual((by["R2"]["label"], by["R2"]["normal"], by["R2"]["delta"]), ("Tue night", 13, 12))
        self.assertEqual(by["R5"]["delta"], -6)
        self.assertEqual(by["R7"]["label"], "Fri")
        self.assertEqual(by["R7"]["delta"], 0)

    def test_groups(self):
        g = groups_for(make_data())
        self.assertEqual([x["heading"] for x in g], ["Tuesday through Wednesday", "Thursday through Sunday"])
        self.assertEqual([len(x["rows"]) for x in g], [4, 7])

    def test_temp_changes(self):
        ch = dict(daily.temp_changes([r for g in groups_for(make_data()) for r in g["rows"]]))
        self.assertEqual(ch["Tue to Wed"], -14)
        self.assertEqual(ch["Wed to Thu"], -8)

    def test_snow_total_is_sum_of_ranges(self):
        st = daily.snow_total(periods())
        self.assertEqual((st["low"], st["high"]), (4.0, 8.0))

    def test_zulu_hours_get_local_time(self):
        out = daily.annotate_zulu("by 09z-12z and spread", TODAY)
        self.assertIn("09z [3 a.m. local]", out)
        self.assertIn("12z [6 a.m. local]", out)

    def test_prompt_has_rows_sections_and_annotations(self):
        data = make_data()
        msg = daily.build_user_message(data, groups_for(data), TODAY)
        for s in ("R1 | Tue | high 43F | normal 27F | +16", "SECTION 2: Thursday through Sunday", "4 to 8 inches",
                  "[3 a.m. local]", "Feels like: 25F", "Event: Winter Storm Watch", "Tue to Wed: -14"):
            self.assertIn(s, msg)


class Checks(unittest.TestCase):
    def setUp(self):
        self.data = make_data()
        self.groups = groups_for(self.data)

    def check(self, llm, data=None):
        return daily.check_post(llm, data or self.data, self.groups, TODAY)

    def test_good_post_passes(self):
        self.assertEqual(self.check(good_llm()), [])

    def test_invented_number_rejected(self):
        llm = good_llm()
        llm["storm"]["timeline"][2]["what"] = "1000 inches an hour is possible."
        self.assertTrue(any("Number 1000" in p for p in self.check(llm)))

    def test_alert_missing_rejected(self):
        llm = good_llm()
        llm["alerts"] = []
        self.assertTrue(any("alerts" in p for p in self.check(llm)))

    def test_alert_headline_needs_event_name(self):
        llm = good_llm()
        llm["alerts"][0]["headline"] = "Big storm coming"
        self.assertTrue(any("event name" in p for p in self.check(llm)))

    def test_storm_required_with_storm_alert(self):
        llm = good_llm()
        llm["storm"] = None
        llm["storm_line"] = "No storm."
        self.assertTrue(any("storm" in p and "null" in p for p in self.check(llm)))

    def test_no_alert_no_storm_is_fine(self):
        data = make_data(alerts=False)
        llm = good_llm()
        llm["alerts"] = []
        llm["storm"] = None
        llm["storm_line"] = "No storm in the forecast through Sunday."
        self.assertEqual(self.check(llm, data), [])

    def test_row_must_say_what_falls(self):
        llm = good_llm()
        llm["rows"]["R9"] = "Mostly sunny. West-northwest wind 5 to 10 mph."
        self.assertTrue(any("R9" in p and "what falls" in p for p in self.check(llm)))

    def test_row_must_say_when_if_source_does(self):
        llm = good_llm()
        llm["rows"]["R5"] = "50% chance of snow. West-northwest wind 15 to 20 mph, gusts to 35."
        self.assertTrue(any("R5" in p and "when" in p for p in self.check(llm)))

    def test_missing_row_rejected(self):
        llm = good_llm()
        del llm["rows"]["R4"]
        self.assertTrue(any("R4" in p for p in self.check(llm)))

    def test_right_now_must_compare_to_normal(self):
        llm = good_llm()
        llm["now"]["paragraphs"] = ["The high is 39 and the low is 34."]
        self.assertTrue(any("normal" in p for p in self.check(llm)))

    def test_jargon_and_exclamation(self):
        llm = good_llm()
        llm["closing"] = "Watch the p-type and the PWAT!"
        probs = self.check(llm)
        self.assertTrue(any("p-type" in p for p in probs))
        self.assertTrue(any("exclamation" in p for p in probs))

    def test_title_length(self):
        llm = good_llm()
        llm["title"] = "A very long headline that goes on past eight words"
        self.assertTrue(any("8 words" in p for p in self.check(llm)))

    def test_parse_response_strips_fences(self):
        self.assertEqual(daily.parse_response('```json\n{"a": 1}\n```'), {"a": 1})
        with self.assertRaises(ValueError):
            daily.parse_response("no json here")


class Assembly(unittest.TestCase):
    def setUp(self):
        self.data = make_data()
        self.groups = groups_for(self.data)

    def assembled(self):
        return json.loads(daily.assemble(good_llm(), self.data, self.groups))

    def test_program_fields_come_from_data_not_model(self):
        p = self.assembled()
        self.assertEqual((p["now"]["temp"], p["now"]["feels_like"]), (32, 25))
        self.assertEqual(p["alerts"][0]["event"], "Winter Storm Watch")
        self.assertEqual(p["sections"][0]["rows"][0]["delta"], 16)
        self.assertEqual(p["sections"][0]["rows"][0]["temp"], 43)
        self.assertEqual(p["issued"], "5:23 AM CST")

    def test_site_generator_accepts_it(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "2026-12-21.json"
            path.write_text(daily.assemble(good_llm(), self.data, self.groups))
            post = build.parse(path)
            self.assertEqual(post["date"], TODAY)

    def test_example_in_repo_is_current_output(self):
        ex = json.loads((ROOT / "examples" / "2026-12-21.json").read_text())
        self.assertEqual(ex, self.assembled())


class Rendering(unittest.TestCase):
    def render(self, mutate=None):
        data = make_data()
        post = json.loads(daily.assemble(good_llm(), data, groups_for(data)))
        if mutate:
            mutate(post)
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "2026-12-21.json"
            path.write_text(json.dumps(post))
            return build.render_post(build.parse(path))

    def test_order_is_alert_storm_now_sections(self):
        h = self.render()
        marks = ['class="alert"', "<h2>The storm</h2>", "<h2>Right now</h2>",
                 "<h2>Tuesday through Wednesday</h2>", "<h2>Thursday through Sunday</h2>"]
        pos = [h.index(m) for m in marks]
        self.assertEqual(pos, sorted(pos))

    def test_feels_like_and_chips(self):
        h = self.render()
        self.assertIn("It feels like 25 outside. Overcast, southeast wind 8 mph.", h)
        self.assertIn('class="chip warm">+16', h)
        self.assertIn('class="chip cold">&minus;6', h)
        self.assertIn('class="chip even">normal', h)

    def test_no_feels_like_when_missing(self):
        def m(p):
            p["now"]["feels_like"] = None
        self.assertNotIn("feels like", self.render(m))

    def test_quiet_day_shows_storm_line(self):
        def m(p):
            p["alerts"], p["storm"], p["storm_line"] = [], None, "No storm in the forecast through Sunday."
        h = self.render(m)
        self.assertIn("Storm watch:", h)
        self.assertNotIn("<h2>The storm</h2>", h)

    def test_text_is_escaped(self):
        def m(p):
            p["closing"] = "<script>alert(1)</script>"
        self.assertNotIn("<script>", self.render(m))

    def test_parse_rejects_bad_posts(self):
        data = make_data()
        post = json.loads(daily.assemble(good_llm(), data, groups_for(data)))
        for bad in (lambda p: p.pop("now"), lambda p: p.update(sections=[]), lambda p: p["alerts"][0].pop("url")):
            q = copy.deepcopy(post)
            bad(q)
            with tempfile.TemporaryDirectory() as d:
                path = pathlib.Path(d) / "2026-12-21.json"
                path.write_text(json.dumps(q))
                with self.assertRaises(ValueError):
                    build.parse(path)


if __name__ == "__main__":
    unittest.main()
