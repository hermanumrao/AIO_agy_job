#!/usr/bin/env python3
"""Query 13 public unauthenticated ATS JSON/XML/RSS job boards and zero-key feeds.

Pure Python standard library (zero Playwright, zero browser tabs, zero auth).
Supports:
- 13 public ATS boards: Greenhouse (US/EU), Lever (US/EU), Ashby, SmartRecruiters,
  Recruitee, Workday CXS, Personio XML, Teamtailor RSS, BambooHR, BreezyHR,
  Pinpoint, Rippling, and Workable (read-only discovery widget; polite rate limit,
  never automated Playwright submission).
- Zero-key public feeds: Hacker News "Who is hiring", RemoteOK, Remotive,
  Arbeitnow, and Himalayas.
- Parallel company-slug / careers-URL ATS auto-resolver (--resolve).
- Persistent watchlist (--watchlist), cross-run seen-jobs diff monitor
  (--seen-store -> NEW / REMOVED / CHANGED), canonical URL stripping
  (utm_*/ref), multi-city repost consolidation, posting-age / ghost-risk flags,
  and boundary-aware keyword matching (preserving C, C++, C#, .NET, Node.js,
  AI, ML, QA, SRE).

Backward compatible with v1.1 CLI flags (--greenhouse, --ashby, --locations,
--keywords, --exclude-titles, --exclude-companies, --max-workers).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
}

TRACKING_QUERY_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "referer", "referrer", "source", "src", "gh_src", "lever-source",
    "lever-origin", "ashby_jid", "trk", "fbclid", "gclid",
})

SUPPORTED_ATS = (
    "greenhouse", "greenhouse_eu", "ashby", "lever", "lever_eu",
    "smartrecruiters", "recruitee", "workday", "personio", "teamtailor",
    "bamboohr", "breezy", "pinpoint", "rippling", "workable",
)
SUPPORTED_FEEDS = ("hn", "remoteok", "remotive", "arbeitnow", "himalayas")

# Per-provider polite pacing lock (seconds between requests) to avoid HTTP 429 bursts.
_PROVIDER_MIN_DELAY: dict[str, float] = {
    "workable": 1.1,
    "workday": 0.4,
    "smartrecruiters": 0.25,
    "hn": 0.15,
}
_PROVIDER_LOCKS: dict[str, threading.Lock] = {}
_PROVIDER_LAST_CALL: dict[str, float] = {}
_LOCK_GUARD = threading.Lock()


def _pace_provider(provider: str) -> None:
    delay = _PROVIDER_MIN_DELAY.get(provider, 0.0)
    if delay <= 0:
        return
    with _LOCK_GUARD:
        lock = _PROVIDER_LOCKS.setdefault(provider, threading.Lock())
    with lock:
        now = time.monotonic()
        last = _PROVIDER_LAST_CALL.get(provider, 0.0)
        wait = delay - (now - last)
        if wait > 0:
            time.sleep(wait)
        _PROVIDER_LAST_CALL[provider] = time.monotonic()


def clean_ws(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def strip_html_tags(raw: str) -> str:
    if not raw:
        return ""
    no_tags = re.sub(r"<[^>]+>", " ", html.unescape(raw))
    return clean_ws(no_tags)


def normalize_text(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text or "")
    no_accents = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return no_accents.lower()


def contains_term(text: str, term: str) -> bool:
    """Boundary-aware match preserving C, C++, C#, .NET, Node.js, AI, ML, QA, SRE."""
    needle = normalize_text(term).strip()
    if not needle:
        return False
    hay = normalize_text(text)
    # Use boundary guard around alnum/+#. characters so 'c' doesn't match 'css' and 'ai' doesn't match 'email'.
    if len(needle) <= 4 or any(ch in needle for ch in ("+", "#", ".")):
        pat = rf"(?<![a-z0-9+#.]){re.escape(needle)}(?![a-z0-9+#])"
        return bool(re.search(pat, hay))
    # Tolerate hyphen/space variation for compound titles like "front-end" / "full stack".
    flex = re.sub(r"[\s\-]+", r"[\\s\\-]+", re.escape(needle).replace(r"\ ", " ").replace(r"\-", "-"))
    pat = rf"(?<![a-z0-9+#]){flex}(?![a-z0-9+#])"
    return bool(re.search(pat, hay))


def canonicalize_url(url: str) -> str:
    """Strip tracking query parameters (utm_*, ref, gh_src, etc.) for stable dedup."""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme.lower() not in ("http", "https"):
            return ""
        qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        kept = [(k, v) for k, v in qs if k.lower() not in TRACKING_QUERY_PARAMS]
        clean_query = urllib.parse.urlencode(kept)
        path = parsed.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, clean_query, ""))
    except Exception:
        return raw


