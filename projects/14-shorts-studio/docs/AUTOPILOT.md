# Autopilot: a recurring content pipeline

```text
 trends.py ──► ideas.py ──► pipeline.plan ──► render ──► captions ──► REVIEW ──► publish
 Google Trends  episode      Veo prompt +     Veo API    speech-timed   YOU      private +
 YouTube popular records     copy + lint      or Flow    ffmpeg burn    approve  scheduled
 topics.txt                                   by hand
        every step records status in out/state.json
```

## What is and is not automatable

| Step | Automated? | Notes |
|---|---|---|
| Trend discovery | Yes | Google Trends RSS (no key) and YouTube mostPopular (`YOUTUBE_API_KEY`). Unsafe topics (tragedy, politics, health scares, real people) are filtered. Falls back to `topics.txt`. **Live fetchers are unverified**; the build sandbox blocks both hosts. |
| Episode ideas | Yes | `--ideas mock` is templated; `--ideas anthropic` writes fresh gags and varies the joke shape. |
| Video render | **Gemini API, not Flow** | Flow has no public API. Automation uses Veo through the Gemini API (`GEMINI_API_KEY`), which is billed per second of video, separately from any Flow plan. Or render by hand in Flow and save each shot as `raw_N.mp4` (`raw.mp4` for a one-shot episode) in the episode folder. |
| Captions | Yes | Timed from the clip's actual speech (ffmpeg loudness), not guessed. |
| Approval | **Always a person** | Nothing auto-approves. See "Why a review gate". |
| YouTube upload | Yes, with a catch | Uploads as private + `publishAt`. Projects that have not passed YouTube's API compliance audit are locked to private, so the final "make public" click stays manual in Studio until you pass it. Quota is about six uploads per day. |
| TikTok / Instagram | No | Copy from `tiktok.json` / `instagram.json`. |

## One-time setup

1. `GEMINI_API_KEY` from Google AI Studio, with billing on.
2. Set `veo.price_per_second_usd` in `channel.json` from Google's current Veo price page. **Rendering refuses to run while it is blank**, and `veo.max_budget_usd_per_run` stops a cycle at your cap.
3. `pip install "google-genai>=2.0,<3"` (Omni needs >=2.0: the API rejects the legacy 1.x Interactions schema; Veo `generate_videos` still exists in 2.x) and, for uploads, `pip install google-api-python-client google-auth-oauthlib` plus a YouTube OAuth client (`YOUTUBE_CLIENT_SECRETS`).
3a. Model: a `veo.model` containing `omni` (e.g. `gemini-omni-1.2-flash`, the Ishaan default) renders through the Gemini Omni Flash Interactions API at about $0.07/s (720p, 3-15 s, 9:16); any other id uses the Veo `generate_videos` path. Veo 3.1 previews are shut down on the Gemini API. Source: Google's Omni guide (aistudio.google.com/docs/omni). Unverified against a live render.
4. Optional: `ANTHROPIC_API_KEY` for better ideas and titles.

## Weekly loop

```bash
python3 -m app autopilot --count 5 --ideas anthropic --copywriter anthropic --live-trends           # plan only, free-ish
python3 -m app autopilot --count 2 --ideas bank --execute --max-clips 6   # also render (2 three-shot episodes)
python3 -m app review                    # list clips waiting, with paths to watch
python3 -m app approve <id> [<id> ...]   # or: reject <id>
python3 -m app publish-approved          # dry run
python3 -m app publish-approved --execute
```

No Veo key yet? Run `autopilot` (plans only), render each `prompt_N.txt` in Flow, save as `out/<id>/raw_N.mp4`, then `python3 -m app ingest`. To redo trimming/captions on clips you already have: `python3 -m app reprocess --only <id>` (free; the Actions workflow has a `reprocess_id` input).

To make it periodic, schedule the plan/render step (not publish), for example Mondays at 9:

```cron
0 9 * * 1  cd /path/to/applied-ai-lab/projects/14-shorts-studio && python3 -m app autopilot --count 5 --ideas anthropic --live-trends --execute --max-clips 5
```

Then review on your phone or laptop and approve. Publishing stays a deliberate command.

## Why a review gate

Fully unattended, trend-chasing, AI-generated daily uploads are the pattern YouTube's "inauthentic content" policy targets, and an unsupervised model can also pick an off-tone joke on a sensitive trend. The gate costs about a minute per episode and protects the channel's ability to earn. It also catches the weak 8-second clips: lip-sync slips, odd props, still-faced openings.

## Cost controls

- Plan-only is the default; rendering needs `--execute`, a configured price, and stays under `max_budget_usd_per_run`.
- `--max-clips` caps Veo clips (shots) per cycle (default 3, one full episode); an episode that does not fit is not started.
- Costs are saved after every paid clip, and an interrupted episode resumes from its missing shots without re-paying for the ones done.
- Spend is accumulated in `out/state.json` (`spend_usd`). Set a billing alert in Google Cloud too; the ledger is an estimate.

