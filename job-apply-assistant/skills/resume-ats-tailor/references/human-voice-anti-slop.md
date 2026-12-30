# Human-Voice Anti-Slop Rules, Echo-Trap Prevention & Metric Discovery

Apply these rules to every resume bullet, cover letter, ATS short-answer essay, and outreach note. Verified automatically by `resume_ats_audit.py lint-voice`.

## 1. Anti-AI-Slop Writing Rules

- **Ban stock AI clichés:** Never use *delve, tapestry, testament, spearheaded, leveraged, orchestrated, utilized, synergy, cutting-edge, game-changer, results-driven, passionate about, dynamic professional, proven track record, seamless/seamlessly, fostered, navigated, championed, revolutionized*, or *"I hope this email finds you well"*.
- **Use concrete verbs instead:** *built, shipped, reduced, cut, designed, migrated, automated, fixed, debugged, profiled, wrote, led, scaled, tested, measured*.
- **Ban em-dashes (`—` / `--`) in prose:** Use periods, commas, or parentheses.
- **Ban `"not only X, but also Y"` / `"not just X, but Y"` AI cadence.**
- **Ban passive openers:** Replace *"Responsible for..."*, *"Worked on..."*, *"Helped with..."*, *"Assisted in..."* with direct personal ownership verbs.
- **Trim `-ing` participial riders:** Instead of *"Built a cache, ensuring faster responses and driving better UX"*, state the concrete measured outcome: *"Added Redis caching to the search API, cutting p95 latency from 420ms to 190ms."*
- **No first-person pronouns (`I`, `me`, `my`, `we`, `our`)** in resume bullets.
- **Zero unresolved placeholders:** Never leave `[TBD]`, `[TODO]`, `[DATA NEEDED]`, `XX%`, or `example.com` in any final document.

## 2. JD Echo-Trap Check

Mirror **exact technical nouns** (`Kubernetes`, `PostgreSQL`, `gRPC`, `Terraform`), but **never copy 6+ word marketing sentences verbatim from the JD** (e.g., *"reimagining the future of frictionless enterprise commerce"*). Rewrite motivations and domain framing in plain, grounded language.

## 3. 6-Category Truthful Metric Discovery (Ask, Never Invent)

When a base resume bullet lacks concrete impact, ask the user targeted questions across these 6 categories before rewriting:
1. **Money / Cost:** infra spend saved, revenue supported, compute cost cut.
2. **Time / Latency:** build time, p95/p99 latency, manual hours saved per week.
3. **Percentages / Rates:** error-rate drop, cache hit ratio, test coverage delta, uptime SLA.
4. **Volume / Scale:** requests/sec, records processed, daily active users, services owned.
5. **Quality / Reliability:** incidents prevented, MTTR drop, bug escape reduction.
6. **Frequency / Cadence:** release cadence improved, daily/hourly pipeline runs.

If the user has no exact figure, keep the bullet honest and qualitative—**never fabricate a number or guess a percentage**.
