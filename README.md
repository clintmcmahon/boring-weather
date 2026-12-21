# Boring Weather

Minnesota forecast. Just the forecast. Live at https://clintmcmahon.github.io/boring-weather/.

The site address comes from `SITE_URL` in `.github/workflows/pages.yml`. To move to a custom domain, set `SITE_URL` to it, add the domain as `static/CNAME`, and configure it in the repo's Pages settings.

A static site built from `posts/YYYY-MM-DD.md` by `build.py` (Python standard library only). Pushing to `main` builds and deploys to GitHub Pages through `.github/workflows/pages.yml`.

## Post format

```
title: Warm through Saturday, cooler Sunday
issued: 5:44 AM CDT
source: https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD
alert: false
alert_url:
---
Paragraphs separated by blank lines.

## Optional heading

More text.
```

When the NWS has any watch, warning, or advisory in effect, set `alert: true` and put the link to the alert in `alert_url`. The post then leads with a banner pointing to the official alert.

## Local build

```
python build.py
```

Output goes to `_site/`.

## One-time setup

In the repo settings under Pages, set the source to GitHub Actions. The custom domain comes from `static/CNAME`.

## Daily automation

`.github/workflows/daily.yml` runs every morning. `scripts/daily.py` pulls the latest NWS Twin Cities forecast discussion, the active alerts for Minneapolis, and the point forecast from api.weather.gov, then asks Claude to write the pages following `AUTHORING.md`. The program, not the model, writes the header (issue time, source, alert flag, alert link). Before anything is saved it checks that every number in the post appears in the fetched data, that every active alert is on page 1, that no agency shorthand is left in, and that `build.py` accepts the file. If a check fails twice, or the discussion is missing or older than 12 hours, nothing is published and the run fails so GitHub emails you.

One-time setup, in the repo's Settings:

1. Secrets and variables, Actions, Secrets: add `ANTHROPIC_API_KEY`.
2. Same page, Variables: add `NWS_CONTACT` (an email address or URL; it goes in the User-Agent the NWS asks for).
3. Nothing else is needed to publish: posts are committed straight to `main` and deployed with no review step. To review first, add the variable `BW_MODE` set to `draft`; each day's post is then pushed to a `draft/DATE` branch to merge.

Try it from the Actions tab with "Run workflow" before waiting for the schedule. Tests: `python -m unittest discover -s scripts -p 'test_*.py'`.