## Is the full automation worth building out? (decision gate)

The API key and unattended rendering only save clicking time: rendering one clip by hand in Flow takes about ten minutes. Automation pays off only if the content itself works. Decide with data, not enthusiasm:

1. Publish 5-10 episodes by hand-rendering (free to the pipeline).
2. After about 7 days, look at each in YouTube Studio: **Viewed vs. swiped away**, average view duration, replays, and subscribers gained.
3. Go for the Gemini API and a weekly cron only if **both** hold: (a) at least one format keeps over ~70% of viewers, and (b) views per episode are flat or rising, not falling. If not, fix the concept first; automation just makes more of what is not working.
4. Then create `GEMINI_API_KEY`, set `veo.price_per_second_usd`, and test one clip with `--execute --max-clips 1`.

## Flow credits vs. the Gemini API (costs)

Prices below come from third-party sources and were not checked against Google's own pages; Flow shows the exact credit cost before you generate, and Google lists API rates on its Gemini API pricing page.

| Route | Cost for one 8s clip | Notes |
|---|---|---|
| Flow, Veo 3.1 Fast | ~20 credits | Daily credits are used first and reset daily; failed generations can still use credits. |
| Flow, Veo 3.1 Quality | ~100 credits | Use sparingly. |
| Gemini API, Fast | ~$0.80-1.20 | Pay per second, billed separately from Flow; no free tier for Veo 3.1. |
| Gemini API, Standard | ~$3.20 | Not worth it for 8s comedy clips. |

Example with 238 Flow credits (38 of them daily): about 11 Fast clips in total, or 2 Quality. A sustainable plan is one Fast clip per day from the daily allowance, with banked credits kept for retries. The API route for the same one-clip-a-day cadence is roughly $25-35 per month, so Flow credits are the cheaper way to render until volume rises.

## Running it in GitHub Actions (no laptop)

Workflow: `.github/workflows/shorts-studio.yml`. **Unverified on GitHub** (it was only simulated locally), so run it manually once before trusting it.

1. Repo secret: **Settings > Secrets and variables > Actions > New repository secret**, name exactly `GEMINI_API_KEY`. Optional: `ANTHROPIC_API_KEY` (better ideas/titles) and `YOUTUBE_API_KEY` (live trends).
2. The workflow file must be on the **default branch** (`main`) for the **Run workflow** button to appear under the Actions tab.
3. Actions > **shorts-studio** > Run workflow. Leave **execute** unticked first: it plans episodes for free. Tick it to render with Veo (about $1.20 per clip at the configured price).
4. Results: the run page shows a table of every episode, and the clips and metadata live on the `studio-data` branch (state persists between runs there). The `episodes` artifact is a zip you can download.
5. Upload approved clips to YouTube by hand for now. API uploads from an unaudited project stay private anyway.
6. When a manual run looks right, uncomment one `cron` line in the workflow (weekly, three times a week, or daily). Scheduled runs only render if you create the repository **variable** `SHORTS_EXECUTE` = `true`; without it they plan only, so you can turn spending on and off without editing code.
7. Cadence is a budget decision. At the configured Fast price each 8s clip is about $1.20, so weekly is about $5/month, three a week about $15, daily about $36. `max_budget_usd_per_month` (default $30) stops renders once the month's estimate is reached, and `max_budget_usd_per_run` caps each cycle. Flow credits are a separate pool and are not used by this route.

## Uploading to YouTube from GitHub Actions

Workflow **shorts-upload**: give it episode ids, it approves them and uploads each as a private, scheduled video
(made-for-kids = No, AI-generated disclosure on, taken from `youtube.json`). Needs three repo secrets:
`YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` (one-time setup: create a Google Cloud OAuth
client, enable YouTube Data API v3, get a refresh token for scope `youtube.upload`). Leave `execute` off for a dry run.
Until the API project passes YouTube's audit, uploads stay private and you press "Public" in Studio.

## Second channel: Ishaan and Dadi (kids' Hindu philosophy for NRI families)

Selected with the `channel` input on the shorts-studio and shorts-upload workflows (or `SHORTS_CHANNEL=ishaan` locally). It has its own `channel_ishaan.json`, its own idea bank `ideas/ideas_bank_ishaan.jsonl` (10 drafts, **not yet reviewed by a person**), and its own state under `channels/ishaan/` on `studio-data`, so spend caps are tracked separately (monthly cap 15, the Bubbles cap 30: keep them summing to your real limit). The channel is declared made-for-kids. Before the first render: review the scripts, create the channel, set its handle in `channel_ishaan.json`, and add Gemini credits.
