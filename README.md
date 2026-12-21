# Jobs.

A small job search bot that runs on GitHub Actions for free. Once a day it searches live job postings from company
career sites ([Hirebase](https://hirebase.org), through
[Firecrawl Alexandria](https://alexandria.firecrawl.dev/providers/hirebase)), keeps the ones that fit your experience
level and location, scores each one against your skills with written reasons, and adds them to a Google Sheet.

It only finds and ranks jobs. It never applies anywhere.

This copy is set up for a developer with about 2 years of experience (Java / Spring Boot / React / Python) looking in
India or remote. To use it for your own search, follow **Setup**, then
**[Use it for your own job search](#use-it-for-your-own-job-search)**.

## What you get

A Google Sheet with:

| Tab | What it holds |
| --- | --- |
| **Jobs** | Every matching job found so far, one row each, newest at the bottom. Sort and filter freely. The **Notes** column is yours; the bot never writes to it. |
| **Latest digest** | Rewritten every run: that day's new matches, best fit first, with a one-line run summary on top. |
| `_state` (hidden) | Bookkeeping so the same job isn't fetched or added twice. Don't edit it. |

Columns: Key, First seen, Fit score (0-100), Verdict (Strong / Good / Weak), Experience (Match / Stretch / Unknown
and what the posting asks), Title, Company, Location, Work mode, Salary (only if the listing states one; never used
for ranking), Posted, Reasons, Skills matched, Gaps, Apply (link), Query, Last seen, Notes.

## Setup

You need a [Firecrawl](https://www.firecrawl.dev) account, a Google account and a GitHub repository (this one or your
fork). Everything below works on free tiers.

### 1. Create a Firecrawl API key

Firecrawl only shows a key once, when you create it, so make a new one for the bot:

1. Sign in and open [API keys](https://www.firecrawl.dev/app/api-keys).
2. Click **Create**, name the key (for example `jobs-bot`), choose **Full access**, and create it.
3. **Copy the key right away** (it starts with `fc-`). You can't view it again later; if you lose it, delete it and
   create another. You'll paste it into GitHub in step 4.
4. If you don't use the **Default** key anywhere, delete it.

The bot calls Hirebase through Firecrawl Alexandria, so your Firecrawl team needs **Alexandria enabled**. If Hirebase
shows terms to accept under [Settings, Data sources](https://www.firecrawl.dev/app/settings?tab=data-sources), an org
admin has to accept them; otherwise runs fail with `THIRD_PARTY_DATA_TERMS_REQUIRED`.

### 2. Create a Google service account (the bot's Google identity)

1. In [Google Cloud console](https://console.cloud.google.com/), create a project (project picker, **New project**,
   e.g. `job-bot`) and select it.
2. Enable the [Google Sheets API](https://console.cloud.google.com/apis/library/sheets.googleapis.com).
3. Open [Service Accounts](https://console.cloud.google.com/iam-admin/serviceaccounts), click
   **Create service account**, name it `job-bot`, skip the optional steps, click **Done**.
4. Open it, go to **Keys, Add key, Create new key, JSON**. A `.json` file downloads. Keep it private.
5. Copy the `client_email` value from that file (like `job-bot@job-bot-123456.iam.gserviceaccount.com`).

### 3. Create the sheet and share it with the bot

1. Create a blank sheet at [sheets.new](https://sheets.new).
2. **Share** it with the `client_email` from step 2.5 as **Editor** (untick **Notify people**).
3. Copy the sheet ID from the URL: in `https://docs.google.com/spreadsheets/d/1AbC...xyz/edit#gid=0` it is
   `1AbC...xyz`.

The bot creates its tabs on the first run.

### 4. Add the GitHub secrets

In the repository: **Settings, Secrets and variables, Actions, New repository secret**.

| Name | Value |
| --- | --- |
| `FIRECRAWL_API_KEY` | The key from step 1 |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | The **entire contents** of the JSON file from step 2.4 |
| `GOOGLE_SHEET_ID` | The ID from step 3.3 |

Never commit keys or the JSON file (`.gitignore` already blocks `.env` and `service-account*.json`).

### 5. First run

1. Open the **Actions** tab and enable workflows if GitHub asks.
2. Choose **Daily job search**, **Run workflow**, set **max_jobs** to `3` for a cheap test, and run it.
3. Open the finished run for a summary table, then check your sheet.

After that it runs on its own every day.

## Use it for your own job search

### Fork it

Click **Fork** on GitHub, then do the Setup steps in your fork (secrets aren't copied to forks). GitHub turns off
scheduled workflows in new forks: open your fork's **Actions** tab and enable them.

### Edit `config.yaml`

Everything about *what* to search for lives in [`config.yaml`](config.yaml). Push a change and the next run uses it.

| What | Where in `config.yaml` |
| --- | --- |
| Job titles and keywords | `queries:` each query is one search with its own `job_titles`, `keywords` and `limit` (jobs per run). Titles are OR'd and every word must appear in the job title; keep them to the role itself (`frontend developer`), and put tools and skills in `keywords`. |
| Words that rule out a title | `exclude_title_terms` (e.g. `senior`, `lead`, `manager`) |
| Country and cities | `locations.country` and `locations.preferred_cities` (preferred cities score higher), **and** `geo_locations: [{country: ...}]` in each query, which narrows the search itself. Use the same country in both. |
| Remote | A query with `location_types: ["Remote"]` and no `geo_locations` searches remote jobs anywhere. `locations.allow_remote_worldwide: false` keeps only remote jobs listed for your country. |
| Experience | `experience.max_years` (at or below = Match), `experience.stretch_below_years` (below = Stretch, otherwise dropped), and `shared_filters.yoe.max`, which should be at least the stretch limit. |
| Your skills | `scoring.skills`: each skill you have, with a weight (higher = matters more). `scoring.skill_points_for_full_marks` is the weight total that earns full skill points. `scoring.strong_title_terms` are title words that fit you best. |
| Timezone | `timezone` (IANA name such as `Europe/Berlin`), used for dates in the sheet. |

Only these search fields work through Alexandria (others are rejected; the bot drops them and logs a warning):
`job_titles, keywords, company_keywords, company_name, company_domain, company_slug, location_types, geo_locations,
geofilter_params, experience, experience_levels, yoe, job_types, job_category, company_sizes, funding_types, industry,
sub_industry, salary, currency, days_ago, date_posted_from, date_posted_to, technology_slugs, visa,
hide_recruiting_agencies, sort_by, page, limit`.

**Example: a junior React developer in Germany, Berlin preferred, open to remote.**

```yaml
timezone: Europe/Berlin

experience:
  max_years: 1
  stretch_below_years: 2

locations:
  country: Germany
  preferred_cities: ["Berlin"]
  allow_remote_worldwide: true

shared_filters:
  experience: ["Entry", "Junior"]
  yoe: {min: 0, max: 2}
  job_types: ["Full Time"]
  hide_recruiting_agencies: "true"
  sort_by: relevance

queries:
  - name: germany-frontend
    limit: 10
    job_titles: ["frontend developer", "frontend engineer", "react developer", "web developer"]
    keywords: ["react", "typescript"]
    geo_locations: [{country: Germany}]
  - name: remote-frontend
    limit: 5
    job_titles: ["frontend developer", "react developer"]
    keywords: ["react", "typescript"]
    location_types: ["Remote"]

scoring:
  skills: {react: 10, typescript: 8, javascript: 6, next.js: 5, css: 3, html: 2, jest: 3, git: 1}
  skill_points_for_full_marks: 25
  strong_title_terms: ["frontend", "front end", "react", "web"]
```

Keep the other settings as they are. The two `limit` values add up to 15, which fits the free budget below.

### Set the schedule

The time is set in [`.github/workflows/daily.yml`](.github/workflows/daily.yml), **in UTC**:

```yaml
on:
  schedule:
    - cron: "37 4 * * *"  # minute hour day month weekday, UTC: 04:37 UTC = 10:07 IST every day
```

To pick your time, subtract your UTC offset from your local time. India is UTC+5:30, so 10:07 IST is 04:37 UTC.
Berlin in winter (UTC+1) at 09:00 is `"0 8 * * *"`, and New York in winter (UTC-5) at 08:00 is `"0 13 * * *"` (subtracting a
negative offset adds hours). If the result crosses midnight, the UTC day changes too, which matters for weekday-only
schedules. Places with daylight saving time shift by an hour for part of the year, because the cron stays
in UTC. GitHub documents an optional `timezone:` key for schedules, but it was ignored in this repository's runs, so
stick to UTC. The `timezone` in `config.yaml` is separate: it only sets the dates written to the sheet.

`"37 2 * * 1-5"` would be 08:07 IST on weekdays. Avoid minute `0`: GitHub is busiest at the start of every hour and can
delay or even drop scheduled runs then, so a few minutes past the hour is more reliable. It also pauses
schedules in repositories with no activity for 60 days (it emails you; re-enable from the Actions tab).

### Stay inside the free credit budget

Each job the search returns costs **2 Firecrawl credits**, whether or not it ends up in your sheet. The free plan has
**1,000 credits a month**.

- The rule: `max_jobs_per_run x 2 x runs per month` must stay under 1,000. Daily runs allow **15** jobs a run
  (930 credits a month). Weekday-only runs (about 22 a month) allow 20.
- The `limit` values of your queries must add up to `max_jobs_per_run` or less; the bot refuses to start otherwise.
- Manual runs use the same credits, so give extra runs a small **max_jobs**.
- After the first run (which looks back `days_ago` = 7 days), each run asks only for jobs posted since the day of the
  previous run, so you mostly pay for new postings.

## How jobs are filtered and scored

Each job the search returns is checked locally:

- **Experience**: the minimum years asked decides it (Match / Stretch / dropped, per `config.yaml`). If the listing
  doesn't give years, the bot reads them from the description ("2-4 years of experience"), then falls back to
  Hirebase's level (Entry or Junior = Match, Mid = Stretch). If nothing is stated, the job is kept as **Unknown**.
- **Location**: kept if any location is in your country, or if it is remote. Remote jobs limited to somewhere else
  ("US only", "must reside in Canada", "EST hours") are dropped. Remote jobs listed for another country without such
  wording are kept and marked "check eligibility".
- Recruiting agencies, non-full-time roles, excluded title words and `exclude_companies` are dropped.

**Fit score** (0-100, rule-based, no AI):

| Part | Points | How |
| --- | --- | --- |
| Skills | 50 | Sum of your skill weights found in the job, full marks at `skill_points_for_full_marks` |
| Title | 20 | A `strong_title_terms` word = 20, generic engineer/developer = 14, other = 8 |
| Experience | 15 | Match 15, Unknown 10, Stretch 6 |
| Location | 10 | Preferred city 10, remote listed for your country 9, elsewhere in your country 8, remote anywhere 8, remote unclear 4 |
| Freshness | 5 | Today or yesterday 5, within 3 days 3, older 1 |

Strong is 70+, Good is 50-69, Weak is below 50. Salary is never part of the score or the order.

## Running it on your computer (optional)

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # fill in the values; .env is git-ignored
python -m jobbot check-sheet                  # opens the sheet, creates the tabs; spends no credits
python -m jobbot inspect                      # shows Alexandria's live search options; free
python -m jobbot run --dry-run --max-jobs 3   # fetches 3 jobs (6 credits) and prints them; writes nothing
pytest                                        # recorded responses only; no keys or credits needed
```

Locally you can set `GOOGLE_SERVICE_ACCOUNT_FILE` to the JSON file's path instead of pasting its contents.

## Using Hirebase directly instead of Firecrawl

Hirebase sells the same search directly ($5 per 1,000 jobs after 1,000 free). Create a key at
[hirebase.org](https://hirebase.org) (Profile, API Key), add it as the `HIREBASE_API_KEY` secret, and set
`source: hirebase` in `config.yaml`. This source also uses Hirebase's exact "first indexed since the last run" filter.

## Troubleshooting

| In the run log | Fix |
| --- | --- |
| `FIRECRAWL_API_KEY is not set` / `GOOGLE_SHEET_ID is not set` | Add the missing secret (step 4); names must match exactly. In a fork, add them in the fork. |
| `cannot open sheet ... Share the sheet (Editor) with ...` | Share the sheet with the email shown (step 3.2) and check the Sheets API is enabled (step 2.2). |
| `THIRD_PARTY_DATA_TERMS_REQUIRED` | Accept Hirebase's terms in Firecrawl (step 1). |
| 401 / unauthorized from Firecrawl | The key is wrong or deleted. Create a new one (step 1) and update the secret. |
| `paid_plan_required`, 402 or insufficient credits | The month's credits are used up. Wait for the reset or lower `max_jobs_per_run`. |
| `query limits add up to N, more than max_jobs_per_run` | Lower the `limit` values in `queries`. |
| Warning `provider does not accept X; dropped it and retried` | Remove `X` from `config.yaml` (see the list of accepted fields above). |
| `some queries failed; the next run will retry` | A temporary upstream error; the next run covers the same period. |

## Known limits

- At 15 jobs a run you see the 15 most relevant new postings each day, not all of them.
- "New since the last run" uses the posting date the job board reports. A job Hirebase finds days after it was
  posted can be missed, and a board that resets the date on a repost can bring an old job back (it won't be added
  twice).
- The search asks for a years-of-experience range, so listings that don't state years may not be returned.
- Remote eligibility is read from the posting text, so some restricted remote jobs slip through
  (marked "check eligibility").
- Hirebase reads company career pages (plus LinkedIn for companies it can't read); jobs posted only on other boards
  may be missing.

## Project layout

```
config.yaml               what to search for, filters, budget, skill weights, timezone
src/jobbot/
  cli.py                  python -m jobbot run | inspect | check-sheet
  pipeline.py             fetch, dedupe, filter, score, write, save state
  sources.py              Firecrawl Alexandria (default) and direct Hirebase clients
  normalize.py            Hirebase job JSON to a Job
  filters.py              experience and location rules
  scoring.py              fit score and reasons
  sheets.py               Google Sheet tabs and hidden state
tests/                    pytest suite with recorded API responses (no live calls)
.github/workflows/        daily.yml (schedule) and ci.yml (lint + tests)
```
