"""Automatically updates the recent repositories and live demos tables in README.md."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
README_PATH = ROOT_DIR / "README.md"
DEMOS_CONFIG_PATH = Path(__file__).resolve().parent / "demos.json"

START_MARKER = "<!-- AUTO-REPOS:START -->"
END_MARKER = "<!-- AUTO-REPOS:END -->"
DEMOS_START_MARKER = "<!-- AUTO-DEMOS:START -->"
DEMOS_END_MARKER = "<!-- AUTO-DEMOS:END -->"

OWNER = os.environ.get("GITHUB_REPOSITORY_OWNER", "GiuseppeRandazzo")
MAX_REPOS = int(os.environ.get("MAX_REPOS", "6"))

PLATFORM_BADGES: list[tuple[tuple[str, ...], str, str, str | None, str | None]] = [
    (("vercel.app", "vercel.com"), "Vercel", "000000", "vercel", "white"),
    (("github.io",), "GitHub Pages", "181717", "github", "white"),
    (("netlify.app",), "Netlify", "00C7B7", "netlify", "white"),
    (("pages.dev",), "Cloudflare", "F38020", "cloudflare", "white"),
    (("render.com",), "Render", "46E3B7", "render", "black"),
    (("railway.app",), "Railway", "0B0D0E", "railway", "white"),
]


def fetch_repositories(owner: str) -> list[dict]:
    """Fetch all public non-fork, non-archived repositories sorted by most recent push."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{owner}-readme-updater",
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    all_repos: list[dict] = []
    for page in range(1, 6):
        url = (
            f"https://api.github.com/users/{owner}/repos"
            f"?per_page=100&page={page}&sort=pushed&direction=desc"
        )
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            page_items = json.loads(resp.read().decode("utf-8"))
        if not page_items:
            break
        all_repos.extend(page_items)
        if len(page_items) < 100:
            break

    filtered = [
        r
        for r in all_repos
        if not r.get("fork")
        and not r.get("archived")
        and not r.get("private")
        and r.get("name", "").lower() != owner.lower()
    ]
    filtered.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)
    return filtered


def escape_table_cell(text: str) -> str:
    """Normalize whitespace and escape Markdown table pipe characters."""
    return " ".join(text.replace("|", "\\|").split())


def format_description(text: str | None, max_len: int = 120) -> str:
    """Sanitize and truncate repository description for a Markdown table."""
    if not text or not text.strip():
        return "Progetto disponibile su GitHub."
    cleaned = escape_table_cell(text)
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[: max_len - 1].rsplit(" ", 1)[0]
    return f"{cut}…"


def ensure_url_scheme(url: str) -> str:
    """Ensure a URL includes an explicit http(s) scheme."""
    cleaned = url.strip()
    if cleaned and not cleaned.lower().startswith(("http://", "https://")):
        return f"https://{cleaned}"
    return cleaned


def normalize_url(url: str) -> str:
    """Normalize a URL for deduplication comparisons."""
    parsed = urllib.parse.urlparse(ensure_url_scheme(url))
    path = parsed.path.rstrip("/")
    return urllib.parse.urlunparse(
        (parsed.scheme.lower(), parsed.netloc.lower(), path, parsed.params, parsed.query, parsed.fragment)
    )


def resolve_live_url(repo: dict, owner: str) -> str | None:
    """Return the homepage or GitHub Pages URL if available."""
    homepage = (repo.get("homepage") or "").strip()
    if homepage:
        return ensure_url_scheme(homepage)
    if repo.get("has_pages"):
        return f"https://{owner.lower()}.github.io/{repo['name']}/"
    return None


