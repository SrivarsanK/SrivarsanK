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


def glide_chrome(width: int, height: int, title: str, grid_id: str) -> str:
    title_x = width / 2
    title_half = len(title) * 3.7 + 14
    left_stripe_x = 28
    left_stripe_w = max(12, title_x - title_half - left_stripe_x)
    right_stripe_x = title_x + title_half
    right_stripe_end = width - 44
    right_stripe_w = max(12, right_stripe_end - right_stripe_x)

    stripes = []
    for sy in (9, 13, 17):
        stripes.append(f'  <rect x="{left_stripe_x:.1f}" y="{sy}" width="{left_stripe_w:.1f}" height="1" fill="#323644"/>')
        stripes.append(f'  <rect x="{right_stripe_x:.1f}" y="{sy}" width="{right_stripe_w:.1f}" height="1" fill="#323644"/>')
    stripes_svg = "\n".join(stripes)

    return f"""  <defs>
    <pattern id="{grid_id}" width="16" height="16" patternUnits="userSpaceOnUse">
      <path d="M 16 0 L 0 0 0 16" fill="none" stroke="#181B24" stroke-width="1"/>
    </pattern>
    <style>
      .g-bar {{ font: 700 10px 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; letter-spacing: 0.12em; }}
      .g-num {{ font: 700 26px 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }}
      .g-lbl {{ font: 600 11.5px 'Inter', 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif; }}
      .g-key {{ font: 600 10px 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; letter-spacing: 0.08em; }}
      .g-val {{ font: 700 13px 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }}
      .g-sub {{ font: 500 10.5px 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
      .g-rnk {{ font: 800 30px 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    </style>
  </defs>

  <!-- Carbon Obsidian Pixel OS Window Frame -->
  <rect x="0.75" y="0.75" width="{width - 1.5}" height="{height - 1.5}" rx="4" fill="#090A0E" stroke="#2D313E" stroke-width="1.5"/>
  <rect x="2" y="27" width="{width - 4}" height="{height - 29}" fill="url(#{grid_id})"/>

  <!-- Titlebar -->
  <path d="M 1.5 4 A 2.5 2.5 0 0 1 4 1.5 L {width - 4} 1.5 A 2.5 2.5 0 0 1 {width - 1.5} 4 L {width - 1.5} 26 L 1.5 26 Z" fill="#161820"/>
  <line x1="1.5" y1="26.5" x2="{width - 1.5}" y2="26.5" stroke="#2A2D38" stroke-width="1"/>
  <rect x="11" y="10" width="7" height="7" fill="#4ADE80"/>
{stripes_svg}
  <text x="{title_x:.1f}" y="17" text-anchor="middle" fill="#D4D8E2" class="g-bar">{esc(title)}</text>
  <rect x="{width - 36}" y="10" width="6" height="6" fill="#232632" stroke="#454A5C" stroke-width="1"/>
  <rect x="{width - 26}" y="10" width="6" height="6" fill="#232632" stroke="#454A5C" stroke-width="1"/>
  <rect x="{width - 16}" y="10" width="6" height="6" fill="#232632" stroke="#454A5C" stroke-width="1"/>"""


def selection_box(x: float, y: float, w: float, h: float, color: str = "#38BDF8") -> str:
    return (
        f'  <rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#0D1119" fill-opacity="0.88" stroke="{color}" stroke-width="1.25"/>\n'
        f'  <rect x="{x - 2.5}" y="{y - 2.5}" width="5" height="5" fill="#F5F6F8" stroke="{color}" stroke-width="1"/>\n'
        f'  <rect x="{x + w - 2.5}" y="{y - 2.5}" width="5" height="5" fill="#F5F6F8" stroke="{color}" stroke-width="1"/>\n'
        f'  <rect x="{x - 2.5}" y="{y + h - 2.5}" width="5" height="5" fill="#F5F6F8" stroke="{color}" stroke-width="1"/>\n'
        f'  <rect x="{x + w - 2.5}" y="{y + h - 2.5}" width="5" height="5" fill="#F5F6F8" stroke="{color}" stroke-width="1"/>'
    )