def parse_iso_date(value: Any) -> str | None:
    """Normalize ISO strings, RFC-2822 dates, or Unix sec/ms timestamps to YYYY-MM-DD."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts <= 0:
            return None
        # Lever uses epoch milliseconds (> 1e11).
        if ts > 1e11:
            ts /= 1000.0
        try:
            return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%d")
        except Exception:
            return None
    s = str(value).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{10,13}", s):
        return parse_iso_date(int(s))
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    try:
        parsed = email.utils.parsedate_to_datetime(s)
        if parsed:
            return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        pass
    # Workday relative text: "Posted Today", "Posted Yesterday", "Posted 5 Days Ago", "Posted 30+ Days Ago"
    low = s.lower()
    today = dt.datetime.now(dt.timezone.utc).date()
    if "today" in low:
        return today.isoformat()
    if "yesterday" in low:
        return (today - dt.timedelta(days=1)).isoformat()
    m_days = re.search(r"(\d+)\+?\s+days?\s+ago", low)
    if m_days:
        return (today - dt.timedelta(days=int(m_days.group(1)))).isoformat()
    return None


def compute_age_days(posted_at: str | None, today: dt.date | None = None) -> int | None:
    if not posted_at:
        return None
    try:
        d = dt.date.fromisoformat(posted_at[:10])
        ref = today or dt.datetime.now(dt.timezone.utc).date()
        return max(0, (ref - d).days)
    except Exception:
        return None


def make_job_key(ats: str, slug: str, job_id: str, url: str, title: str) -> str:
    canon = canonicalize_url(url)
    base = f"{ats}:{slug.lower()}:{job_id or canon or title.lower()}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def normalize_job(
    *,
    ats: str,
    slug: str,
    title: str,
    location: str,
    url: str,
    job_id: str = "",
    company: str = "",
    department: str = "",
    workplace_type: str = "",
    employment_type: str = "",
    compensation: str = "",
    posted_at: str | None = None,
    apply_mode: str = "playwright",
    snippet: str = "",
) -> dict[str, Any]:
    clean_url = canonicalize_url(url) or (url or "").strip()
    clean_title = clean_ws(title)
    clean_loc = clean_ws(location)
    iso_date = parse_iso_date(posted_at)
    age_days = compute_age_days(iso_date)
    ghost_risk = "unknown"
    if age_days is not None:
        ghost_risk = "high" if age_days >= 60 else ("medium" if age_days >= 30 else "low")
    rec: dict[str, Any] = {
        "job_key": make_job_key(ats, slug, job_id, clean_url, clean_title),
        "ats": ats,
        "slug": slug,
        "company": clean_ws(company) or slug,
        "title": clean_title,
        "location": clean_loc,
        "url": clean_url,
        "apply_mode": apply_mode,
    }
    if job_id:
        rec["job_id"] = str(job_id)
    if department:
        rec["department"] = clean_ws(department)
    if workplace_type:
        rec["workplace_type"] = clean_ws(workplace_type)
    if employment_type:
        rec["employment_type"] = clean_ws(employment_type)
    if compensation:
        rec["compensation"] = clean_ws(compensation)
    if iso_date:
        rec["posted_at"] = iso_date
        rec["age_days"] = age_days
    rec["ghost_risk"] = ghost_risk
    if snippet:
        rec["snippet"] = clean_ws(snippet)[:300]
    return rec


def http_fetch(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
    provider: str = "",
) -> tuple[int, str, str]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if provider:
        _pace_provider(provider)
    req_headers = dict(DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)
    data_bytes = None
    if payload is not None:
        data_bytes = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200) or 200), resp.geturl(), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace") if exc.fp else ""
        return int(exc.code), exc.geturl() or url, body


def fetch_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
    provider: str = "",
) -> Any:
    status, _, body = http_fetch(
        url, method=method, payload=payload, headers=headers, timeout=timeout, provider=provider
    )
    if status == 429:
        raise RuntimeError(f"HTTP 429 rate-limited by {provider or url}; stopping cleanly without retry storm")
    if status != 200:
        raise RuntimeError(f"HTTP {status} for {url}")
    return json.loads(body)


# ---------------------------------------------------------------------------
# 13 Public Unauthenticated ATS Adapters
# ---------------------------------------------------------------------------


def parse_greenhouse_payload(slug: str, data: dict[str, Any], ats: str = "greenhouse") -> list[dict[str, Any]]:
    jobs = []
    for j in data.get("jobs") or []:
        if not isinstance(j, dict):
            continue
        depts = ", ".join(clean_ws(d.get("name", "")) for d in (j.get("departments") or []) if isinstance(d, dict) and d.get("name"))
        posted = j.get("first_published") or j.get("updated_at")
        jobs.append(normalize_job(
            ats=ats,
            slug=slug,
            job_id=str(j.get("id") or ""),
            company=clean_ws(j.get("company_name") or "") or slug,
            title=j.get("title") or "",
            location=(j.get("location") or {}).get("name") or "",
            url=j.get("absolute_url") or "",
            department=depts,
            posted_at=posted,
            snippet=strip_html_tags(j.get("content") or ""),
        ))
    return jobs


def query_greenhouse(slug: str, timeout: float = 15.0, eu: bool = False) -> tuple[str, list[dict[str, Any]], str | None]:
    ats = "greenhouse_eu" if eu else "greenhouse"
    host = "boards-api.eu.greenhouse.io" if eu else "boards-api.greenhouse.io"
    url = f"https://{host}/v1/boards/{urllib.parse.quote(slug)}/jobs?content=true"
    try:
        data = fetch_json(url, timeout=timeout, provider="greenhouse")
        return f"{ats}:{slug}", parse_greenhouse_payload(slug, data, ats=ats), None
    except Exception as exc:
        return f"{ats}:{slug}", [], str(exc)


def parse_ashby_payload(slug: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for j in data.get("jobs") or []:
        if not isinstance(j, dict):
            continue
        # Critical Ashby quirk: filter out unlisted internal postings!
        if j.get("isListed") is False:
            continue
        primary = clean_ws(j.get("location") or "")
        secondary = [
            clean_ws(s.get("location") or s.get("locationName") or "")
            for s in (j.get("secondaryLocations") or [])
            if isinstance(s, dict) and (s.get("location") or s.get("locationName"))
        ]
        full_loc = " / ".join(dict.fromkeys(x for x in [primary, *secondary] if x))
        comp_obj = j.get("compensation") if isinstance(j.get("compensation"), dict) else {}
        comp = comp_obj.get("compensationTierSummary") or comp_obj.get("scrapeableCompensationSalarySummary") or ""
        jobs.append(normalize_job(
            ats="ashby",
            slug=slug,
            job_id=str(j.get("id") or ""),
            title=j.get("title") or "",
            location=full_loc,
            url=j.get("jobUrl") or j.get("applyUrl") or "",
            department=j.get("department") or j.get("team") or "",
            workplace_type=j.get("workplaceType") or ("Remote" if j.get("isRemote") else ""),
            employment_type=j.get("employmentType") or "",
            compensation=comp,
            posted_at=j.get("publishedAt") or j.get("publishedDate"),
            snippet=j.get("descriptionPlain") or strip_html_tags(j.get("descriptionHtml") or ""),
        ))
    return jobs


def query_ashby(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(slug)}?includeCompensation=true"
    try:
        data = fetch_json(url, timeout=timeout, provider="ashby")
        return f"ashby:{slug}", parse_ashby_payload(slug, data), None
    except Exception as exc:
        return f"ashby:{slug}", [], str(exc)


def parse_lever_payload(slug: str, data: list[dict[str, Any]], ats: str = "lever") -> list[dict[str, Any]]:
    jobs = []
    for j in data or []:
        if not isinstance(j, dict):
            continue
        cats = j.get("categories") or {}
        locs = cats.get("allLocations") or ([cats.get("location")] if cats.get("location") else [])
        loc = " / ".join(dict.fromkeys(clean_ws(str(x)) for x in locs if x))
        sal = j.get("salaryRange")
        comp = ""
        if isinstance(sal, dict) and (sal.get("min") or sal.get("max")):
            cur = sal.get("currency") or ""
            interval = sal.get("interval") or ""
            comp = f"{cur} {sal.get('min', '')}-{sal.get('max', '')} {interval}".strip()
        jobs.append(normalize_job(
            ats=ats,
            slug=slug,
            job_id=str(j.get("id") or ""),
            title=j.get("text") or "",
            location=loc,
            url=j.get("hostedUrl") or j.get("applyUrl") or "",
            department=cats.get("department") or cats.get("team") or "",
            workplace_type=j.get("workplaceType") or "",
            employment_type=cats.get("commitment") or "",
            compensation=comp,
            posted_at=j.get("createdAt"),  # ms epoch handled by parse_iso_date
            snippet=j.get("descriptionPlain") or strip_html_tags(j.get("description") or ""),
        ))
    return jobs


def query_lever(slug: str, timeout: float = 15.0, eu: bool = False) -> tuple[str, list[dict[str, Any]], str | None]:
    ats = "lever_eu" if eu else "lever"
    hosts = ["api.eu.lever.co"] if eu else ["api.lever.co", "api.eu.lever.co"]
    last_err = ""
    for idx, host in enumerate(hosts):
        url = f"https://{host}/v0/postings/{urllib.parse.quote(slug)}?mode=json"
        try:
            data = fetch_json(url, timeout=timeout, provider="lever")
            if isinstance(data, list):
                eff_ats = "lever_eu" if "eu." in host else "lever"
                return f"{ats}:{slug}", parse_lever_payload(slug, data, ats=eff_ats), None
        except Exception as exc:
            last_err = str(exc)
            if "HTTP 404" not in last_err or idx == len(hosts) - 1:
                break
    return f"{ats}:{slug}", [], last_err or "Failed to fetch Lever board"


def parse_smartrecruiters_payload(slug: str, content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    jobs = []
    for j in content or []:
        if not isinstance(j, dict):
            continue
        loc_obj = j.get("location") or {}
        loc_parts = [loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")]
        loc = ", ".join(clean_ws(str(x)) for x in loc_parts if x)
        if loc_obj.get("remote"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        jid = str(j.get("id") or "")
        posting_url = f"https://jobs.smartrecruiters.com/{slug}/{jid}" if jid else ""
        comp_name = (j.get("company") or {}).get("name") or slug
        dept = (j.get("department") or {}).get("label") or ""
        emp = (j.get("typeOfEmployment") or {}).get("label") or ""
        jobs.append(normalize_job(
            ats="smartrecruiters",
            slug=slug,
            job_id=jid,
            company=comp_name,
            title=j.get("name") or "",
            location=loc,
            url=posting_url,
            department=dept,
            workplace_type="Remote" if loc_obj.get("remote") else "",
            employment_type=emp,
            posted_at=j.get("releasedDate"),
        ))
    return jobs


def query_smartrecruiters(slug: str, timeout: float = 15.0, max_pages: int = 5) -> tuple[str, list[dict[str, Any]], str | None]:
    all_content: list[dict[str, Any]] = []
    offset = 0
    limit = 100
    try:
        for _ in range(max_pages):
            url = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(slug)}/postings?limit={limit}&offset={offset}"
            data = fetch_json(url, timeout=timeout, provider="smartrecruiters")
            batch = data.get("content") or []
            if not isinstance(batch, list) or not batch:
                break
            all_content.extend(batch)
            total = int(data.get("totalFound") or len(all_content))
            offset += len(batch)
            if offset >= total or len(batch) < limit:
                break
        return f"smartrecruiters:{slug}", parse_smartrecruiters_payload(slug, all_content), None
    except Exception as exc:
        return f"smartrecruiters:{slug}", [], str(exc)


def parse_recruitee_payload(slug: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for o in data.get("offers") or []:
        if not isinstance(o, dict):
            continue
        loc = o.get("location") or ", ".join(x for x in (o.get("city"), o.get("state_name"), o.get("country")) if x)
        wp = "Remote" if o.get("remote") else ("Hybrid" if o.get("hybrid") else ("On-site" if o.get("on_site") else ""))
        sal = ""
        if o.get("min_salary") or o.get("max_salary"):
            sal = f"{o.get('salary_currency', '')} {o.get('min_salary', '')}-{o.get('max_salary', '')}".strip()
        jobs.append(normalize_job(
            ats="recruitee",
            slug=slug,
            job_id=str(o.get("id") or o.get("slug") or ""),
            company=o.get("company_name") or slug,
            title=o.get("title") or "",
            location=loc,
            url=o.get("careers_url") or o.get("careers_apply_url") or "",
            department=o.get("department") or "",
            workplace_type=wp,
            employment_type=o.get("employment_type_code") or "",
            compensation=sal,
            posted_at=o.get("published_at") or o.get("created_at"),
            snippet=strip_html_tags(o.get("description") or ""),
        ))
    return jobs


def query_recruitee(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://{urllib.parse.quote(slug)}.recruitee.com/api/offers/"
    try:
        data = fetch_json(url, timeout=timeout, provider="recruitee")
        return f"recruitee:{slug}", parse_recruitee_payload(slug, data), None
    except Exception as exc:
        return f"recruitee:{slug}", [], str(exc)


def parse_workday_spec(spec: str) -> tuple[str, str, str]:
    """Parse 'tenant:wd5:site' or 'tenant|wd5|site' or full myworkdayjobs.com URL."""
    s = spec.strip()
    if s.startswith("http://") or s.startswith("https://"):
        parsed = urllib.parse.urlsplit(s)
        host_parts = (parsed.hostname or "").split(".")
        if len(host_parts) >= 3:
            tenant, wd = host_parts[0], host_parts[1]
            path_parts = [p for p in parsed.path.split("/") if p]
            # Skip locale segment like en-US
            if path_parts and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", path_parts[0]):
                path_parts = path_parts[1:]
            site = path_parts[0] if path_parts else "External"
            return tenant, wd, site
    sep = "|" if "|" in s else ":"
    parts = [p.strip() for p in s.split(sep) if p.strip()]
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    if len(parts) == 2:
        return parts[0], parts[1], "External"
    raise ValueError(f"Workday spec must be 'tenant:wdN:site' or URL, got {spec!r}")


def parse_workday_payload(tenant: str, wd: str, site: str, postings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    base = f"https://{tenant}.{wd}.myworkdayjobs.com/{site}"
    jobs = []
    for p in postings or []:
        if not isinstance(p, dict):
            continue
        ext = (p.get("externalPath") or "").strip()
        url = f"{base}{ext}" if ext.startswith("/") else f"{base}/{ext}" if ext else base
        req_id = ""
        bf = p.get("bulletFields")
        if isinstance(bf, list) and bf:
            req_id = str(bf[0])
        jobs.append(normalize_job(
            ats="workday",
            slug=f"{tenant}:{wd}:{site}",
            job_id=req_id or ext,
            company=tenant,
            title=p.get("title") or "",
            location=p.get("locationsText") or "",
            url=url,
            posted_at=p.get("postedOn"),
            apply_mode="manual_regular_browser",
        ))
    return jobs


def query_workday(spec: str, timeout: float = 15.0, max_pages: int = 5, search_text: str = "") -> tuple[str, list[dict[str, Any]], str | None]:
    try:
        tenant, wd, site = parse_workday_spec(spec)
    except Exception as exc:
        return f"workday:{spec}", [], str(exc)
    url = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    postings: list[dict[str, Any]] = []
    offset = 0
    limit = 20  # Workday CXS enforces limit <= 20; total is only returned on page 1!
    total: int | None = None
    try:
        for page_idx in range(max_pages):
            data = fetch_json(
                url,
                method="POST",
                payload={"appliedFacets": {}, "limit": limit, "offset": offset, "searchText": search_text},
                timeout=timeout,
                provider="workday",
            )
            if page_idx == 0 and isinstance(data.get("total"), int):
                total = data["total"]
            batch = data.get("jobPostings") or []
            if not batch:
                break
            postings.extend(batch)
            offset += len(batch)
            if len(batch) < limit or (total is not None and offset >= total):
                break
        return f"workday:{tenant}:{wd}:{site}", parse_workday_payload(tenant, wd, site, postings), None
    except Exception as exc:
        return f"workday:{tenant}:{wd}:{site}", [], str(exc)


def parse_personio_xml(slug: str, raw_xml: str, domain: str = "jobs.personio.de") -> list[dict[str, Any]]:
    jobs = []
    root = ET.fromstring(raw_xml)
    for pos in root.findall(".//position"):
        pid = (pos.findtext("id") or "").strip()
        title = (pos.findtext("name") or "").strip()
        office = (pos.findtext("office") or "").strip()
        dept = (pos.findtext("department") or "").strip()
        emp = (pos.findtext("employmentType") or "").strip()
        created = (pos.findtext("createdAt") or "").strip()
        url = f"https://{slug}.{domain}/job/{pid}" if pid else f"https://{slug}.{domain}/"
        jobs.append(normalize_job(
            ats="personio",
            slug=slug,
            job_id=pid,
            title=title,
            location=office,
            url=url,
            department=dept,
            employment_type=emp,
            posted_at=created,
        ))
    return jobs


def query_personio(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    last_err = ""
    for domain in ("jobs.personio.de", "jobs.personio.com"):
        url = f"https://{urllib.parse.quote(slug)}.{domain}/xml"
        try:
            st, _, raw = http_fetch(url, timeout=timeout, provider="personio")
            if st == 200 and "<position" in raw:
                return f"personio:{slug}", parse_personio_xml(slug, raw, domain=domain), None
            last_err = f"HTTP {st}"
        except Exception as exc:
            last_err = str(exc)
    return f"personio:{slug}", [], last_err or "Failed to fetch Personio XML"


def parse_teamtailor_rss(slug: str, raw_xml: str) -> list[dict[str, Any]]:
    jobs = []
    root = ET.fromstring(raw_xml)
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link).strip()
        pub = (item.findtext("pubDate") or "").strip()
        desc = strip_html_tags(item.findtext("description") or "")
        # Teamtailor RSS optionally includes <tt:location> or <location>
        loc = ""
        for child in item:
            tag = child.tag.split("}")[-1].lower()
            if tag == "location" and (child.text or "").strip():
                loc = (child.text or "").strip()
                break
        jobs.append(normalize_job(
            ats="teamtailor",
            slug=slug,
            job_id=guid,
            title=title,
            location=loc,
            url=link,
            posted_at=pub,
            snippet=desc,
        ))
    return jobs


def query_teamtailor(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://{urllib.parse.quote(slug)}.teamtailor.com/jobs.rss"
    try:
        st, _, raw = http_fetch(url, timeout=timeout, provider="teamtailor")
        if st != 200:
            return f"teamtailor:{slug}", [], f"HTTP {st}"
        return f"teamtailor:{slug}", parse_teamtailor_rss(slug, raw), None
    except Exception as exc:
        return f"teamtailor:{slug}", [], str(exc)


def parse_bamboohr_payload(slug: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for j in data.get("result") or []:
        if not isinstance(j, dict):
            continue
        jid = str(j.get("id") or "")
        loc_obj = j.get("location") if isinstance(j.get("location"), dict) else {}
        loc = ", ".join(clean_ws(str(x)) for x in (loc_obj.get("city"), loc_obj.get("state"), loc_obj.get("country")) if x)
        if j.get("isRemote"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        url = f"https://{slug}.bamboohr.com/careers/{jid}" if jid else f"https://{slug}.bamboohr.com/careers"
        jobs.append(normalize_job(
            ats="bamboohr",
            slug=slug,
            job_id=jid,
            title=j.get("jobOpeningName") or "",
            location=loc,
            url=url,
            department=j.get("departmentLabel") or "",
            employment_type=j.get("employmentStatusLabel") or "",
            workplace_type="Remote" if j.get("isRemote") else "",
        ))
    return jobs


def query_bamboohr(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://{urllib.parse.quote(slug)}.bamboohr.com/careers/list"
    try:
        data = fetch_json(url, timeout=timeout, provider="bamboohr")
        return f"bamboohr:{slug}", parse_bamboohr_payload(slug, data), None
    except Exception as exc:
        return f"bamboohr:{slug}", [], str(exc)


def parse_breezy_payload(slug: str, data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    jobs = []
    for j in data or []:
        if not isinstance(j, dict):
            continue
        loc_obj = j.get("location") if isinstance(j.get("location"), dict) else {}
        loc = loc_obj.get("name") or ", ".join(x for x in (loc_obj.get("city"), loc_obj.get("state"), loc_obj.get("country")) if x)
        if loc_obj.get("is_remote"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        jobs.append(normalize_job(
            ats="breezy",
            slug=slug,
            job_id=str(j.get("id") or j.get("friendly_id") or ""),
            company=(j.get("company") or {}).get("name") or slug,
            title=j.get("name") or "",
            location=loc,
            url=j.get("url") or "",
            department=j.get("department") or "",
            employment_type=(j.get("type") or {}).get("name") or "",
            workplace_type="Remote" if loc_obj.get("is_remote") else "",
            posted_at=j.get("published_date") or j.get("creation_date"),
        ))
    return jobs


def query_breezy(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://{urllib.parse.quote(slug)}.breezy.hr/json"
    try:
        data = fetch_json(url, timeout=timeout, provider="breezy")
        return f"breezy:{slug}", parse_breezy_payload(slug, data if isinstance(data, list) else []), None
    except Exception as exc:
        return f"breezy:{slug}", [], str(exc)


def parse_pinpoint_payload(slug: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for j in data.get("data") or []:
        if not isinstance(j, dict):
            continue
        loc_obj = j.get("location") if isinstance(j.get("location"), dict) else {}
        loc = loc_obj.get("name") or ", ".join(x for x in (loc_obj.get("city"), loc_obj.get("province")) if x)
        comp = j.get("compensation") or ""
        if not comp and (j.get("compensation_minimum") or j.get("compensation_maximum")):
            comp = f"{j.get('compensation_currency', '')} {j.get('compensation_minimum', '')}-{j.get('compensation_maximum', '')}".strip()
        jobs.append(normalize_job(
            ats="pinpoint",
            slug=slug,
            job_id=str(j.get("id") or ""),
            title=j.get("title") or "",
            location=loc,
            url=j.get("url") or "",
            department=(j.get("job") or {}).get("department", {}).get("name") if isinstance(j.get("job"), dict) else "",
            workplace_type=j.get("workplace_type_text") or j.get("workplace_type") or "",
            employment_type=j.get("employment_type_text") or j.get("employment_type") or "",
            compensation=comp,
            snippet=strip_html_tags(j.get("description") or ""),
        ))
    return jobs


def query_pinpoint(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://{urllib.parse.quote(slug)}.pinpointhq.com/postings.json"
    try:
        data = fetch_json(url, timeout=timeout, provider="pinpoint")
        return f"pinpoint:{slug}", parse_pinpoint_payload(slug, data), None
    except Exception as exc:
        return f"pinpoint:{slug}", [], str(exc)


def parse_rippling_payload(slug: str, data: Any) -> list[dict[str, Any]]:
    items = data if isinstance(data, list) else (data.get("items") or data.get("jobs") or [])
    jobs = []
    for j in items:
        if not isinstance(j, dict):
            continue
        loc_obj = j.get("workLocation") or j.get("location") or {}
        loc = loc_obj.get("label") or loc_obj.get("name") or "" if isinstance(loc_obj, dict) else str(loc_obj)
        dept_obj = j.get("department") or {}
        dept = dept_obj.get("label") or dept_obj.get("name") or "" if isinstance(dept_obj, dict) else str(dept_obj)
        jobs.append(normalize_job(
            ats="rippling",
            slug=slug,
            job_id=str(j.get("uuid") or j.get("id") or ""),
            title=j.get("name") or j.get("title") or "",
            location=loc,
            url=j.get("url") or "",
            department=dept,
            employment_type=j.get("employmentType") or "",
        ))
    return jobs


def query_rippling(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://api.rippling.com/platform/api/ats/v1/board/{urllib.parse.quote(slug)}/jobs"
    try:
        data = fetch_json(url, timeout=timeout, provider="rippling")
        return f"rippling:{slug}", parse_rippling_payload(slug, data), None
    except Exception as exc:
        return f"rippling:{slug}", [], str(exc)


def parse_workable_payload(slug: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for j in data.get("jobs") or []:
        if not isinstance(j, dict):
            continue
        loc_parts = [j.get("city"), j.get("state"), j.get("country")]
        loc = ", ".join(clean_ws(str(x)) for x in loc_parts if x)
        if j.get("telecommuting"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        # Workable is strictly discovery-only -> manual_regular_browser for application!
        jobs.append(normalize_job(
            ats="workable",
            slug=slug,
            job_id=str(j.get("shortcode") or ""),
            company=data.get("name") or slug,
            title=j.get("title") or "",
            location=loc,
            url=j.get("url") or j.get("shortlink") or "",
            department=j.get("department") or "",
            workplace_type="Remote" if j.get("telecommuting") else "",
            employment_type=j.get("employment_type") or "",
            posted_at=j.get("published_on"),
            apply_mode="manual_regular_browser",
        ))
    return jobs


def query_workable(slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    url = f"https://apply.workable.com/api/v1/widget/accounts/{urllib.parse.quote(slug)}"
    try:
        data = fetch_json(url, timeout=timeout, provider="workable")
        return f"workable:{slug}", parse_workable_payload(slug, data), None
    except Exception as exc:
        return f"workable:{slug}", [], str(exc)


# ---------------------------------------------------------------------------
# Zero-Key Public Aggregator Feeds
# ---------------------------------------------------------------------------


def query_remoteok(timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    try:
        data = fetch_json("https://remoteok.com/api", timeout=timeout, provider="remoteok")
        jobs = []
        for j in (data if isinstance(data, list) else [])[1:]:
            if not isinstance(j, dict) or not j.get("position"):
                continue
            sal = ""
            if j.get("salary_min") or j.get("salary_max"):
                sal = f"USD {j.get('salary_min', '')}-{j.get('salary_max', '')}".strip()
            jobs.append(normalize_job(
                ats="remoteok",
                slug=re.sub(r"[^a-z0-9-]+", "-", (j.get("company") or "unknown").lower()).strip("-") or "unknown",
                job_id=str(j.get("id") or ""),
                company=j.get("company") or "",
                title=j.get("position") or "",
                location=j.get("location") or "Remote",
                url=j.get("apply_url") or j.get("url") or "",
                workplace_type="Remote",
                compensation=sal,
                posted_at=j.get("date") or j.get("epoch"),
                snippet=", ".join(j.get("tags") or []),
            ))
        return "feed:remoteok", jobs, None
    except Exception as exc:
        return "feed:remoteok", [], str(exc)


def query_remotive(timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    try:
        data = fetch_json("https://remotive.com/api/remote-jobs", timeout=timeout, provider="remotive")
        jobs = []
        for j in data.get("jobs") or []:
            if not isinstance(j, dict):
                continue
            jobs.append(normalize_job(
                ats="remotive",
                slug=re.sub(r"[^a-z0-9-]+", "-", (j.get("company_name") or "unknown").lower()).strip("-") or "unknown",
                job_id=str(j.get("id") or ""),
                company=j.get("company_name") or "",
                title=j.get("title") or "",
                location=j.get("candidate_required_location") or "Remote",
                url=j.get("url") or "",
                department=j.get("category") or "",
                workplace_type="Remote",
                employment_type=j.get("job_type") or "",
                compensation=j.get("salary") or "",
                posted_at=j.get("publication_date"),
            ))
        return "feed:remotive", jobs, None
    except Exception as exc:
        return "feed:remotive", [], str(exc)


def query_arbeitnow(timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    try:
        data = fetch_json("https://www.arbeitnow.com/api/job-board-api", timeout=timeout, provider="arbeitnow")
        jobs = []
        for j in data.get("data") or []:
            if not isinstance(j, dict):
                continue
            jobs.append(normalize_job(
                ats="arbeitnow",
                slug=re.sub(r"[^a-z0-9-]+", "-", (j.get("company_name") or "unknown").lower()).strip("-") or "unknown",
                job_id=str(j.get("slug") or ""),
                company=j.get("company_name") or "",
                title=j.get("title") or "",
                location=j.get("location") or ("Remote" if j.get("remote") else ""),
                url=j.get("url") or "",
                workplace_type="Remote" if j.get("remote") else "",
                employment_type=", ".join(j.get("job_types") or []),
                posted_at=j.get("created_at"),
                snippet=", ".join(j.get("tags") or []),
            ))
        return "feed:arbeitnow", jobs, None
    except Exception as exc:
        return "feed:arbeitnow", [], str(exc)


def query_himalayas(timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    try:
        data = fetch_json("https://himalayas.app/jobs/api?limit=100", timeout=timeout, provider="himalayas")
        jobs = []
        for j in data.get("jobs") or []:
            if not isinstance(j, dict):
                continue
            locs = j.get("locationRestrictions") or []
            loc = ", ".join(str(x) for x in locs) if isinstance(locs, list) and locs else "Remote"
            sal = ""
            if j.get("minSalary") or j.get("maxSalary"):
                sal = f"{j.get('currency', '')} {j.get('minSalary', '')}-{j.get('maxSalary', '')}".strip()
            jobs.append(normalize_job(
                ats="himalayas",
                slug=re.sub(r"[^a-z0-9-]+", "-", (j.get("companyName") or "unknown").lower()).strip("-") or "unknown",
                job_id=str(j.get("guid") or ""),
                company=j.get("companyName") or "",
                title=j.get("title") or "",
                location=loc,
                url=j.get("applicationLink") or j.get("guid") or "",
                workplace_type="Remote",
                employment_type=j.get("employmentType") or "",
                compensation=sal,
                posted_at=j.get("pubDate"),
            ))
        return "feed:himalayas", jobs, None
    except Exception as exc:
        return "feed:himalayas", [], str(exc)


def query_hn_whoishiring(timeout: float = 15.0, limit: int = 80) -> tuple[str, list[dict[str, Any]], str | None]:
    """Fetch latest Hacker News 'Ask HN: Who is hiring?' top-level postings via Algolia API."""
    try:
        search_url = (
            "https://hn.algolia.com/api/v1/search_by_date?"
            "query=%22Ask+HN%3A+Who+is+hiring%22&tags=story,author_whoishiring&hitsPerPage=1"
        )
        sdata = fetch_json(search_url, timeout=timeout, provider="hn")
        hits = sdata.get("hits") or []
        if not hits:
            return "feed:hn", [], "No recent 'Who is hiring' thread found"
        story_id = hits[0].get("objectID")
        item_url = f"https://hn.algolia.com/api/v1/items/{story_id}"
        story = fetch_json(item_url, timeout=timeout, provider="hn")
        jobs = []
        for child in (story.get("children") or [])[:limit]:
            text = strip_html_tags(child.get("text") or "")
            if not text or len(text) < 25:
                continue
            first_line = text.split("\n", 1)[0][:220]
            parts = [p.strip() for p in first_line.split("|") if p.strip()]
            company = parts[0][:80] if parts else "HN Poster"
            title = parts[1][:120] if len(parts) >= 2 else first_line[:120]
            loc = parts[2][:100] if len(parts) >= 3 else ""
            urls = re.findall(r"https?://[^\s<>\"')]+", text)
            job_url = urls[0] if urls else f"https://news.ycombinator.com/item?id={child.get('id')}"
            jobs.append(normalize_job(
                ats="hn",
                slug=re.sub(r"[^a-z0-9-]+", "-", company.lower()).strip("-")[:40] or "hn",
                job_id=str(child.get("id") or ""),
                company=company,
                title=title,
                location=loc,
                url=job_url,
                posted_at=child.get("created_at"),
                snippet=text[:300],
            ))
        return "feed:hn", jobs, None
    except Exception as exc:
        return "feed:hn", [], str(exc)


# ---------------------------------------------------------------------------
# ATS Auto-Resolver (--resolve company-slugs or career URLs)
# ---------------------------------------------------------------------------


_CAREERS_ATS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("greenhouse", re.compile(r"(?:job-)?boards(?:-api)?\.greenhouse\.io/(?:v1/boards/|embed/job_board\?for=)?([A-Za-z0-9_-]+)", re.I)),
    ("greenhouse_eu", re.compile(r"(?:job-)?boards(?:-api)?\.eu\.greenhouse\.io/(?:v1/boards/)?([A-Za-z0-9_-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)", re.I)),
    ("lever_eu", re.compile(r"jobs\.eu\.lever\.co/([A-Za-z0-9_.-]+)", re.I)),
    ("smartrecruiters", re.compile(r"jobs\.smartrecruiters\.com/([A-Za-z0-9_.-]+)", re.I)),
    ("recruitee", re.compile(r"([A-Za-z0-9_-]+)\.recruitee\.com", re.I)),
    ("personio", re.compile(r"([A-Za-z0-9_-]+)\.jobs\.personio\.(?:de|com)", re.I)),
    ("teamtailor", re.compile(r"([A-Za-z0-9_-]+)\.teamtailor\.com", re.I)),
    ("bamboohr", re.compile(r"([A-Za-z0-9_-]+)\.bamboohr\.com/careers", re.I)),
    ("breezy", re.compile(r"([A-Za-z0-9_-]+)\.breezy\.hr", re.I)),
    ("pinpoint", re.compile(r"([A-Za-z0-9_-]+)\.pinpointhq\.com", re.I)),
    ("rippling", re.compile(r"ats\.rippling\.com/([A-Za-z0-9_.-]+)", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/([A-Za-z0-9_.-]+)", re.I)),
)


def detect_ats_from_url_or_html(text: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    bad_slugs = {"embed", "assets", "v1", "jobs", "static", "api", "www", "apply"}
    for ats, pat in _CAREERS_ATS_PATTERNS:
        for m in pat.finditer(text or ""):
            slug = m.group(1).strip("/")
            if not slug or slug.lower() in bad_slugs:
                continue
            key = (ats, slug.lower())
            if key not in seen:
                seen.add(key)
                found.append({"ats": ats, "slug": slug})
    # Also check Workday URLs
    for m in re.finditer(r"https?://([A-Za-z0-9_-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)", text or "", re.I):
        spec = f"{m.group(1)}:{m.group(2)}:{m.group(3)}"
        key = ("workday", spec.lower())
        if key not in seen:
            seen.add(key)
            found.append({"ats": "workday", "slug": spec})
    return found


def resolve_company_ats(target: str, timeout: float = 10.0) -> dict[str, Any]:
    """Resolve a careers URL or company slug to active public ATS board handle(s)."""
    t = target.strip()
    if t.startswith("http://") or t.startswith("https://"):
        direct = detect_ats_from_url_or_html(t)
        if direct:
            return {"input": t, "resolved": direct, "method": "url_pattern"}
        try:
            st, final_url, body = http_fetch(t, timeout=timeout)
            matches = detect_ats_from_url_or_html(final_url + "\n" + body[:200000])
            return {"input": t, "status": st, "final_url": final_url, "resolved": matches, "method": "careers_html"}
        except Exception as exc:
            return {"input": t, "resolved": [], "error": str(exc)}

    slug = re.sub(r"[^a-z0-9-]+", "", t.lower())
    probes: list[tuple[str, str]] = [
        ("greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"),
        ("ashby", f"https://api.ashbyhq.com/posting-api/job-board/{slug}"),
        ("lever", f"https://api.lever.co/v0/postings/{slug}?mode=json"),
        ("smartrecruiters", f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1"),
        ("recruitee", f"https://{slug}.recruitee.com/api/offers/"),
        ("bamboohr", f"https://{slug}.bamboohr.com/careers/list"),
        ("breezy", f"https://{slug}.breezy.hr/json"),
        ("pinpoint", f"https://{slug}.pinpointhq.com/postings.json"),
        ("rippling", f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs"),
        ("workable", f"https://apply.workable.com/api/v1/widget/accounts/{slug}"),
    ]
    hits: list[dict[str, Any]] = []
    for ats, url in probes:
        try:
            st, _, raw = http_fetch(url, timeout=timeout, provider=ats)
            if st != 200:
                continue
            data = json.loads(raw)
            # Guard SmartRecruiters 200 OK + empty content[] for unknown slugs!
            if ats == "smartrecruiters" and int(data.get("totalFound") or 0) == 0:
                continue
            if ats == "greenhouse" and not isinstance(data.get("jobs"), list):
                continue
            if ats == "ashby" and not isinstance(data.get("jobs"), list):
                continue
            if ats == "lever" and (not isinstance(data, list) or len(data) == 0):
                continue
            if ats == "recruitee" and not isinstance(data.get("offers"), list):
                continue
            if ats == "bamboohr" and not isinstance(data.get("result"), list):
                continue
            if ats == "breezy" and not isinstance(data, list):
                continue
            if ats == "pinpoint" and not isinstance(data.get("data"), list):
                continue
            if ats == "workable" and not isinstance(data.get("jobs"), list):
                continue
            count = (
                len(data) if isinstance(data, list)
                else int(data.get("totalFound", 0)) if ats == "smartrecruiters"
                else len(data.get("jobs") or data.get("offers") or data.get("result") or data.get("data") or data.get("items") or [])
            )
            if count > 0:
                hits.append({"ats": ats, "slug": slug, "open_jobs": count, "target": f"{ats}:{slug}"})
        except Exception:
            continue
    return {"input": t, "resolved": hits, "method": "slug_probe"}


# ---------------------------------------------------------------------------
# Dispatch, Filtering, Consolidation, and Cross-Run Seen-Store Diffing
# ---------------------------------------------------------------------------


def dispatch_board(ats: str, slug: str, timeout: float = 15.0) -> tuple[str, list[dict[str, Any]], str | None]:
    k = ats.lower().strip()
    if k in ("gh", "greenhouse"):
        return query_greenhouse(slug, timeout=timeout, eu=False)
    if k in ("gh_eu", "greenhouse_eu"):
        return query_greenhouse(slug, timeout=timeout, eu=True)
    if k == "ashby":
        return query_ashby(slug, timeout=timeout)
    if k == "lever":
        return query_lever(slug, timeout=timeout, eu=False)
    if k == "lever_eu":
        return query_lever(slug, timeout=timeout, eu=True)
    if k == "smartrecruiters":
        return query_smartrecruiters(slug, timeout=timeout)
    if k == "recruitee":
        return query_recruitee(slug, timeout=timeout)
    if k == "workday":
        return query_workday(slug, timeout=timeout)
    if k == "personio":
        return query_personio(slug, timeout=timeout)
    if k == "teamtailor":
        return query_teamtailor(slug, timeout=timeout)
    if k == "bamboohr":
        return query_bamboohr(slug, timeout=timeout)
    if k == "breezy":
        return query_breezy(slug, timeout=timeout)
    if k == "pinpoint":
        return query_pinpoint(slug, timeout=timeout)
    if k == "rippling":
        return query_rippling(slug, timeout=timeout)
    if k == "workable":
        return query_workable(slug, timeout=timeout)
    if k == "hn":
        return query_hn_whoishiring(timeout=timeout)
    if k == "remoteok":
        return query_remoteok(timeout=timeout)
    if k == "remotive":
        return query_remotive(timeout=timeout)
    if k == "arbeitnow":
        return query_arbeitnow(timeout=timeout)
    if k == "himalayas":
        return query_himalayas(timeout=timeout)
    return f"{k}:{slug}", [], f"Unsupported ATS/feed provider: {ats}"


def matches_filters(
    job: dict[str, Any],
    locations: list[str],
    keywords: list[str],
    exclude_titles: list[str],
    exclude_companies: list[str],
    max_age_days: int | None = None,
    work_mode: str = "",
) -> bool:
    slug_l = normalize_text(job.get("slug", ""))
    comp_l = normalize_text(job.get("company", ""))
    title = job.get("title", "")
    loc_l = normalize_text(job.get("location", ""))
    wp_l = normalize_text(job.get("workplace_type", ""))

    if exclude_companies and any(c in slug_l or c in comp_l for c in exclude_companies):
        return False
    if locations and not any(loc in loc_l or loc in wp_l for loc in locations):
        return False
    if keywords and not any(contains_term(title, kw) for kw in keywords):
        return False
    if exclude_titles and any(contains_term(title, bad) for bad in exclude_titles):
        return False
    if max_age_days is not None and job.get("age_days") is not None:
        if int(job["age_days"]) > max_age_days:
            return False
    if work_mode:
        wm = work_mode.lower()
        combined = f"{loc_l} {wp_l}"
        if wm == "remote" and "remote" not in combined:
            return False
        if wm == "onsite" and ("remote" in wp_l and "hybrid" not in wp_l and "on-site" not in wp_l and "onsite" not in wp_l):
            return False
        if wm == "hybrid" and "hybrid" not in combined:
            return False
    return True


def consolidate_reposts(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse identical (company, normalized title) posted across multiple cities into one record."""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for job in jobs:
        key = (
            normalize_text(job.get("company") or job.get("slug") or ""),
            re.sub(r"[^a-z0-9+#]+", " ", normalize_text(job.get("title") or "")).strip(),
        )
        if key not in grouped:
            copy = dict(job)
            copy["consolidated_locations"] = [job["location"]] if job.get("location") else []
            copy["repost_count"] = 1
            grouped[key] = copy
        else:
            existing = grouped[key]
            existing["repost_count"] = int(existing.get("repost_count", 1)) + 1
            loc = job.get("location") or ""
            if loc and loc not in existing["consolidated_locations"]:
                existing["consolidated_locations"].append(loc)
                existing["location"] = " / ".join(existing["consolidated_locations"][:6])
    return list(grouped.values())


