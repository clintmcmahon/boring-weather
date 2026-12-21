# Boring Weather

Minnesota forecast. Just the forecast. Live at https://boringweather.com.

Every morning an Action fetches the NWS Twin Cities forecast discussion, has Claude summarize it in plain language (technical words explained), and publishes it as a plain page. The site address comes from `SITE_URL` in `.github/workflows/pages.yml`. The custom domain is set in the repo's Settings, Pages, Custom domain (no `CNAME` file is needed because the site is deployed by an Action), with `A` records for the bare domain pointing at GitHub (185.199.108.153, 185.199.109.153, 185.199.110.153, 185.199.111.153) and a `www` `CNAME` pointing at `clintmcmahon.github.io`.

## How it works

- `scripts/daily.py` fetches https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD&format=CI&version=1&glossary=0 and falls back to api.weather.gov if the page fails. It stops if the discussion is more than 12 hours old.
- Claude writes the summary following `AUTHORING.md`. Before saving, the script checks that every number in the post appears in the discussion, that the title is 8 words or fewer, that there are section headings, that the short version includes the totals the discussion gives (when it gives any), the post is under 600 words, and that `build.py` accepts the file. If a check fails twice, nothing is published.
- `.github/workflows/daily.yml` pushes the post to a `post/DATE` branch, opens a pull request, merges it, and deploys. Nothing is committed straight to `main`. Set the variable `BW_MODE` to `review` to leave the pull request open for you to merge.
- `build.py` turns `posts/YYYY-MM-DD.md` into the site (Python standard library only). The styling is `CSS` at the top of that file.

## One-time setup

1. Settings, Pages: set the source to GitHub Actions.
2. Settings, Secrets and variables, Actions, Secrets: add `ANTHROPIC_API_KEY`.
3. Settings, Actions, General, Workflow permissions: tick "Allow GitHub Actions to create and approve pull requests".
4. Settings, Branches: protect `main` with a required pull request, 0 approvals, administrators included, and no force pushes or deletions. Don't require status checks: pull requests opened with the workflow token don't trigger other workflows, so a required check would never report.

First run: Actions, "Daily forecast", Run workflow with `fetch_only` ticked. It prints the discussion it fetched. Run it again unticked to write a post.

The NWS reissues the discussion several times a day. The workflow checks every three hours and rewrites today's post only when the NWS has issued a newer discussion than the one the post was built from (each post records this as `issued_at`). A check with nothing new stops before the AI step and costs nothing. To rewrite today's post anyway, run the workflow with `force` ticked (locally: `python scripts/daily.py --force`). The old post is kept if a new draft fails the checks.

## Local

```
python build.py                                   # builds _site/
python -m unittest discover -s scripts -v         # tests
```

## Post format

```
title: Winter storm Tuesday night through Wednesday
issued: 5:23 AM CST
source: https://forecast.weather.gov/product.php?site=MPX&issuedby=MPX&product=AFD
---
## Heading
Paragraph.

- List item with **bold**
```