def render_streak_svg(m: dict) -> str:
    total_str = f"{m['totalContributions']:,}"
    since_str = f"{fmt_short_date(m['createdDate'], include_year=True)} - Present"
    cur_str = f"{m['currentStreak']:,}"
    cur_range = fmt_range(m["currentStreakStart"], m["currentStreakEnd"])
    best_str = f"{m['longestStreak']:,}"
    best_range = fmt_range(m["longestStreakStart"], m["longestStreakEnd"])

    chrome = glide_chrome(495, 195, f"STREAK · {USERNAME.upper()}", "grid-streak")
    sel = selection_box(177, 50, 141, 122, "#38BDF8")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="495" height="195" viewBox="0 0 495 195" fill="none" role="img" aria-label="GitHub Contribution Streak for {USERNAME}">
  <title>GitHub Contribution Streak: {total_str} total, {cur_str} day current streak, {best_str} day longest streak</title>
{chrome}

  <!-- Left: Total Contributions -->
  <text x="86" y="100" text-anchor="middle" fill="#F5F6F8" class="g-num">{esc(total_str)}</text>
  <text x="86" y="124" text-anchor="middle" fill="#A1A6B3" class="g-key">CONTRIBUTIONS</text>
  <text x="86" y="144" text-anchor="middle" fill="#6C7280" class="g-sub">{esc(since_str)}</text>

  <!-- Center: Active Glide Canvas Selection Frame for Current Streak -->
{sel}
  <rect x="177" y="33" width="84" height="13" fill="#38BDF8"/>
  <text x="219" y="42.5" text-anchor="middle" fill="#050507" class="g-bar" style="font-size:8.5px;letter-spacing:0.08em;">STREAK · LIVE</text>
  <!-- Crisp 8-bit pixel flame -->
  <g transform="translate(240 60)" shape-rendering="crispEdges">
    <rect x="6" y="0" width="3" height="3" fill="#F97316"/>
    <rect x="3" y="3" width="9" height="3" fill="#F97316"/>
    <rect x="0" y="6" width="15" height="6" fill="#F97316"/>
    <rect x="3" y="12" width="9" height="3" fill="#F97316"/>
    <rect x="6" y="6" width="3" height="6" fill="#FACC15"/>
    <rect x="3" y="9" width="9" height="3" fill="#FACC15"/>
  </g>
  <text x="247.5" y="114" text-anchor="middle" fill="#38BDF8" class="g-num" style="font-size:32px;">{esc(cur_str)}</text>
  <text x="247.5" y="136" text-anchor="middle" fill="#F5F6F8" class="g-key">CURRENT STREAK</text>
  <text x="247.5" y="156" text-anchor="middle" fill="#8E94A4" class="g-sub">{esc(cur_range)}</text>

  <!-- Right: Longest Streak -->
  <text x="409" y="100" text-anchor="middle" fill="#4ADE80" class="g-num">{esc(best_str)}</text>
  <text x="409" y="124" text-anchor="middle" fill="#A1A6B3" class="g-key">LONGEST STREAK</text>
  <text x="409" y="144" text-anchor="middle" fill="#6C7280" class="g-sub">{esc(best_range)}</text>
