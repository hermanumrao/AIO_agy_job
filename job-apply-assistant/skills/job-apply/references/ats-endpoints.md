# Public Unauthenticated ATS Endpoints & Zero-Key Feeds

Reference guide for `skills/job-apply/scripts/ats_boards.py` and `inspect_posting.py`. All endpoints below are public, unauthenticated, and queried strictly via stdlib HTTP without Chrome or stealth flags.

## 13 Supported Public ATS APIs

| ATS | CLI Target Syntax | Public Endpoint | Key Quirks & Handled Guards |
|---|---|---|---|
| **Greenhouse US** | `greenhouse:<slug>` | `GET https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true` | `?questions=true` on single job exposes full form schema + GDPR/AI notices. |
| **Greenhouse EU** | `greenhouse_eu:<slug>` | `GET https://boards-api.eu.greenhouse.io/v1/boards/{slug}/jobs?content=true` | Same schema; EU region host. |
| **Ashby** | `ashby:<slug>` | `GET https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true` | **Filter out `isListed: false`** (internal/unlisted reqs). Flatten `secondaryLocations`. Single-job form schema comes from non-auth GraphQL `ApiJobPosting` + `window.__appData`. |
| **Lever US / EU** | `lever:<slug>` / `lever_eu:<slug>` | `GET https://api.lever.co/v0/postings/{slug}?mode=json` (EU auto-fallback `api.eu.lever.co`) | `createdAt` is **epoch milliseconds**; `text` holds the job title; `salaryRange` optional. |
| **SmartRecruiters** | `smartrecruiters:<slug>` | `GET https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset=N` | Unknown slugs return `200 OK` with `totalFound: 0` (`content: []`); auto-resolver checks `totalFound > 0`. |
| **Recruitee** | `recruitee:<slug>` | `GET https://{slug}.recruitee.com/api/offers/` | Returns `offers[]` with remote/hybrid/onsite flags and salary bounds when present. |
| **Workday CXS** | `workday:<tenant>:<wdN>:<site>` | `POST https://{tenant}.{wdN}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs` | Cap `limit=20`; `total` is only present on page 1. Always routes to `manual_regular_browser` for submission (account wall). |
| **Personio** | `personio:<slug>` | `GET https://{slug}.jobs.personio.de/xml` (fallback `.com/xml`) | XML `<position>` feed; common across DACH/EU startups. |
| **Teamtailor** | `teamtailor:<slug>` | `GET https://{slug}.teamtailor.com/jobs.rss` | RSS `<item>` feed; common across Nordic/EU teams. |
| **BambooHR** | `bamboohr:<slug>` | `GET https://{slug}.bamboohr.com/careers/list` (detail: `/careers/{id}/detail`) | List endpoint omits `datePosted`; `inspect_posting.py` reads detail endpoint for date + description. |
| **BreezyHR** | `breezy:<slug>` | `GET https://{slug}.breezy.hr/json` | JSON array of open postings with location & `published_date`. |
| **Pinpoint** | `pinpoint:<slug>` | `GET https://{slug}.pinpointhq.com/postings.json` | `data[]` array with workplace type and optional compensation fields. |
| **Rippling** | `rippling:<slug>` | `GET https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs` | JSON list/items with `workLocation` and `department`. |
| **Workable** | `workable:<slug>` | `GET https://apply.workable.com/api/v1/widget/accounts/{slug}` | **Rate-limit sensitive** (polite >=1.1s pacing; stops cleanly on HTTP 429). **Discovery-only**: always `manual_regular_browser` for applications. |

## 5 Zero-Key Public Feeds (`--feeds`)

- `hn` — Latest Hacker News `"Ask HN: Who is hiring?"` thread via Algolia HN API (`hn.algolia.com/api/v1/`).
- `remoteok` — `https://remoteok.com/api` (skips element 0 legal metadata).
- `remotive` — `https://remotive.com/api/remote-jobs`.
- `arbeitnow` — `https://www.arbeitnow.com/api/job-board-api` (strong EU/Germany + remote coverage).
- `himalayas` — `https://himalayas.app/jobs/api?limit=100`.

## Auto-Resolving Unknown Company Boards

When you only have a company name or careers URL, probe cleanly with:

```bash
python3 ~/.gemini/config/plugins/job-apply-assistant/skills/job-apply/scripts/ats_boards.py \
  --resolve "https://company.com/careers" stripe linear figma
```

## Regional Search Tips (via `search_web`, One Domain per Call)

- **India:** `jobs.ashbyhq.com`, `job-boards.greenhouse.io`, `jobs.lever.co`, `keka.com`, `freshteam.com`, `darwinbox.in`, direct company career boards (Bengaluru / Bangalore, Hyderabad, Pune, Gurugram, Mumbai, Chennai).
- **US / Canada:** `jobs.ashbyhq.com`, `job-boards.greenhouse.io`, `jobs.lever.co`, `jobs.smartrecruiters.com`.
- **Europe / UK:** `jobs.personio.de`, `teamtailor.com`, `recruitee.com`, `boards.eu.greenhouse.io`, `jobs.eu.lever.co`, `arbeitnow` feed.
