"""Offline tests for scripts/daily.py. Run: python -m unittest discover -s scripts -p 'test_*.py'

Fixtures follow the api.weather.gov response shapes. They are hand-written, not recorded,
so the first live run is still the real test of the fetch code.
"""
import datetime
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import daily  # noqa: E402

TODAY = datetime.date(2026, 12, 21)
ISSUED = datetime.datetime(2026, 12, 21, 7, 17, tzinfo=datetime.timezone.utc)  # 1:17 AM CST

LISTING = {"@graph": [
    {"id": "old", "issuanceTime": "2026-12-20T05:00:00+00:00"},
    {"id": "new", "issuanceTime": "2026-12-21T07:17:00+00:00"},
]}
ALERTS = {"features": [{"properties": {
    "event": "Winter Storm Watch", "headline": "Winter Storm Watch issued December 21",
    "areaDesc": "Hennepin; Ramsey", "onset": "2026-12-23T00:00:00+00:00", "ends": "2026-12-24T12:00:00+00:00",
    "description": "Heavy snow. Total snow accumulations of 6 inches or greater. Winds could gust as high as 40 mph.",
    "instruction": "Travel could be very difficult.",
}}]}
FORECAST = {"properties": {"periods": [
    {"name": "Wednesday", "startTime": "2026-12-23T06:00:00-06:00", "temperature": 29, "temperatureUnit": "F",
     "windSpeed": "15 to 20 mph", "windDirection": "NNW", "shortForecast": "Snow",
     "detailedForecast": "Snow. New snow accumulation of 3 to 5 inches possible. Wind gusts as high as 40 mph.",
     "probabilityOfPrecipitation": {"value": 80}},
]}}


def data(alerts=True):
    return {
        "afd": "Area Forecast Discussion\nMore than 6 inches is likely by early Thursday.",
        "issued": ISSUED,
        "alerts": daily.alerts_from(ALERTS) if alerts else [],
        "periods": daily.periods_from(FORECAST),
    }


GOOD = """=== Minnesota forecast
Alert :: Winter Storm Watch for Minneapolis, 6 PM Tuesday to 6 AM Thursday.
Wednesday :: Snow. 3 to 5 inches possible. Gusts as high as 40 mph.
"""


class Parsing(unittest.TestCase):
    def test_latest_product_picks_newest(self):
        self.assertEqual(daily.latest_product(LISTING)["id"], "new")

    def test_alerts_and_periods_normalize(self):
        d = data()
        self.assertEqual(d["alerts"][0]["event"], "Winter Storm Watch")
        self.assertEqual(d["periods"][0]["precip_chance"], 80)
        self.assertEqual(d["periods"][0]["wind"], "NNW 15 to 20 mph")

    def test_split_response(self):
        title, body = daily.split_response("TITLE: Snow Wednesday\n" + GOOD)
        self.assertEqual(title, "Snow Wednesday")
        self.assertTrue(body.startswith("==="))
        with self.assertRaises(ValueError):
            daily.split_response("Here is your post\n" + GOOD)


class Checks(unittest.TestCase):
    def test_good_post_passes(self):
        self.assertEqual(daily.check_post("Snow Wednesday", GOOD, data(), TODAY), [])

    def test_invented_number_fails(self):
        bad = GOOD.replace("3 to 5", "8 to 12")
        problems = daily.check_post("Snow Wednesday", bad, data(), TODAY)
        self.assertTrue(any("Number 8" in p for p in problems))
        self.assertTrue(any("Number 12" in p for p in problems))

    def test_missing_alert_fails(self):
        no_alert = "=== Minnesota forecast\nWednesday :: Snow. 3 to 5 inches possible.\n"
        problems = daily.check_post("Snow Wednesday", no_alert, data(), TODAY)
        self.assertTrue(any("Winter Storm Watch" in p for p in problems))

    def test_no_alert_data_needs_no_alert(self):
        quiet = "=== Minnesota forecast\nWednesday :: Snow. 3 to 5 inches possible.\n"
        self.assertEqual(daily.check_post("Snow Wednesday", quiet, data(alerts=False), TODAY), [])

    def test_jargon_and_exclamation_fail(self):
        problems = daily.check_post("Snow!", GOOD + "Note :: PWAT is high.\n", data(), TODAY)
        self.assertTrue(any("exclamation" in p.lower() for p in problems))
        self.assertTrue(any("PWAT" in p for p in problems))

    def test_knots_convert(self):
        d = data()
        d["afd"] += "\nFRI...Wind SSE 10-15G25kts."
        body = GOOD + "Friday :: Gusts to 29 mph.\n"
        self.assertEqual(daily.check_post("Snow Wednesday", body, d, TODAY), [])


class Assembly(unittest.TestCase):
    def test_header_comes_from_data_not_model(self):
        text = daily.assemble("Snow Wednesday", GOOD, data())
        self.assertIn("alert: true", text)
        self.assertIn(f"alert_url: {daily.ALERT_PAGE}", text)
        self.assertIn("issued: 1:17 AM CST", text)
        self.assertIn("\n---\n=== Minnesota forecast", text)

    def test_assembled_post_builds(self):
        import tempfile
        import build
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "2026-12-21.md"
            p.write_text(daily.assemble("Snow Wednesday", GOOD, data()), encoding="utf-8")
            post = build.parse(p)
            self.assertTrue(post["alert"])


if __name__ == "__main__":
    unittest.main()