</svg>
"""


def render_stats_svg(m: dict) -> str:
    rank, pct = compute_rank(m)
    rows = [
        ("Total Stars Earned", f"{m['totalStars']:,}", "#FACC15"),
        ("Total Contributions", f"{m['totalContributions']:,}", "#4ADE80"),
        ("Total Pull Requests", f"{m['totalPrs']:,}", "#38BDF8"),
        ("Public Repositories", f"{m['publicRepos']:,}", "#A78BFA"),
        ("GitHub Followers", f"{m['followers']:,}", "#FB923C"),
    ]

    row_svg = []
    y0 = 56
    for idx, (label, val, dot_color) in enumerate(rows):
        y = y0 + idx * 27
        row_svg.append(
            f'  <rect x="20" y="{y - 9}" width="7" height="7" fill="{dot_color}" shape-rendering="crispEdges"/>\n'
            f'  <text x="36" y="{y - 1}" fill="#C4C9D4" class="g-lbl">{esc(label)}</text>\n'
            f'  <text x="312" y="{y - 1}" text-anchor="end" fill="#F5F6F8" class="g-val">{esc(val)}</text>'
        )
        if idx < len(rows) - 1:
            row_svg.append(f'  <line x1="20" y1="{y + 10}" x2="312" y2="{y + 10}" stroke="#1B1E28" stroke-width="1"/>')

    rows_joined = "\n".join(row_svg)
    chrome = glide_chrome(467, 195, f"STATS · {USERNAME.upper()}", "grid-stats")
    sel = selection_box(340, 56, 105, 96, "#38BDF8")
    bar_fill_w = max(12, round(81 * pct))

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="467" height="195" viewBox="0 0 467 195" fill="none" role="img" aria-label="GitHub Stats for {USERNAME}">
  <title>GitHub Stats: {m['totalStars']} stars, {m['totalContributions']} contributions, {m['totalPrs']} PRs</title>
{chrome}

{rows_joined}

  <!-- Right: Glide Canvas Selection Box for Rank -->
{sel}
  <rect x="340" y="39" width="60" height="13" fill="#38BDF8"/>
  <text x="370" y="48.5" text-anchor="middle" fill="#050507" class="g-bar" style="font-size:8.5px;letter-spacing:0.08em;">RANK · AST</text>
  <text x="392.5" y="106" text-anchor="middle" fill="#F5F6F8" class="g-rnk">{esc(rank)}</text>
  <rect x="352" y="122" width="81" height="5" fill="#1C202B"/>
  <rect x="352" y="122" width="{bar_fill_w}" height="5" fill="#4ADE80"/>
  <text x="392.5" y="143" text-anchor="middle" fill="#8E94A4" class="g-key" style="font-size:9px;">AUTO SYNC 6H</text>
  <rect x="358" y="164" width="6" height="6" fill="#4ADE80" shape-rendering="crispEdges"/>
  <text x="370" y="170" fill="#9AA0AE" class="g-key" style="font-size:9px;">VERIFIED</text>
</svg>
"""


def render_langs_svg(m: dict) -> str:
    langs = m["topLanguages"]
    radius = 40.0
    circumference = 2 * math.pi * radius
    cx, cy = 276, 112

    arcs = []
    legend = []
    offset = 0.0
    y0 = 58
    for idx, item in enumerate(langs):
        pct = float(item["pct"])
        seg = circumference * (pct / 100.0)
        color = item["color"] or "#38BDF8"
        name = item["name"]
        short_name = "Jupyter" if name == "Jupyter Notebook" else name

        if seg > 0.5:
            arcs.append(
                f'  <circle cx="{cx}" cy="{cy}" r="{radius:.0f}" fill="none" stroke="{color}" '
                f'stroke-width="14" stroke-dasharray="{seg:.2f} {circumference:.2f}" '
                f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})"/>'
            )
            offset += seg

        y = y0 + idx * 26
        legend.append(
            f'  <rect x="18" y="{y - 8}" width="7" height="7" fill="{color}" shape-rendering="crispEdges"/>\n'
            f'  <text x="33" y="{y - 1}" fill="#E4E7EE" class="g-lbl">{esc(short_name)}</text>\n'
            f'  <text x="196" y="{y - 1}" text-anchor="end" fill="#8E94A4" class="g-val" style="font-size:11.5px;">{pct:.1f}%</text>'
        )
        if idx < len(langs) - 1:
            legend.append(f'  <line x1="18" y1="{y + 9}" x2="196" y2="{y + 9}" stroke="#1B1E28" stroke-width="1"/>')

    arcs_joined = "\n".join(arcs)
    legend_joined = "\n".join(legend)
    chrome = glide_chrome(350, 195, "LANGS · TOP 5", "grid-langs")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="350" height="195" viewBox="0 0 350 195" fill="none" role="img" aria-label="Top Languages for {USERNAME}">
  <title>Top Languages: {', '.join(f"{l['name']} {l['pct']}%" for l in langs)}</title>
{chrome}

{legend_joined}

  <!-- Crisp Donut Ring -->
  <circle cx="{cx}" cy="{cy}" r="{radius:.0f}" fill="none" stroke="#181B24" stroke-width="14"/>
{arcs_joined}
  <circle cx="{cx}" cy="{cy}" r="28" fill="#090A0E" stroke="#272930" stroke-width="1"/>
  <text x="{cx}" y="{cy - 1}" text-anchor="middle" fill="#F5F6F8" class="g-key" style="font-size:10.5px;">TOP 5</text>
  <text x="{cx}" y="{cy + 12}" text-anchor="middle" fill="#6C7280" class="g-key" style="font-size:8px;">BY BYTES</text>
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