def load_demos_config(path: Path = DEMOS_CONFIG_PATH) -> dict:
    """Load curated demo metadata overrides and extra manual demos."""
    if not path.exists():
        return {"overrides": {}, "extra": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    raw_overrides = data.get("overrides") or {}
    overrides = {str(k).lower(): v for k, v in raw_overrides.items() if isinstance(v, dict)}
    extra = [item for item in (data.get("extra") or []) if isinstance(item, dict)]
    return {"overrides": overrides, "extra": extra}


def _match_platform_override(platform_override: str) -> tuple[str, str, str | None, str | None]:
    target = platform_override.strip().lower()
    for hosts, label, color, logo, logo_color in PLATFORM_BADGES:
        if target == label.lower() or target in hosts or target == (logo or ""):
            return (label, color, logo, logo_color)
    return (platform_override.strip(), "2563EB", None, None)


def build_demo_badge(demo_url: str, platform_override: str | None = None) -> str:
    """Build a clickable Shields.io live demo badge recognizing the hosting provider."""
    label, color, logo, logo_color = ("Demo", "2563EB", None, None)
    if platform_override and platform_override.strip():
        label, color, logo, logo_color = _match_platform_override(platform_override)
    else:
        host = urllib.parse.urlparse(ensure_url_scheme(demo_url)).netloc.lower()
        for hosts, cand_label, cand_color, cand_logo, cand_logo_color in PLATFORM_BADGES:
            if any(host == h or host.endswith(f".{h}") for h in hosts):
                label, color, logo, logo_color = (cand_label, cand_color, cand_logo, cand_logo_color)
                break

    encoded_label = urllib.parse.quote(label.replace("-", "--"), safe="")
    logo_part = f"&logo={logo}&logoColor={logo_color}" if logo else ""
    badge_url = f"https://img.shields.io/badge/Live-{encoded_label}-{color}?style=flat-square{logo_part}"
    return f"[![Live su {label}]({badge_url})]({demo_url})"


def format_stack(stack_items: list[str] | None, repo: dict | None = None) -> str:
    """Format a stack list or repository primary language for a Markdown table."""
    if stack_items:
        cleaned = [escape_table_cell(str(item)) for item in stack_items if str(item).strip()]
        if cleaned:
            return " · ".join(f"`{item}`" for item in cleaned)
    if repo and repo.get("language"):
        return f"`{repo['language']}`"
    return "—"


def format_date(iso_timestamp: str | None) -> str:
    """Format ISO date string as DD/MM/YYYY."""
    if not iso_timestamp:
        return "—"
    dt = datetime.strptime(iso_timestamp[:10], "%Y-%m-%d")
    return dt.strftime("%d/%m/%Y")


def build_table(repos: list[dict], owner: str) -> str:
    """Build the Markdown table for recent repositories."""
    lines = [
        "| Repository | Descrizione | Linguaggio | Aggiornato |",
        "| :--- | :--- | :---: | :---: |",
    ]
    for repo in repos:
        name = repo["name"]
        url = repo["html_url"]
        live_url = resolve_live_url(repo, owner)
        repo_cell = f"**[{name}]({url})**"
        if live_url:
            repo_cell += f" · [Demo]({live_url})"

        desc_cell = format_description(repo.get("description"))
        lang = repo.get("language")
        lang_cell = f"`{lang}`" if lang else "—"
        date_cell = format_date(repo.get("pushed_at"))

        lines.append(f"| {repo_cell} | {desc_cell} | {lang_cell} | {date_cell} |")

    return "\n".join(lines)


def _extra_entry_to_row(entry: dict) -> tuple[str, str] | None:
    raw_demo_url = (entry.get("demo_url") or "").strip()
    if not raw_demo_url:
        return None
    demo_url = ensure_url_scheme(raw_demo_url)
    title = escape_table_cell(str(entry.get("title") or demo_url))
    repo_url = (entry.get("repo_url") or "").strip()
    repo_cell = f"**[{title}]({ensure_url_scheme(repo_url)})**" if repo_url else f"**{title}**"
    desc_raw = entry.get("description")
    desc_cell = escape_table_cell(str(desc_raw)) if desc_raw else "Demo online disponibile."
    stack_cell = format_stack(entry.get("stack"), None)
    demo_cell = build_demo_badge(demo_url, entry.get("platform"))
    return (normalize_url(demo_url), f"| {repo_cell} | {desc_cell} | {stack_cell} | {demo_cell} |")


def build_demos_table(repos: list[dict], owner: str, config: dict) -> str:
    """Build the Markdown table for all deployed online demos."""
    overrides = config.get("overrides") or {}
    extra = config.get("extra") or []

    seen_urls: set[str] = set()
    rows: list[str] = []

    def add_row(norm_url: str, row: str) -> None:
        if norm_url in seen_urls:
            return
        seen_urls.add(norm_url)
        rows.append(row)

    # 1. Pinned manual extra entries
    for entry in extra:
        if entry.get("pinned"):
            result = _extra_entry_to_row(entry)
            if result:
                add_row(*result)

    # 2. Auto-discovered public repositories with live URLs
    for repo in repos:
        live_url = resolve_live_url(repo, owner)
        if not live_url:
            continue
        norm_url = normalize_url(live_url)
        if norm_url in seen_urls:
            continue

        override = overrides.get(repo["name"].lower()) or {}
        title = escape_table_cell(str(override.get("title") or repo["name"]))
        repo_cell = f"**[{title}]({repo['html_url']})**"
        if override.get("description"):
            desc_cell = escape_table_cell(str(override["description"]))
        else:
            desc_cell = format_description(repo.get("description"))
        stack_cell = format_stack(override.get("stack"), repo)
        demo_cell = build_demo_badge(live_url, override.get("platform"))
        add_row(norm_url, f"| {repo_cell} | {desc_cell} | {stack_cell} | {demo_cell} |")

    # 3. Non-pinned manual extra entries
    for entry in extra:
        if not entry.get("pinned"):
            result = _extra_entry_to_row(entry)
            if result:
                add_row(*result)

    if not rows:
        return "_Nessuna demo online rilevata al momento._"

    header = [
        "| Progetto | Descrizione | Stack | Demo |",
        "| :--- | :--- | :--- | :---: |",
    ]
    return "\n".join(header + rows)


def replace_section(content: str, start_marker: str, end_marker: str, generated_block: str) -> str:
    """Replace a delimited auto-generated section inside README content."""
    pattern = re.compile(
        rf"({re.escape(start_marker)})(.*?)({re.escape(end_marker)})",
        flags=re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(f"Markers {start_marker} / {end_marker} not found in {README_PATH}")

    replacement = f"{start_marker}\n{generated_block}\n{end_marker}"
    return pattern.sub(lambda _: replacement, content, count=1)


def update_readme(content: str, repos_block: str, demos_block: str) -> str:
    """Replace both AUTO-REPOS and AUTO-DEMOS sections inside README content."""
    updated = replace_section(content, START_MARKER, END_MARKER, repos_block)
    updated = replace_section(updated, DEMOS_START_MARKER, DEMOS_END_MARKER, demos_block)
    return updated


def main() -> int:
    config = load_demos_config(DEMOS_CONFIG_PATH)
    repos = fetch_repositories(OWNER)
    recent_repos = repos[:MAX_REPOS]
    repos_table = build_table(recent_repos, OWNER)
    demos_table = build_demos_table(repos, OWNER, config)
    original = README_PATH.read_text(encoding="utf-8")
    updated = update_readme(original, repos_table, demos_table)

    if updated == original:
        print("README.md is already up to date.")
        return 0

    README_PATH.write_text(updated, encoding="utf-8")
    demo_count = max(0, len(demos_table.splitlines()) - 2) if demos_table.startswith("|") else 0
    print(f"Updated README.md with {len(recent_repos)} recent repositories and {demo_count} online demos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
