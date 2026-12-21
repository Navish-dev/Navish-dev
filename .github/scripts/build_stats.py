#!/usr/bin/env python3
"""Build the theme-aware GitHub activity card used by the profile README.

The script uses only the Python standard library. It reads public repository
data from the GitHub REST API and the public contribution calendar, then writes
two self-contained SVGs (light and dark) and updates their profile URLs.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"
FONTS = Path(__file__).resolve().parent / "fonts"
LOGIN = "Navish-dev"
PROFILE_TZ = timezone(timedelta(hours=5, minutes=30))
API = "https://api.github.com"
USER_AGENT = "Navish-profile-stats"

LANGUAGE_COLORS = {
    "JavaScript": "#f1e05a",
    "CSS": "#663399",
    "Python": "#3572A5",
    "HTML": "#e34c26",
    "Jupyter Notebook": "#DA5B0B",
    "TypeScript": "#3178c6",
    "Java": "#b07219",
    "C++": "#f34b7d",
    "C": "#555555",
    "Shell": "#89e051",
    "PHP": "#4F5D95",
    "Ruby": "#701516",
    "Go": "#00ADD8",
    "Rust": "#dea584",
    "Kotlin": "#A97BFF",
    "Swift": "#F05138",
    "Dart": "#00B4AB",
    "SCSS": "#c6538c",
    "Vue": "#41b883",
    "Jupyter": "#DA5B0B",
}
FALLBACK_COLORS = ["#f65020", "#7b7264", "#b0a797", "#d6d1c6", "#2f2c27"]

THEMES = {
    "light": {
        "panel": "#f3f0e8",
        "tile": "#fbfaf7",
        "ink": "#191917",
        "muted": "#5d5e57",
        "meta": "#4d4f49",
        "accent": "#f65020",
        "rule": "#d8d4ca",
        "track": "#e4dfd4",
    },
    "dark": {
        "panel": "#11161d",
        "tile": "#0d1117",
        "ink": "#f2eee4",
        "muted": "#9da7b3",
        "meta": "#a9b2be",
        "accent": "#ff6a3d",
        "rule": "#2b333d",
        "track": "#242c35",
    },
}


def request(url: str, token: str | None = None, *, api: bool = False) -> str:
    headers = {"User-Agent": USER_AGENT if api else "Mozilla/5.0 (compatible; Navish-profile-stats)"}
    if api:
        headers["Accept"] = "application/vnd.github+json"
    if token:
        headers["Authorization"] = f"Bearer {token}"

    last_error: Exception | None = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as response:
                return response.read().decode("utf-8")
        except Exception as exc:  # noqa: BLE001 - retry transient network errors
            last_error = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Request failed: {url}: {last_error}")


def api_json(path: str, token: str | None) -> dict | list:
    url = path if path.startswith("https://") else API + path
    return json.loads(request(url, token, api=True))


def fetch_profile(token: str | None) -> dict:
    user = api_json(f"/users/{LOGIN}", token)
    repos: list[dict] = []
    page = 1
    while True:
        batch = api_json(f"/users/{LOGIN}/repos?per_page=100&type=owner&sort=updated&page={page}", token)
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    language_bytes: dict[str, int] = {}
    original_repos = [repo for repo in repos if not repo.get("fork")]
    for repo in original_repos:
        languages = api_json(repo["languages_url"], token) if repo.get("languages_url") else {}
        for name, count in languages.items():
            language_bytes[name] = language_bytes.get(name, 0) + int(count)

    total_bytes = sum(language_bytes.values())
    top_languages = [
        {
            "name": name,
            "bytes": count,
            "percent": (count * 100.0 / total_bytes) if total_bytes else 0.0,
            "color": LANGUAGE_COLORS.get(name, FALLBACK_COLORS[index % len(FALLBACK_COLORS)]),
        }
        for index, (name, count) in enumerate(
            sorted(language_bytes.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
        )
    ]

    return {
        "created": date.fromisoformat(user["created_at"][:10]),
        "public_repos": int(user["public_repos"]),
        "stars": sum(int(repo.get("stargazers_count") or 0) for repo in repos),
        "languages": top_languages,
    }


def parse_calendar(page: str) -> dict[str, int]:
    cells = {
        match.group(2): match.group(1)
        for match in re.finditer(r'data-date="([^"]+)"[^>]*\bid="([^"]+)"', page)
    }
    counts: dict[str, int] = {}
    for match in re.finditer(r'<tool-tip[^>]*\bfor="([^"]+)"[^>]*>(.*?)</tool-tip>', page, re.S):
        day = cells.get(match.group(1))
        if not day:
            continue
        tip = html.unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()
        tip = re.sub(r"\s+", " ", tip)
        found = re.match(r"(\d+|No)\s+contributions?", tip)
        if not found:
            continue
        counts[day] = 0 if found.group(1) == "No" else int(found.group(1))
    return counts


def fetch_contributions(created: date, today: date) -> dict[date, int]:
    counts: dict[date, int] = {}
    for year in range(created.year, today.year + 1):
        url = f"https://github.com/users/{LOGIN}/contributions?from={year}-01-01&to={year}-12-31"
        page = request(url)
        for raw_day, count in parse_calendar(page).items():
            try:
                day = date.fromisoformat(raw_day)
            except ValueError:
                continue
            if created <= day <= today:
                counts[day] = count
    # A missing cell is not an inactive day. Preserve the published cards if
    # GitHub returns a partial calendar or changes the markup.
    if len(counts) != (today - created).days + 1:
        raise RuntimeError("Incomplete contribution calendar; keeping the previous cards")
    return counts


def compute_streaks(counts: dict[date, int], today: date) -> dict:
    current_end = today if counts.get(today, 0) > 0 else today - timedelta(days=1)
    current = 0
    if counts.get(current_end, 0) > 0:
        cursor = current_end
        while counts.get(cursor, 0) > 0:
            current += 1
            cursor -= timedelta(days=1)

    longest = 0
    longest_range: tuple[date, date] | None = None
    run = 0
    run_start: date | None = None
    previous: date | None = None
    for day in sorted(counts):
        if counts[day] > 0:
            if previous is not None and (day - previous).days == 1 and run > 0:
                run += 1
            else:
                run = 1
                run_start = day
            if run > longest and run_start is not None:
                longest = run
                longest_range = (run_start, day)
        else:
            run = 0
            run_start = None
        previous = day

    return {
        "current": current,
        "current_end": current_end if current else None,
        "longest": longest,
        "longest_range": longest_range,
    }


def plural(value: int, word: str) -> str:
    return word if value == 1 else word + "s"


def month_year(day: date) -> str:
    return day.strftime("%b %Y")


def date_range_short(start: date, end: date) -> str:
    if start == end:
        return f"{start.day} {start.strftime('%b %Y')}"
    if start.year == end.year and start.month == end.month:
        return f"{start.day}\u2013{end.day} {end.strftime('%b %Y')}"
    if start.year == end.year:
        return f"{start.day} {start.strftime('%b')} \u2013 {end.day} {end.strftime('%b %Y')}"
    return f"{start.day} {start.strftime('%b %Y')} \u2013 {end.day} {end.strftime('%b %Y')}"


def font_css() -> str:
    space = base64.b64encode((FONTS / "space-grotesk-latin-wght-normal.woff2").read_bytes()).decode("ascii")
    dm = base64.b64encode((FONTS / "dm-sans-latin-wght-normal.woff2").read_bytes()).decode("ascii")
    return (
        "@font-face{font-family:'Space Grotesk';src:url('data:font/woff2;base64,"
        + space
        + "') format('woff2');font-weight:300 700;font-style:normal;}"
        + "@font-face{font-family:'DM Sans';src:url('data:font/woff2;base64,"
        + dm
        + "') format('woff2');font-weight:100 1000;font-style:normal;}"
        + "text{font-kerning:normal;text-rendering:geometricPrecision;}"
    )


def text(
    x: float,
    y: float,
    value: str,
    *,
    fill: str,
    font: str = "DM Sans",
    size: float = 12,
    weight: int | float = 500,
    anchor: str = "start",
    spacing: float | None = None,
) -> str:
    extra = f' letter-spacing="{spacing}"' if spacing is not None else ""
    weight_text = f"{weight:g}" if isinstance(weight, float) else str(weight)
    return (
        f'<text x="{x}" y="{y}" fill="{fill}" font-family="{font}" '
        f'font-size="{size}" font-weight="{weight_text}" text-anchor="{anchor}"{extra}>'
        f"{html.escape(str(value))}</text>"
    )


def build_svg(theme_name: str, data: dict, counts: dict[date, int], today: date) -> str:
    theme = THEMES[theme_name]
    ink, muted, meta, accent = theme["ink"], theme["muted"], theme["meta"], theme["accent"]
    rule, track = theme["rule"], theme["track"]
    created = data["created"]
    languages = data["languages"]
    total = sum(counts.values())
    active_days = sum(1 for count in counts.values() if count > 0)
    this_year = sum(count for day, count in counts.items() if day.year == today.year)
    streak = compute_streaks(counts, today)

    lang_summary = ", ".join(f"{item['name']} {item['percent']:.1f}%" for item in languages)
    description = (
        f"{total} contributions since {created.strftime('%B %Y')}. "
        f"Current streak: {streak['current']} {plural(streak['current'], 'day')}. "
        f"Longest streak: {streak['longest']} {plural(streak['longest'], 'day')}. "
        f"{data['public_repos']} public repositories, {data['stars']} stars, "
        f"{active_days} active days. Top languages: {lang_summary}."
    )

    width, height = 880, 432
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
        '<title id="title">GitHub activity for Navish Bharti</title>',
        f'<desc id="desc">{html.escape(description)}</desc>',
        f"<style>{font_css()}</style>",
        f'<rect x="0.75" y="0.75" width="{width - 1.5}" height="{height - 1.5}" '
        f'rx="16" fill="{theme["panel"]}" stroke="{rule}" stroke-width="1.5"/>',
    ]

    # Header.
    parts.append(f'<rect x="30" y="27" width="8" height="8" rx="1" fill="{accent}"/>')
    parts.append(text(46, 35.5, "GITHUB ACTIVITY", fill=meta, size=11, weight=750, spacing=1.7))
    parts.append(
        text(850, 35.5, f"Updated {today.day} {today.strftime('%b %Y')}", fill=muted, size=12, weight=500, anchor="end")
    )

    # Streak metrics.
    parts.append(text(30, 99, str(total), fill=ink, font="Space Grotesk", size=50, weight=700))
    parts.append(text(30, 127, "Total contributions", fill=ink, size=15, weight=650))
    parts.append(text(30, 147, f"since {month_year(created)}", fill=muted, size=12, weight=500))

    current = streak["current"]
    parts.append(text(322, 99, f"{current} {plural(current, 'day')}", fill=accent, font="Space Grotesk", size=50, weight=700))
    parts.append(text(322, 127, "Current streak", fill=ink, size=15, weight=650))
    end = streak["current_end"]
    current_note = date_range_short(end - timedelta(days=current - 1), end) if end else "No active streak"
    parts.append(text(322, 147, current_note, fill=muted, size=12, weight=500))

    longest = streak["longest"]
    parts.append(text(602, 99, f"{longest} {plural(longest, 'day')}", fill=ink, font="Space Grotesk", size=50, weight=700))
    parts.append(text(602, 127, "Longest streak", fill=ink, size=15, weight=650))
    longest_note = date_range_short(*streak["longest_range"]) if streak["longest_range"] else "no contributions yet"
    parts.append(text(602, 147, longest_note, fill=muted, size=12, weight=500))

    parts.append(f'<line x1="294" y1="67" x2="294" y2="147" stroke="{rule}" stroke-width="1.5"/>')
    parts.append(f'<line x1="574" y1="67" x2="574" y2="147" stroke="{rule}" stroke-width="1.5"/>')
    parts.append(f'<line x1="30" y1="172" x2="850" y2="172" stroke="{rule}" stroke-width="1.5"/>')

    # Languages panel.
    parts.append(text(30, 204, "Most used languages", fill=ink, font="Space Grotesk", size=17, weight=600))
    parts.append(text(30, 223, "Share of code across original repositories", fill=muted, size=11.5, weight=500))
    bar_width = 444
    for index, language in enumerate(languages):
        baseline = 252 + index * 34
        percent = language["percent"]
        parts.append(text(30, baseline, language["name"], fill=ink, size=13.5, weight=600))
        parts.append(text(474, baseline, f"{percent:.1f}%", fill=muted, size=12.5, weight=600, anchor="end"))
        bar_y = baseline + 9
        parts.append(
            f'<rect x="30" y="{bar_y}" width="{bar_width}" height="6" rx="3" fill="{track}"/>'
        )
        filled = max(6.0, bar_width * percent / 100.0)
        parts.append(
            f'<rect x="30" y="{bar_y}" width="{filled:.2f}" height="6" rx="3" fill="{language["color"]}"/>'
        )

    # Divider and at-a-glance tiles.
    parts.append(f'<line x1="512" y1="190" x2="512" y2="404" stroke="{rule}" stroke-width="1.5"/>')
    parts.append(text(542, 204, "At a glance", fill=ink, font="Space Grotesk", size=17, weight=600))
    parts.append(text(542, 223, "Public GitHub profile", fill=muted, size=11.5, weight=500))

    tiles = [
        ("Public repositories", data["public_repos"]),
        ("Stars earned", data["stars"]),
        ("Active days", active_days),
        (f"Contributions in {today.year}", this_year),
    ]
    tile_width, tile_height, tile_gap, row_gap = 145, 66, 18, 12
    for index, (label, value) in enumerate(tiles):
        x = 542 + (index % 2) * (tile_width + tile_gap)
        y = 242 + (index // 2) * (tile_height + row_gap)
        parts.append(
            f'<rect x="{x}" y="{y}" width="{tile_width}" height="{tile_height}" rx="10" '
            f'fill="{theme["tile"]}" stroke="{rule}" stroke-width="1.25"/>'
        )
        parts.append(text(x + 14, y + 36, str(value), fill=ink, font="Space Grotesk", size=28, weight=700))
        parts.append(text(x + 14, y + 54, label, fill=muted, size=11, weight=600))

    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def update_card_urls() -> None:
    # GitHub's /raw/ redirect strips query strings. Use the raw host directly
    # so an updated SVG gets a new cache key without changing its filename.
    readme = ROOT / "README.md"
    source = readme.read_text(encoding="utf8")
    for theme in ("light", "dark"):
        name = f"stats-{theme}.svg"
        version = hashlib.sha256((ASSETS / name).read_bytes()).hexdigest()[:12]
        base = f"https://raw.githubusercontent.com/{LOGIN}/{LOGIN}/main/assets/{name}"
        pattern = rf'(?<=")(?:assets/{re.escape(name)}|{re.escape(base)})(?:\?v=[a-f0-9]+)?(?=")'
        source, matches = re.subn(pattern, f"{base}?v={version}", source)
        if matches != (2 if theme == "light" else 1):
            raise RuntimeError(f"Unexpected README references to {name}")
    readme.write_text(source, encoding="utf8", newline="\n")


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    profile = fetch_profile(token)
    today = datetime.now(PROFILE_TZ).date()
    counts = fetch_contributions(profile["created"], today)

    ASSETS.mkdir(exist_ok=True)
    for theme_name in ("light", "dark"):
        output = ASSETS / f"stats-{theme_name}.svg"
        output.write_text(build_svg(theme_name, profile, counts, today), encoding="utf8", newline="\n")
    update_card_urls()

    streak = compute_streaks(counts, today)
    print(
        f"Total: {sum(counts.values())} | Current streak: {streak['current']} | "
        f"Longest streak: {streak['longest']} | Repos: {profile['public_repos']} | Stars: {profile['stars']}"
    )
    print("Languages: " + ", ".join(f"{item['name']} {item['percent']:.1f}%" for item in profile["languages"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
