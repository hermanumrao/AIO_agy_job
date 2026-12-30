# Per-ATS Form & Combobox Quirks

Load only the section matching the active job's ATS before drafting `batch_plan.json` for `open_prefill.py`.

## Greenhouse (`boards.greenhouse.io`, `job-boards.greenhouse.io`, custom `?gh_jid=`)

- **Resume autofill overwrite:** Uploading a resume can asynchronously overwrite Name, Phone, or LinkedIn fields. `open_prefill.py` waits after upload and runs post-fill DOM read-back (`readback_diffs`)—always inspect `readback_diffs` in `review` mode.
- **Unmarked compliance checkboxes:** Some EU/UK Greenhouse boards include required privacy or `#gdpr_demographic_data_consent_given_1` checkboxes without a visual `*`. Check `consent_notices` from `inspect_posting.py`.
- **Comboboxes (`React-Select`):** Use short unambiguous `query` + `match_mode: "prefix"` (e.g., `query: "India"`, `match: "India +91"` so `"India"` never matches `"British Indian Ocean Territory"`; for EEO decline use `"Decline"` -> `"Decline To Self Identify"`).
- **Post-submit 8-character email security code:** Greenhouse often displays an 8-character email verification code prompt after Submit. `open_prefill.py` detects `"security code"` / `"enter the 8-character code"`, stops cleanly, and logs `pending_verification` for manual completion (`--mode queue`).

## Ashby (`jobs.ashbyhq.com`)

- **UUID-prefixed radio & checkbox IDs:** Ashby prepends a random UUID to option IDs (`<uuid>_yes`, `<uuid>_no`). Always use `kind: "radio_suffix"` / `"checkbox_suffix"` with `suffix` taken from `inspect_posting.py`'s `id_suffix`.
- **Dedicated Resume upload vs. Autofill dropzone:** Always target the dedicated Resume file input selector—never the top "Autofill from resume" widget, which can scramble custom fields.
- **Location / country comboboxes:** Wait for `[role="option"]:visible` and match strictly (`prefix` or `exact`).
- **Honeypot / hidden fields:** `open_prefill.py` automatically skips `type=hidden`, `aria-hidden="true"`, and zero-box inputs.

## Lever (`jobs.lever.co`, `jobs.eu.lever.co`)

- **Apply URL:** Always navigate to `/apply` (automatically resolved by `inspect_posting.py`).
- **Custom cards (`cards[...]`)**: Lever renders custom questions inside `.application-question` blocks with radio/checkbox arrays; verify exact `name` / `label` from `inspect_posting.py`.
- **hCaptcha / Turnstile:** Lever frequently embeds hCaptcha near Submit. `open_prefill.py` pauses cleanly in `review` mode so the user completes verification and clicks Submit manually.

## Workday (`*.myworkdayjobs.com`) & Workable (`apply.workable.com`)

- **Workday:** Account-wall + multi-step wizard. Discover and inspect JD via `ats_boards.py` / `inspect_posting.py` (Workday CXS JSON API works without login!), then route submission strictly to `manual_regular_browser` with tailored resume + ready-to-paste answers.
- **Workable:** Actively blocks Playwright-driven browsers. Discover via `ats_boards.py --workable` (polite rate limit), then route submission strictly to `manual_regular_browser` (never launch Playwright against `apply.workable.com`).