def apply_seen_diff(
    jobs: list[dict[str, Any]],
    seen_path: Path,
    only_new: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compare current jobs against persistent seen_jobs.json and update atomically."""
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    prev: dict[str, dict[str, Any]] = {}
    if seen_path.is_file():
        try:
            loaded = json.loads(seen_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("jobs"), dict):
                prev = loaded["jobs"]
        except Exception:
            prev = {}

    current_keys: set[str] = set()
    new_count = 0
    changed_count = 0
    next_store = dict(prev)

    for job in jobs:
        jk = job["job_key"]
        current_keys.add(jk)
        sig = hashlib.sha1(
            f"{job.get('title','')}|{job.get('location','')}|{job.get('compensation','')}".encode("utf-8")
        ).hexdigest()[:12]
        if jk not in prev:
            job["diff_status"] = "new"
            new_count += 1
            next_store[jk] = {
                "first_seen": now_iso,
                "last_seen": now_iso,
                "sig": sig,
                "title": job.get("title", ""),
                "company": job.get("company", ""),
                "url": job.get("url", ""),
            }
        else:
            old = prev[jk]
            if old.get("sig") != sig:
                job["diff_status"] = "changed"
                changed_count += 1
            else:
                job["diff_status"] = "seen"
            updated = dict(old)
            updated["last_seen"] = now_iso
            updated["sig"] = sig
            next_store[jk] = updated

    removed = [
        {"job_key": k, **{f: v.get(f, "") for f in ("company", "title", "url")}}
        for k, v in prev.items()
        if k not in current_keys
    ]

    seen_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = seen_path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"updated_at": now_iso, "jobs": next_store}, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, seen_path)

    diff_summary = {
        "new": new_count,
        "changed": changed_count,
        "seen": len(jobs) - new_count - changed_count,
        "removed": len(removed),
        "removed_sample": removed[:20],
    }
    if only_new:
        jobs = [j for j in jobs if j.get("diff_status") in ("new", "changed")]
    return jobs, diff_summary


def load_watchlist(path: Path) -> list[tuple[str, str]]:
    """Load ats:slug targets from JSON list, JSON {targets/watchlist}, or plain text/CSV."""
    raw = path.read_text(encoding="utf-8").strip()
    targets: list[tuple[str, str]] = []
    if not raw:
        return targets
    if raw.startswith("[") or raw.startswith("{"):
        obj = json.loads(raw)
        items = obj if isinstance(obj, list) else (obj.get("targets") or obj.get("watchlist") or [])
        for it in items:
            if isinstance(it, str) and ":" in it:
                ats, slug = it.split(":", 1)
                targets.append((ats.strip(), slug.strip()))
            elif isinstance(it, dict) and it.get("ats") and it.get("slug"):
                targets.append((str(it["ats"]).strip(), str(it["slug"]).strip()))
        return targets
    for ln in raw.splitlines():
        clean = ln.split("#", 1)[0].strip()
        if not clean or clean.lower().startswith("ats,slug"):
            continue
        if ":" in clean and not clean.startswith("http"):
            ats, slug = clean.split(":", 1)
            targets.append((ats.strip(), slug.strip()))
        elif "," in clean:
            parts = [p.strip() for p in clean.split(",")]
            if len(parts) >= 2:
                targets.append((parts[0], parts[1]))
    return targets


def format_table(jobs: list[dict[str, Any]]) -> str:
    if not jobs:
        return "(no matching jobs)"
    header = f"{'ATS':<15} {'Company':<20} {'Posted':<10} {'Title':<42} {'Location':<26} URL"
    lines = [header, "-" * len(header)]
    for j in jobs:
        lines.append(
            f"{j.get('ats',''):<15} {j.get('company','')[:19]:<20} "
            f"{(j.get('posted_at') or '-'):<10} {j.get('title','')[:41]:<42} "
            f"{j.get('location','')[:25]:<26} {j.get('url','')}"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch filtered jobs from 13 public ATS APIs + zero-key feeds without browser tabs."
    )
    # Backward-compatible v1.1 flags
    parser.add_argument("--greenhouse", nargs="*", default=[], help="Greenhouse US board slugs.")
    parser.add_argument("--greenhouse-eu", nargs="*", default=[], help="Greenhouse EU board slugs.")
    parser.add_argument("--ashby", nargs="*", default=[], help="Ashby board slugs.")
    parser.add_argument("--lever", nargs="*", default=[], help="Lever US/auto-EU board slugs.")
    parser.add_argument("--lever-eu", nargs="*", default=[], help="Lever EU board slugs.")
    parser.add_argument("--smartrecruiters", nargs="*", default=[], help="SmartRecruiters company slugs.")
    parser.add_argument("--recruitee", nargs="*", default=[], help="Recruitee subdomain slugs.")
    parser.add_argument("--workday", nargs="*", default=[], help="Workday specs 'tenant:wdN:site' or career URLs.")
    parser.add_argument("--personio", nargs="*", default=[], help="Personio subdomain slugs.")
    parser.add_argument("--teamtailor", nargs="*", default=[], help="Teamtailor subdomain slugs.")
    parser.add_argument("--bamboohr", nargs="*", default=[], help="BambooHR subdomain slugs.")
    parser.add_argument("--breezy", nargs="*", default=[], help="BreezyHR subdomain slugs.")
    parser.add_argument("--pinpoint", nargs="*", default=[], help="Pinpoint subdomain slugs.")
    parser.add_argument("--rippling", nargs="*", default=[], help="Rippling board slugs.")
    parser.add_argument("--workable", nargs="*", default=[], help="Workable slugs (read-only discovery; manual browser apply).")
    parser.add_argument(
        "--targets", nargs="*", default=[],
        help="Unified 'ats:slug' targets (e.g., greenhouse:stripe lever:figma workday:nvidia:wd5:NVIDIAExternalCareerSite).",
    )
    parser.add_argument(
        "--feeds", nargs="*", choices=SUPPORTED_FEEDS, default=[],
        help="Zero-key public feeds (hn, remoteok, remotive, arbeitnow, himalayas).",
    )
    parser.add_argument("--watchlist", help="Path to JSON/CSV/TXT watchlist of ats:slug entries.")
    parser.add_argument("--resolve", nargs="*", default=[], help="Auto-detect ATS boards from company slugs or careers URLs.")

    # Filters & post-processing
    parser.add_argument("--locations", nargs="*", default=[], help="Case-insensitive location substrings.")
    parser.add_argument("--keywords", nargs="*", default=[], help="Boundary-aware title keywords (supports C++, C#, AI, ML).")
    parser.add_argument("--exclude-titles", nargs="*", default=[], help="Excluded title terms.")
    parser.add_argument("--exclude-companies", nargs="*", default=[], help="Excluded company/slug substrings.")
    parser.add_argument("--max-age-days", type=int, default=None, help="Drop postings older than N days (when posted_at is known).")
    parser.add_argument("--work-mode", choices=("", "remote", "hybrid", "onsite"), default="", help="Optional workplace filter.")
    parser.add_argument("--consolidate-reposts", action="store_true", help="Collapse multi-city duplicate postings per company+title.")
    parser.add_argument("--seen-store", help="Path to seen_jobs.json for cross-run NEW/REMOVED/CHANGED diffing.")
    parser.add_argument("--only-new", action="store_true", help="With --seen-store, emit only NEW or CHANGED postings.")
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on emitted jobs (0 = unlimited).")
    parser.add_argument("--format", choices=("json", "jsonl", "table"), default="json", help="Output format.")
    parser.add_argument("--timeout", type=float, default=15.0, help="HTTP timeout in seconds (default: 15).")
    parser.add_argument("--max-workers", type=int, default=6, help="Concurrent HTTP workers (default: 6).")
    args = parser.parse_args()

    if args.resolve:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.max_workers)) as pool:
            resolved = list(pool.map(lambda t: resolve_company_ats(t, timeout=args.timeout), args.resolve))
        print(json.dumps({"resolved_count": sum(len(r.get("resolved", [])) for r in resolved), "results": resolved}, indent=2, ensure_ascii=False))
        return

    tasks: list[tuple[str, str]] = []
    for ats_name, attr in (
        ("greenhouse", "greenhouse"),
        ("greenhouse_eu", "greenhouse_eu"),
        ("ashby", "ashby"),
        ("lever", "lever"),
        ("lever_eu", "lever_eu"),
        ("smartrecruiters", "smartrecruiters"),
        ("recruitee", "recruitee"),
        ("workday", "workday"),
        ("personio", "personio"),
        ("teamtailor", "teamtailor"),
        ("bamboohr", "bamboohr"),
        ("breezy", "breezy"),
        ("pinpoint", "pinpoint"),
        ("rippling", "rippling"),
        ("workable", "workable"),
    ):
        for slug in getattr(args, attr):
            tasks.append((ats_name, slug))
    for t in args.targets:
        if ":" not in t:
            print(f"ERROR: --targets entries must use 'ats:slug' syntax, got {t!r}", file=sys.stderr)
            sys.exit(2)
        ats, slug = t.split(":", 1)
        tasks.append((ats.strip(), slug.strip()))
    for feed in args.feeds:
        tasks.append((feed, feed))
    if args.watchlist:
        tasks.extend(load_watchlist(Path(args.watchlist).expanduser()))

    # Deduplicate task list preserving order
    tasks = list(dict.fromkeys(tasks))

    locations = [normalize_text(x) for x in args.locations]
    keywords = list(args.keywords)
    exclude_titles = list(args.exclude_titles)
    exclude_companies = [normalize_text(x) for x in args.exclude_companies]

    matched: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    seen_urls: set[str] = set()

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.max_workers)) as pool:
        futures = [pool.submit(dispatch_board, ats, slug, args.timeout) for ats, slug in tasks]
        for fut in concurrent.futures.as_completed(futures):
            board_id, jobs, err = fut.result()
            if err:
                errors[board_id] = err
                continue
            for job in jobs:
                if not matches_filters(
                    job, locations, keywords, exclude_titles, exclude_companies,
                    max_age_days=args.max_age_days, work_mode=args.work_mode,
                ):
                    continue
                dedup_k = job.get("url") or job["job_key"]
                if dedup_k in seen_urls:
                    continue
                seen_urls.add(dedup_k)
                matched.append(job)

    if args.consolidate_reposts:
        matched = consolidate_reposts(matched)

    matched.sort(key=lambda j: (j.get("age_days") if j.get("age_days") is not None else 99999, j["ats"], j["slug"], j["title"]))

    diff_summary: dict[str, Any] | None = None
    if args.seen_store:
        matched, diff_summary = apply_seen_diff(matched, Path(args.seen_store).expanduser(), only_new=args.only_new)

    if args.limit and args.limit > 0:
        matched = matched[: args.limit]

    if args.format == "jsonl":
        for j in matched:
            print(json.dumps(j, ensure_ascii=False))
        return
    if args.format == "table":
        print(format_table(matched))
        if errors:
            print(f"\nErrors ({len(errors)}): {json.dumps(errors, ensure_ascii=False)}", file=sys.stderr)
        return

    out: dict[str, Any] = {"count": len(matched), "jobs": matched, "errors": errors}
    if diff_summary is not None:
        out["diff"] = diff_summary
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
