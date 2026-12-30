# Application Lifecycle State Machine & Source Attribution

## Valid States (`tracker_cli.py`)

| State | Meaning | Terminal? |
|---|---|---|
| `saved` | Discovered and passed initial screening; not drafted yet. | No |
| `drafted` | Tailored resume/answers prepared; awaiting pre-fill or missing user fact. | No |
| `pending_verification` | Blocked on CAPTCHA, 8-char email code, login wall, or manual-browser ATS (Workable/Workday). | No |
| `applied` | Confirmed submission observed (confirmation page + final screenshot saved). | No |
| `screen` | Recruiter screen, phone screen, or OA/take-home received. | No |
| `interview` | Technical, system design, behavioral, or hiring-manager rounds active. | No |
| `offer` | Verbal or written offer received. | No |
| `accepted` | Offer signed. | Yes |
| `rejected` | Explicit rejection received at any stage. | Yes |
| `withdrawn` | Candidate withdrew from process. | Yes |
| `skipped` | Intentionally skipped (hard knockout, closed role, boilerplate city mismatch). | Yes |
| `ghosted` | No reply after extended follow-up window (typically >= 21–30 days). | Yes |

## Append-Only `stage_events` Invariants

- Every `add` and `move` appends an immutable row to `stage_events(application_id, from_status, to_status, event_date, note)`.
- Dates must be valid `YYYY-MM-DD` and chronologically non-decreasing unless `--force` is passed.
- Terminal states cannot be mutated accidentally without `--force`.

## Source Attribution Tags (`--source`)

Record how each application entered the funnel so `tracker_cli.py stats` reveals which channel converts best:
- `referral` — employee referral link or warm intro
- `ats_direct` — public ATS board API (`ats_boards.py`) or direct company careers page
- `cold_outreach` — hiring manager / recruiter direct email or message
- `aggregator` — HN Who is hiring, RemoteOK, Remotive, Arbeitnow, Himalayas
- `linkedin` / `job_board` — external job board search
