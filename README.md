# Boring Weather

Minnesota forecast. Just the forecast. Live at https://clintmcmahon.github.io/boring-weather/.

The site address comes from `SITE_URL` in `.github/workflows/pages.yml`. To move to a custom domain, set `SITE_URL` to it, add the domain as `static/CNAME`, and configure it in the repo's Pages settings.

A static site built from `posts/YYYY-MM-DD.json` by `build.py` (Python standard library only). Pushing to `main` builds and deploys to GitHub Pages through `.github/workflows/pages.yml`.

## What a post is

One page, in this order: active alerts, the storm (or a one-line "no storm"), right now, then the days ahead in two tables. See `examples/2026-12-21.json` for a full post and `AUTHORING.md` for the fields and writing rules. The program fills in every temperature, every "vs normal" chip and the current conditions. The model writes the sentences.

## Local build

```
python build.py
```

Output goes to `_site/`. `python build.py --posts examples` builds the example post.

## One-time setup

In the repo settings under Pages, set the source to GitHub Actions. The custom domain comes from `static/CNAME`.

## Daily automation

`.github/workflows/daily.yml` runs every morning. `scripts/daily.py` pulls five things: the latest NWS Twin Cities forecast discussion, the active alerts for Minneapolis, the point forecast and the current airport observation from api.weather.gov, and NOAA's 1991-2020 daily climate normals for the airport. The program computes the numbers (current temperature and feels-like, normals, differences from normal, changes between highs, the snow total from the NWS ranges) and asks Claude to write only the sentences, following `AUTHORING.md`. A feels-like number is shown only when the NWS publishes one.

Before anything is saved the program checks that every number in the prose appears in the fetched data, that every active alert is on the page and a storm section exists when a storm alert is active, that every table row says what falls and when (when the NWS gives a time), that Right now compares with normal, that no agency shorthand is left in, and that `build.py` accepts the file. If a check fails twice, or the discussion is older than 12 hours, or the normals can't be fetched, nothing is published and the run fails so GitHub emails you.

One-time setup, in the repo's Settings:

1. Secrets and variables, Actions, Secrets: add `ANTHROPIC_API_KEY`.
2. Same page, Variables: add `NWS_CONTACT` (an email address or URL; it goes in the User-Agent the NWS asks for).
3. Settings, Actions, General, Workflow permissions: tick "Allow GitHub Actions to create and approve pull requests".
4. Settings, Branches: protect `main` (see below).

Each day the Action pushes the post to a `post/DATE` branch, opens a pull request, merges it, and deploys, so nothing is committed straight to `main` and nobody has to click. To review first, add the variable `BW_MODE` set to `review`; the pull request is then left open for you to merge.

### Branch protection for `main`

Require a pull request before merging with 0 required approvals, include administrators, and block force pushes and deletions. Do not require status checks: pull requests opened with the workflow token do not trigger other workflows, so a required check would never report and the daily merge would stall. The daily workflow runs the tests and the post checks itself before it opens the pull request; `ci.yml` runs the tests on pull requests you open by hand.

Before waiting for the schedule, run "Daily forecast" from the Actions tab with "check_sources" ticked. It fetches every source, prints what came back, and calls no AI. Then run it again unticked to write a post. Tests: `python -m unittest discover -s scripts -p 'test_*.py'`.
