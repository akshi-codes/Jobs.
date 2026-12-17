# Jobs.

A personal job search bot. Every morning at 10:00 IST a GitHub Actions workflow asks
[Hirebase](https://hirebase.org) (through [Firecrawl Alexandria](https://alexandria.firecrawl.dev/providers/hirebase))
for jobs posted in the last 7 days that fit a ~2-year Java full stack / backend / Python / GenAI profile in India or
remote. It drops roles that need 3+ years, scores the rest for fit with written reasons, and adds them to a Google Sheet.

It only finds and ranks jobs. It does not apply anywhere.

## What you get in the Google Sheet

| Tab | What it holds |
| --- | --- |
| **Jobs** | Every matching job ever found, one row each, newest at the bottom. Sort and filter it however you like. The **Notes** column is yours: the bot never writes to it. |
| **Latest digest** | Rewritten every run: that morning's new matches, best fit first, with a one-line run summary on top. |
| `_state` (hidden) | Bookkeeping so the same job isn't fetched or added twice. Don't edit it. |

Jobs columns: Key, First seen, Fit score (0-100), Verdict (Strong / Good / Weak), Experience (Match / Stretch / Unknown
and what the posting asks), Title, Company, Location, Work mode, Salary (only when the listing states one; never used
for ranking), Posted, Reasons, Skills matched, Gaps, Apply (link), Query, Last seen, Notes.

## One-time setup

You need: a Firecrawl account whose team has Alexandria turned on, a Google account, and admin access to this GitHub
repository. Nothing here costs money on the free tiers.

### Step 1: Get your Firecrawl API key

1. Sign in at [firecrawl.dev/app](https://www.firecrawl.dev/app).
2. Open **API Keys** and copy your key (it starts with `fc-`).
3. Open [Settings, Data sources](https://www.firecrawl.dev/app/settings?tab=data-sources). If Hirebase shows terms to
   accept, accept them (an org admin has to). Without this, runs fail with `THIRD_PARTY_DATA_TERMS_REQUIRED`.

### Step 2: Create a Google service account (the bot's Google identity)

1. Go to [console.cloud.google.com](https://console.cloud.google.com/) and sign in.
2. Top bar, project picker, **New project**. Name it e.g. `job-bot`, click **Create**, then select it.
3. Open [Google Sheets API](https://console.cloud.google.com/apis/library/sheets.googleapis.com) and click **Enable**.
4. Open **IAM & Admin, Service Accounts**
   ([direct link](https://console.cloud.google.com/iam-admin/serviceaccounts)), click **Create service account**.
   Name it `job-bot`, click **Create and continue**, skip the optional role and user steps, click **Done**.
5. Click the new service account, open the **Keys** tab, **Add key, Create new key, JSON, Create**. A `.json` file
   downloads. Keep it private: anyone with this file can edit sheets shared with the bot.
6. Open the file in a text editor and copy the `client_email` value
   (looks like `job-bot@job-bot-123456.iam.gserviceaccount.com`). You need it in the next step.

### Step 3: Create the Google Sheet and share it with the bot

1. Create a blank sheet at [sheets.new](https://sheets.new) and name it e.g. `Job search`.
2. Click **Share**, paste the `client_email` from step 2.6, set the role to **Editor**, untick **Notify people**, and
   click **Share**.
3. Copy the sheet ID from the address bar. In
   `https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit#gid=0`
   the ID is `1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789`.

The bot creates its tabs on the first run; you don't need to add headers.

### Step 4: Add the GitHub secrets

In this repository on GitHub: **Settings, Secrets and variables, Actions, New repository secret**. Add three secrets:

| Name | Value |
| --- | --- |
| `FIRECRAWL_API_KEY` | The `fc-...` key from step 1 |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | The **entire contents** of the JSON file from step 2.5 (open it, select all, copy, paste) |
| `GOOGLE_SHEET_ID` | The ID from step 3.3 |

Secrets are encrypted and never shown in logs. Never commit the JSON file or keys to the repository
(`.gitignore` already blocks `.env` and `service-account*.json`).

### Step 5: Do a first run

1. Open the **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
2. Choose **Daily job search**, click **Run workflow**. For a cheap first try set **max_jobs** to `3`; leave
   **dry_run** unticked so the sheet gets written.
3. When it finishes (about a minute), open the run to see a summary table, then check your sheet.

After that it runs by itself every day at 10:00 IST. GitHub's scheduler can start a run up to an hour late when it is
busy.

## Budget

Each job Hirebase returns through Alexandria costs **2 Firecrawl credits**. The free Firecrawl plan gives 1,000
credits a month, so the bot asks for at most **15 jobs per run**: 15 x 2 x 31 days = 930 credits. Manual runs use the
same budget, so use a small **max_jobs** for extra runs. Finding a job you have already seen still costs credits,
so after the first run (which looks back 7 days) the bot asks only for jobs posted since the day of the previous run.
Jobs posted earlier on that same day can come back once more; those are recognised and not added twice.

The cap is `max_jobs_per_run` in `config.yaml`, split across the queries by their `limit` values (they must add up
to the cap or less, or the run refuses to start).

## How jobs are filtered and scored

Hirebase is asked for full-time roles posted in the last 7 days with these title and keyword sets (see `config.yaml`):

- **india-java-fullstack** (7 jobs): Java / full stack / backend / software engineer titles, Java and Spring keywords, India.
- **india-python-genai** (4 jobs): Python / backend / AI and GenAI engineer titles, Python, FastAPI, RAG, LLM, India.
- **remote** (4 jobs): the main titles, remote anywhere.

Senior, lead, staff, principal, manager, architect, director and intern titles are excluded in the search itself.

Then each job is checked locally:

- **Experience**: the minimum years asked for decides it. 2 or less is a **Match**, under 3 is a **Stretch**,
  3 or more is dropped. When the listing has no years, the bot reads them from the description ("2-4 years of
  experience"), then falls back to Hirebase's level (Entry / Junior = Match, Mid = Stretch). If nothing is stated the
  job is kept as **Unknown**.
- **Location**: kept if any location is in India, or if it is remote. Remote jobs that say "US only", "must be
  authorized to work in the US", "EST hours" and similar are dropped. Remote jobs listed for another country without
  such wording are kept and marked "check eligibility".
- Recruiting agencies and non-full-time roles are dropped.

**Fit score** (0-100, no AI involved):

| Part | Points | How |
| --- | --- | --- |
| Skills | 50 | Resume skills found in the job (Spring Boot 10, Java 8, React 7, FastAPI 6, ...). 30 weight points or more = full marks. |
| Title | 20 | Java / full stack / backend / SDE / Python / AI engineer in the title = 20, generic engineer = 14 |
| Experience | 15 | Match 15, Unknown 10, Stretch 6 |
| Location | 10 | Bengaluru / Pune / Hyderabad 10, remote listing India 9, elsewhere in India 8, remote worldwide 8, remote unclear 4 |
| Freshness | 5 | Today or yesterday 5, within 3 days 3, older 1 |

Strong is 70+, Good is 50-69, Weak is below 50. Salary is shown when listed but never affects the score or the order.
The Reasons column spells out the matched skills, the experience asked, the location, the title fit, how fresh the
posting is, and skills the job wants that the resume lacks.

To tune it, edit `config.yaml` (queries, excluded words, skill weights, preferred cities) and push. The next run picks
it up.

## Running it on your computer (optional)

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # fill in the values; .env is git-ignored
python -m jobbot check-sheet                  # opens the sheet, creates the tabs; spends no credits
python -m jobbot inspect                      # shows Alexandria's live hirebase/jobs/search inputs; free
python -m jobbot run --dry-run --max-jobs 3   # fetches 3 jobs (6 credits) and prints them; writes nothing
python -m jobbot run                          # the real thing
pytest                                        # tests use recorded responses; no keys or credits needed
```

Locally you can point `GOOGLE_SERVICE_ACCOUNT_FILE` at the downloaded JSON file instead of pasting it into `.env`.

## Using Hirebase directly instead of Firecrawl

Hirebase also sells the same search directly ($5 per 1,000 jobs after 1,000 free). To switch, create a key at
[hirebase.org](https://hirebase.org) (Profile, API Key), add it as the `HIREBASE_API_KEY` secret, and set
`source: hirebase` in `config.yaml`. Nothing else changes.

## Troubleshooting

| Message in the run log | Fix |
| --- | --- |
| `FIRECRAWL_API_KEY is not set` / `GOOGLE_SHEET_ID is not set` | Add the missing secret (step 4). Names must match exactly. |
| `cannot open sheet ... Share the sheet (Editor) with ...` | Share the sheet with the email shown (step 3.2), and check the Sheets API is enabled (step 2.3). |
| `THIRD_PARTY_DATA_TERMS_REQUIRED` | Accept Hirebase's terms in Firecrawl (step 1.3). |
| `paid_plan_required` or a 402 / insufficient credits error | The Firecrawl credits for the month are used up. Wait for the monthly reset or lower `max_jobs_per_run`. |
| `invalid_option: jobs/search does not take X` | Alexandria accepts fewer search options than Hirebase's own API (the accepted list is in `config.yaml`). The bot drops the refused option, retries, and logs the warning below. |
| Warning `provider does not accept X; dropped it and retried` | Remove `X` from `config.yaml` so runs don't make the extra call. |
| `some queries failed; the next run will retry` | A temporary upstream error. The next run covers the same time window. |

If the repository has no commits for 60 days, GitHub pauses scheduled workflows and emails you. Re-enable it from
the Actions tab (**Daily job search, Enable workflow**).

## Known limits

- With 15 jobs a day, the bot sees the 15 most relevant new postings per day, not all of them. Postings that miss a
  day's cut are not picked up later.
- "New since the last run" uses the date the job board reports. A job Hirebase finds a few days after it was posted
  can be missed, and a board that resets the date on a repost can bring an old job back (it won't be added twice).
- The search asks for 0-3 years of experience, so listings with no stated years may not be returned at all
  (Alexandria has no option to include them).
- "Remote" eligibility is read from the posting text, so some country-restricted remote jobs will slip through
  (marked "check eligibility").
- Years of experience are often missing from listings; those jobs are kept as Unknown rather than dropped.
- Hirebase reads company career pages (plus LinkedIn for companies it can't read). Jobs posted only on Naukri,
  Instahyre or similar boards may be missing.

## Project layout

```
config.yaml               queries, filters, budget, skill weights
src/jobbot/
  cli.py                  python -m jobbot run | inspect | check-sheet
  pipeline.py             fetch, dedupe, filter, score, write, save state
  sources.py              Firecrawl Alexandria (default) and direct Hirebase clients
  normalize.py            Hirebase job JSON to a Job
  filters.py              experience and location rules
  scoring.py              fit score and reasons
  sheets.py               Google Sheet tabs and hidden state
tests/                    pytest suite with recorded API responses (no live calls)
.github/workflows/        daily.yml (10:00 IST schedule) and ci.yml (lint + tests)
```
