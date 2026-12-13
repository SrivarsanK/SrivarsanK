"""Auto-sync live GitHub stats, project metrics, and self-hosted SVG cards for SrivarsanK/SrivarsanK."""

from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

USERNAME = "SrivarsanK"
GLIDE_REPO = "Glide"
GLIDE_NPM_PACKAGE = "@srivarsank/glide"
BOT_REPO = "discordbot"

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
README_PATH = ROOT / "README.md"
METRICS_JSON_PATH = ASSETS_DIR / "metrics.json"


def http_json(url: str, *, headers: dict[str, str] | None = None, payload: dict | None = None) -> dict:
    req_headers = {"User-Agent": f"{USERNAME}-profile-sync"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gql(token: str, query: str, variables: dict | None = None) -> dict:
    res = http_json(
        "https://api.github.com/graphql",
        headers={"Authorization": f"Bearer {token}"},
        payload={"query": query, "variables": variables or {}},
    )
    if "errors" in res:
        raise RuntimeError(f"GitHub GraphQL error: {res['errors']}")
    return res["data"]


def fetch_npm_metrics(package: str) -> tuple[str, int]:
    encoded = urllib.parse.quote(package, safe="")
    latest = http_json(f"https://registry.npmjs.org/{encoded}/latest")
    version = str(latest["version"]).strip()

    today = datetime.now(timezone.utc).date().isoformat()
    dl = http_json(f"https://api.npmjs.org/downloads/range/2025-01-01:{today}/{encoded}")
    total_downloads = sum(int(row.get("downloads", 0)) for row in dl.get("downloads", []))
    return version, total_downloads


def fetch_all_repos(token: str) -> list[dict]:
    repos: list[dict] = []
    cursor: str | None = None
    query = """
    query($login: String!, $cursor: String) {
      user(login: $login) {
        repositories(first: 100, after: $cursor, ownerAffiliations: OWNER, privacy: PUBLIC) {
          pageInfo { hasNextPage endCursor }
          nodes {
            name
            isFork
            stargazerCount
            languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
              edges {
                size
                node { name color }
              }
            }
          }
        }
      }
    }
    """
    while True:
        data = gql(token, query, {"login": USERNAME, "cursor": cursor})
        conn = data["user"]["repositories"]
        repos.extend(conn["nodes"])
        if not conn["pageInfo"]["hasNextPage"]:
            break
        cursor = conn["pageInfo"]["endCursor"]
    return repos


def fetch_github_metrics(token: str) -> dict:
    meta_query = """
    query($login: String!) {
      user(login: $login) {
        createdAt
        followers { totalCount }
        pullRequests { totalCount }
        issues { totalCount }
        contributionsCollection {
          contributionYears
        }
      }
      glide: repository(owner: $login, name: "Glide") { stargazerCount }
      bot: repository(owner: $login, name: "discordbot") { stargazerCount }
    }
    """
    meta = gql(token, meta_query, {"login": USERNAME})
    user = meta["user"]
    years = sorted(user["contributionsCollection"]["contributionYears"])
    created_date = date.fromisoformat(user["createdAt"][:10])

    cal_query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """
    days: dict[str, int] = {}
    for year in years:
        res = gql(
            token,
            cal_query,
            {
                "login": USERNAME,
                "from": f"{year}-01-01T00:00:00Z",
                "to": f"{year}-12-31T23:59:59Z",
            },
        )
        cal = res["data"] if "data" in res else res
        weeks = cal["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        for week in weeks:
            for day in week["contributionDays"]:
                days[day["date"]] = int(day["contributionCount"])

    today_utc = datetime.now(timezone.utc).date()
    valid_dates = sorted(d for d in days if date.fromisoformat(d) <= today_utc)
    total_contributions = sum(days[d] for d in valid_dates)

    # Longest streak across all contribution history
    best_len = 0
    best_start: str | None = None
    best_end: str | None = None
    cur_len = 0
    cur_start: str | None = None
    for dt in valid_dates:
        if days[dt] > 0:
            if cur_len == 0:
                cur_start = dt
            cur_len += 1
            if cur_len >= best_len:
                best_len = cur_len
                best_start = cur_start
                best_end = dt
        else:
            cur_len = 0

    # Current streak ending today or yesterday (UTC) so timezone boundary does not reset an active streak
    cur_streak = 0
    cur_streak_start: str | None = None
    cur_streak_end: str | None = None
    anchor = today_utc
    if days.get(anchor.isoformat(), 0) == 0 and days.get((anchor - timedelta(days=1)).isoformat(), 0) > 0:
        anchor = anchor - timedelta(days=1)
    if days.get(anchor.isoformat(), 0) > 0:
        cur_streak_end = anchor.isoformat()
        walk = anchor
        while days.get(walk.isoformat(), 0) > 0:
            cur_streak += 1
            cur_streak_start = walk.isoformat()
            walk -= timedelta(days=1)

    repos = fetch_all_repos(token)
    all_stars = sum(int(r["stargazerCount"]) for r in repos)
    own_stars = sum(int(r["stargazerCount"]) for r in repos if not r["isFork"])
    public_repos = len(repos)

    lang_totals: dict[str, tuple[int, str]] = {}
    for repo in repos:
        if repo["isFork"]:
            continue
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            color = edge["node"]["color"] or "#38BDF8"
            prev_size = lang_totals[name][0] if name in lang_totals else 0
            lang_totals[name] = (prev_size + int(edge["size"]), color)

    top_langs_raw = sorted(lang_totals.items(), key=lambda kv: kv[1][0], reverse=True)[:5]
    top_total_bytes = sum(v[0] for _, v in top_langs_raw) or 1
    top_langs = [
        {
            "name": name,
            "pct": round(size * 100.0 / top_total_bytes, 1),
            "color": color,
        }
        for name, (size, color) in top_langs_raw
    ]

    glide_stars = int(meta["glide"]["stargazerCount"])
    bot_stars = int(meta["bot"]["stargazerCount"])

    return {
        "createdDate": created_date.isoformat(),
        "followers": int(user["followers"]["totalCount"]),
        "publicRepos": public_repos,
        "totalStars": all_stars,
        "ownStars": own_stars,
        "glideStars": glide_stars,
        "botStars": bot_stars,
        "totalPrs": int(user["pullRequests"]["totalCount"]),
        "totalIssues": int(user["issues"]["totalCount"]),
        "totalContributions": total_contributions,
        "currentStreak": cur_streak,
        "currentStreakStart": cur_streak_start,
        "currentStreakEnd": cur_streak_end,
        "longestStreak": best_len,
        "longestStreakStart": best_start,
        "longestStreakEnd": best_end,
        "topLanguages": top_langs,
    }


def fmt_short_date(iso: str | None, *, include_year: bool = False) -> str:
    if not iso:
        return "None"
    d = date.fromisoformat(iso)
    if include_year:
        return f"{d.strftime('%b')} {d.day}, {d.year}"
    return f"{d.strftime('%b')} {d.day}"


def fmt_range(start_iso: str | None, end_iso: str | None) -> str:
    if not start_iso or not end_iso:
        return "No active streak"
    if start_iso == end_iso:
        return fmt_short_date(start_iso)
    s = date.fromisoformat(start_iso)
    e = date.fromisoformat(end_iso)
    include_yr = s.year != e.year
    return f"{fmt_short_date(start_iso, include_year=include_yr)} - {fmt_short_date(end_iso, include_year=include_yr)}"


def compute_rank(metrics: dict) -> tuple[str, float]:
    score = (
        min(metrics["totalStars"] / 500.0, 1.5) * 35
        + min(metrics["totalContributions"] / 4000.0, 1.5) * 35
        + min(metrics["totalPrs"] / 400.0, 1.5) * 20
        + min(metrics["followers"] / 100.0, 1.0) * 10
    )
    pct = max(0.25, min(0.96, score / 100.0))
    if score >= 95:
        return "S", pct
    if score >= 82:
        return "A+", pct
    if score >= 68:
        return "A", pct
    return "B+", pct


def esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_streak_svg(m: dict) -> str:
    total_str = f"{m['totalContributions']:,}"
    since_str = f"{fmt_short_date(m['createdDate'], include_year=True)} - Present"
    cur_str = f"{m['currentStreak']:,}"
    cur_range = fmt_range(m["currentStreakStart"], m["currentStreakEnd"])
    best_str = f"{m['longestStreak']:,}"
    best_range = fmt_range(m["longestStreakStart"], m["longestStreakEnd"])

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="495" height="195" viewBox="0 0 495 195" fill="none" role="img" aria-label="GitHub Contribution Streak for {USERNAME}">
  <title>GitHub Contribution Streak: {total_str} total, {cur_str} day current streak, {best_str} day longest streak</title>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="495" y2="195" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#0D253F"/>
      <stop offset="100%" stop-color="#081729"/>
    </linearGradient>
    <linearGradient id="ring" x1="207" y1="32" x2="288" y2="113" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FF7A45"/>
      <stop offset="100%" stop-color="#FF5722"/>
    </linearGradient>
    <style>
      .num {{ font: 700 28px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; font-variant-numeric: tabular-nums; }}
      .lbl {{ font: 600 13px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; }}
      .sub {{ font: 500 11.5px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; }}
    </style>
  </defs>

  <rect x="0.75" y="0.75" width="493.5" height="193.5" rx="10" fill="url(#bg)" stroke="#1E3A5F" stroke-width="1.5"/>

  <line x1="165" y1="28" x2="165" y2="167" stroke="#1E3A5F" stroke-width="1.25"/>
  <line x1="330" y1="28" x2="330" y2="167" stroke="#1E3A5F" stroke-width="1.25"/>

  <!-- Left: Total Contributions -->
  <text x="82.5" y="84" text-anchor="middle" fill="#38BDF8" class="num">{esc(total_str)}</text>
  <text x="82.5" y="114" text-anchor="middle" fill="#F8FAFC" class="lbl">Total Contributions</text>
  <text x="82.5" y="138" text-anchor="middle" fill="#94A3B8" class="sub">{esc(since_str)}</text>

  <!-- Center: Current Streak -->
  <circle cx="247.5" cy="73" r="39" stroke="#1E3A5F" stroke-width="4.5" fill="none"/>
  <circle cx="247.5" cy="73" r="39" stroke="url(#ring)" stroke-width="4.5" stroke-linecap="round" stroke-dasharray="216 34" transform="rotate(-70 247.5 73)" fill="none"/>
  <circle cx="247.5" cy="34" r="12" fill="#0B1F35"/>
  <path d="M247.5 24.5C249.6 28.2 253.5 30.8 253.5 35.1C253.5 38.6 250.8 41.2 247.5 41.2C244.2 41.2 241.5 38.6 241.5 35.1C241.5 33.2 242.4 31.3 243.6 29.8C243.8 31.4 244.7 32.3 245.7 32.3C244.8 29.6 245.8 26.6 247.5 24.5Z" fill="#FF5722"/>
  <text x="247.5" y="83" text-anchor="middle" fill="#F8FAFC" class="num">{esc(cur_str)}</text>
  <text x="247.5" y="136" text-anchor="middle" fill="#FF7043" class="lbl">Current Streak</text>
  <text x="247.5" y="158" text-anchor="middle" fill="#94A3B8" class="sub">{esc(cur_range)}</text>

  <!-- Right: Longest Streak -->
  <text x="412.5" y="84" text-anchor="middle" fill="#38BDF8" class="num">{esc(best_str)}</text>
  <text x="412.5" y="114" text-anchor="middle" fill="#F8FAFC" class="lbl">Longest Streak</text>
  <text x="412.5" y="138" text-anchor="middle" fill="#94A3B8" class="sub">{esc(best_range)}</text>
</svg>
"""


def render_stats_svg(m: dict) -> str:
    rank, pct = compute_rank(m)
    circumference = 2 * math.pi * 38
    dash = round(circumference * pct, 1)
    gap = round(circumference - dash, 1)

    rows = [
        ("Total Stars Earned", f"{m['totalStars']:,}", "M8 1.5l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.2 4.2 13.3l.7-4.3-3.1-3 4.3-.6z"),
        ("Total Contributions", f"{m['totalContributions']:,}", "M8 2a6 6 0 100 12A6 6 0 008 2zm.7 3v3.3l2.3 1.4-.7 1.1-3-1.8V5h1.4z"),
        ("Total Pull Requests", f"{m['totalPrs']:,}", "M4.5 3.5a1.5 1.5 0 100 3 1.5 1.5 0 000-3zm0 9a1.5 1.5 0 100 3 1.5 1.5 0 000-3zm7-9a1.5 1.5 0 100 3 1.5 1.5 0 000-3zM4.5 6.5v6M11.5 6.5v2.2c0 1.4-1.1 2.5-2.5 2.5H6"),
        ("Public Repositories", f"{m['publicRepos']:,}", "M3 2.5h10a1 1 0 011 1v9a1 1 0 01-1 1H3a1 1 0 01-1-1v-9a1 1 0 011-1zm0 3h10M5.5 8h5"),
        ("GitHub Followers", f"{m['followers']:,}", "M6 7.5a2.3 2.3 0 100-4.6 2.3 2.3 0 000 4.6zm4.6.5a1.8 1.8 0 100-3.6 1.8 1.8 0 000 3.6zM2 13c0-2 1.8-3.3 4-3.3s4 1.3 4 3.3m.5-2.8c1.7.2 3.2 1.2 3.2 2.8"),
    ]

    row_svg = []
    y0 = 60
    for idx, (label, val, icon_path) in enumerate(rows):
        y = y0 + idx * 26
        is_stroke = idx >= 2
        icon_el = (
            f'<path d="{icon_path}" transform="translate(24 {y - 12})" stroke="#38BDF8" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            if is_stroke
            else f'<path d="{icon_path}" transform="translate(24 {y - 12})" fill="#38BDF8"/>'
        )
        row_svg.append(
            f'  {icon_el}\n'
            f'  <text x="48" y="{y}" fill="#CBD5E1" class="lbl">{esc(label)}</text>\n'
            f'  <text x="316" y="{y}" text-anchor="end" fill="#F8FAFC" class="val">{esc(val)}</text>'
        )

    rows_joined = "\n".join(row_svg)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="467" height="195" viewBox="0 0 467 195" fill="none" role="img" aria-label="GitHub Stats for {USERNAME}">
  <title>GitHub Stats: {m['totalStars']} stars, {m['totalContributions']} contributions, {m['totalPrs']} PRs</title>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="467" y2="195" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#0D253F"/>
      <stop offset="100%" stop-color="#081729"/>
    </linearGradient>
    <linearGradient id="arc" x1="358" y1="62" x2="434" y2="138" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#38BDF8"/>
      <stop offset="100%" stop-color="#FF5722"/>
    </linearGradient>
    <style>
      .hdr {{ font: 700 16px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; letter-spacing: 0.01em; }}
      .lbl {{ font: 600 13px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; }}
      .val {{ font: 700 13.5px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; font-variant-numeric: tabular-nums; }}
      .rnk {{ font: 800 24px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; }}
      .sub {{ font: 600 10.5px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; letter-spacing: 0.06em; }}
    </style>
  </defs>

  <rect x="0.75" y="0.75" width="465.5" height="193.5" rx="10" fill="url(#bg)" stroke="#1E3A5F" stroke-width="1.5"/>
  <text x="24" y="33" fill="#38BDF8" class="hdr">{USERNAME} · GitHub Stats</text>

{rows_joined}

  <!-- Right Rank Gauge -->
  <circle cx="396" cy="102" r="38" stroke="#1E3A5F" stroke-width="6" fill="none"/>
  <circle cx="396" cy="102" r="38" stroke="url(#arc)" stroke-width="6" stroke-linecap="round" stroke-dasharray="{dash} {gap}" transform="rotate(-90 396 102)" fill="none"/>
  <text x="396" y="109" text-anchor="middle" fill="#F8FAFC" class="rnk">{esc(rank)}</text>
  <text x="396" y="160" text-anchor="middle" fill="#94A3B8" class="sub">LIVE SYNC</text>
</svg>
"""


def render_langs_svg(m: dict) -> str:
    langs = m["topLanguages"]
    radius = 42.0
    circumference = 2 * math.pi * radius
    cx, cy = 276, 108

    arcs = []
    legend = []
    offset = 0.0
    y0 = 62
    for idx, item in enumerate(langs):
        pct = float(item["pct"])
        seg = circumference * (pct / 100.0)
        color = item["color"] or "#38BDF8"
        name = item["name"]
        short_name = "Jupyter" if name == "Jupyter Notebook" else name

        if seg > 0.5:
            arcs.append(
                f'  <circle cx="{cx}" cy="{cy}" r="{radius:.0f}" fill="none" stroke="{color}" '
                f'stroke-width="15" stroke-dasharray="{seg:.2f} {circumference:.2f}" '
                f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})"/>'
            )
            offset += seg

        y = y0 + idx * 25
        legend.append(
            f'  <circle cx="28" cy="{y - 4}" r="4.5" fill="{color}"/>\n'
            f'  <text x="41" y="{y}" fill="#E2E8F0" class="lbl">{esc(short_name)}</text>\n'
            f'  <text x="196" y="{y}" text-anchor="end" fill="#94A3B8" class="val">{pct:.1f}%</text>'
        )

    arcs_joined = "\n".join(arcs)
    legend_joined = "\n".join(legend)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="350" height="195" viewBox="0 0 350 195" fill="none" role="img" aria-label="Top Languages for {USERNAME}">
  <title>Top Languages: {', '.join(f"{l['name']} {l['pct']}%" for l in langs)}</title>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="350" y2="195" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#0D253F"/>
      <stop offset="100%" stop-color="#081729"/>
    </linearGradient>
    <style>
      .hdr {{ font: 700 16px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; letter-spacing: 0.01em; }}
      .lbl {{ font: 600 12.5px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; }}
      .val {{ font: 600 12px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; font-variant-numeric: tabular-nums; }}
      .mid {{ font: 700 12px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; }}
      .sub {{ font: 600 9.5px 'Segoe UI', -apple-system, BlinkMacSystemFont, Ubuntu, sans-serif; letter-spacing: 0.06em; }}
    </style>
  </defs>

  <rect x="0.75" y="0.75" width="348.5" height="193.5" rx="10" fill="url(#bg)" stroke="#1E3A5F" stroke-width="1.5"/>
  <text x="24" y="33" fill="#38BDF8" class="hdr">Top Languages</text>

{legend_joined}

  <circle cx="{cx}" cy="{cy}" r="{radius:.0f}" fill="none" stroke="#1E3A5F" stroke-width="15"/>
{arcs_joined}
  <text x="{cx}" y="{cy - 1}" text-anchor="middle" fill="#F8FAFC" class="mid">TOP 5</text>
  <text x="{cx}" y="{cy + 13}" text-anchor="middle" fill="#94A3B8" class="sub">BY BYTES</text>
</svg>
"""


def replace_marker(text: str, key: str, replacement: str) -> str:
    pattern = re.compile(
        rf"(<!-- METRIC:{re.escape(key)}:START -->)(.*?)(<!-- METRIC:{re.escape(key)}:END -->)",
        re.DOTALL,
    )
    if not pattern.search(text):
        raise ValueError(f"Missing README marker for {key}")
    return pattern.sub(rf"\g<1>{replacement}\g<3>", text, count=1)


def update_readme(metrics: dict, npm_version: str, npm_downloads: int) -> None:
    readme = README_PATH.read_text(encoding="utf-8")
    glide_stars = f"{metrics['glideStars']:,}"
    glide_npm = f"{npm_downloads:,}"
    bot_stars = f"{metrics['botStars']:,}"
    ver_label = f"v{npm_version}"

    readme = replace_marker(
        readme,
        "GLIDE_INLINE",
        f"`{glide_stars}★`, `{glide_npm}+ npm`",
    )
    readme = replace_marker(
        readme,
        "GLIDE_BADGE",
        f'<img src="https://img.shields.io/badge/OPEN%20SOURCE-{urllib.parse.quote(glide_stars)}%20Stars%20%7C%20{urllib.parse.quote(ver_label)}-dc2626?style=flat-square" alt="Open Source"/>',
    )
    readme = replace_marker(
        readme,
        "GLIDE_NPM",
        f"npm ({glide_npm}+)",
    )
    readme = replace_marker(
        readme,
        "DSCBOT_BADGE",
        f'<img src="https://img.shields.io/badge/OPEN%20SOURCE-{urllib.parse.quote(bot_stars)}%20Stars%20%7C%20Production-4f46e5?style=flat-square" alt="Open Source Production Bot"/>',
    )

    README_PATH.write_text(readme, encoding="utf-8", newline="\n")


def main() -> None:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        raise SystemExit("Missing GITHUB_TOKEN environment variable.")

    metrics = fetch_github_metrics(token)
    npm_version, npm_downloads = fetch_npm_metrics(GLIDE_NPM_PACKAGE)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    (ASSETS_DIR / "github-streak.svg").write_text(render_streak_svg(metrics), encoding="utf-8", newline="\n")
    (ASSETS_DIR / "github-stats.svg").write_text(render_stats_svg(metrics), encoding="utf-8", newline="\n")
    (ASSETS_DIR / "top-langs.svg").write_text(render_langs_svg(metrics), encoding="utf-8", newline="\n")

    snapshot = {
        **metrics,
        "glideVersion": f"v{npm_version}",
        "glideNpmDownloads": npm_downloads,
    }
    METRICS_JSON_PATH.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8", newline="\n")
    update_readme(metrics, npm_version, npm_downloads)

    print(
        f"Synced {USERNAME}: {metrics['totalContributions']:,} contribs, "
        f"{metrics['currentStreak']}d streak, {metrics['totalStars']:,} stars, "
        f"Glide {metrics['glideStars']:,}★ / v{npm_version} / {npm_downloads:,}+ npm, "
        f"DSC Bot {metrics['botStars']:,}★."
    )


if __name__ == "__main__":
    main()
