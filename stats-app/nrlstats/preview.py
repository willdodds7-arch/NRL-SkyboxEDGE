"""Saves the site as plain files, for a preview that needs no server.

The pages are the real ones, rendered in advance for the newest season. Filters
work where every combination has been saved, and are switched off elsewhere.
Each page gets a short name such as `team-cbc`, which is also its address after
the `#`, so the back button and links work.
"""

import json
import re
import shutil
from html import escape, unescape
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import create_app
from .stats import POSITIONS, STATS

STATIC = Path(__file__).with_name("static")
PAGES_PER_FILE = 64

# The filters that work in the preview, in the order they appear in a page's name.
CHOICES = {
    "insights": ["team"],
    "leaderboards": ["stat", "by", "mode", "position", "team"],
    "players": ["team", "position", "page"],
    "matchup": ["us", "them"],
}
DEFAULTS = {"stat": "run_metres", "by": "players", "mode": "game", "page": "1"}


def page_name(address):
    """`/leaderboards?stat=tries` becomes `leaderboards-tries`. preview.js does the same."""
    parts = urlsplit(address)
    route, _, item = parts.path.strip("/").partition("/")
    route = route or "home"
    if item:
        return f"{route}-{item}"
    values = dict(parse_qsl(parts.query))
    words = [route] + [values[key] for key in CHOICES.get(route, [])
                       if values.get(key) and values[key] != DEFAULTS.get(key)]
    return re.sub(r"[^A-Za-z0-9]+", "-", "-".join(words))


def addresses(client):
    """Every address to save, with the ids found from the pages themselves."""
    teams = re.findall(r'<option value="(\w+)"', re.search(
        r'<select name="team">.*?</select>', client.get("/players").text, re.S)[0])
    yield from ("/", "/teams", "/insights", "/matchup")
    for team in teams:
        yield f"/teams/{team}"
        yield f"/insights?team={team}"
        yield from (f"/matchup?us={team}&them={other}" for other in teams if other != team)
    for stat in STATS:
        for by in ("players", "teams", "conceded"):
            for mode in ("game", "total"):
                for position in ("", *POSITIONS):
                    yield "/leaderboards?" + urlencode(
                        {"stat": stat, "by": by, "mode": mode, "position": position})
        yield from (f"/leaderboards?stat={stat}&mode={mode}&team={team}"
                    for team in teams for mode in ("game", "total"))
    for team in ("", *teams):
        for position in ("", *POSITIONS):
            query = urlencode({"team": team, "position": position})
            total = int(re.search(r'class="note">(\d+) player', client.get(f"/players?{query}").text)[1])
            yield from (f"/players?{query}&page={page}" for page in range(1, max(1, -(-total // 50)) + 1))


def write_preview(db_path, folder):
    client = create_app(db_path).test_client()
    folder = Path(folder)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)

    pages, waiting = {}, list(addresses(client))
    names = {page_name(address) for address in waiting}
    waiting_items = set()
    while waiting:
        address = waiting.pop(0)
        name = page_name(address)
        if name in pages:
            continue
        html = client.get(address).text
        # Players and matches are saved when a saved page links to them.
        for link in map(unescape, re.findall(r'href="(/(?:players|matches|teams)/[^"]+)"', html)):
            path = urlsplit(link).path
            if path not in waiting_items:
                waiting_items.add(path)
                names.add(page_name(path))
                waiting.append(path)
        pages[name] = html
    newest = re.search(r"<h1>Season (\d+)", pages["home"])[1]

    saved = {name: {"title": unescape(re.search(r"<title>(.*?)</title>", html, re.S)[1]),
                    "html": _main(name, html, names, newest)} for name, html in pages.items()}
    where, numbers = {}, sorted(saved)
    for number, start in enumerate(range(0, len(numbers), PAGES_PER_FILE)):
        chunk = numbers[start:start + PAGES_PER_FILE]
        where.update(dict.fromkeys(chunk, number))
        _write_json(folder / f"pages-{number}.json", {name: saved[name] for name in chunk})
    _write_json(folder / "where.json", where)

    home = _links(pages["home"], names, newest)
    home = home.replace("/static/", "")
    home = re.sub(r'<main id="main" class="wrap">.*?</main>',
                  lambda _: f'<main id="main" class="wrap">{saved["home"]["html"]}</main>', home, flags=re.S)
    home = re.sub(r"<title>.*?</title>", '<title>NRL stats preview</title>\n  <meta name="claude:search" content="'
                  "Rugby league statistics web app with made-up sample data. Browse team insights, leaderboards, "
                  'player and team pages, match pages and a two-team match-up.">', home, flags=re.S)
    home = home.replace("Every player, play and result on this site is made up. Where a real club is named, it is only a placeholder.",
                        "Every player, play and result is made up. This is a saved preview, so greyed-out filters do not work here.")
    home = home.replace("</head>", '  <script src="preview.js" defer></script>\n</head>')
    (folder / "index.html").write_text(home, encoding="utf-8")
    shutil.copy(STATIC / "app.js", folder)
    shutil.copy(Path(__file__).with_name("preview.js"), folder)
    (folder / "style.css").write_text(_themed((STATIC / "style.css").read_text(encoding="utf-8")), encoding="utf-8")
    return len(saved)


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _main(name, html, names, newest):
    main = re.search(r'<main id="main" class="wrap">(.*?)</main>', html, re.S)[1]
    main = re.sub(r">\s+<", "> <", re.sub(r"\s+", " ", main)).strip()
    route = name.split("-")[0]
    # Item pages share a first word with their list, but have no filters that work.
    allowed = [] if re.match(r"players-p\d|teams-", name) else CHOICES.get(route, [])
    main = main.replace('<form class="filters"', f'<form class="filters" data-route="{route}"')
    main = re.sub(r'<(select|input type="search") name="(\w+)"', lambda tag: tag[0] + (
        "" if tag[2] in allowed else " disabled"), main)
    main = re.sub(r'<a class="reset".*?</a>', "", main)
    return _links(main, names, newest)


def _links(html, names, newest):
    """Points links at saved pages. A link to anything else becomes plain text."""
    def swap(match):
        before, address, after, inside = match[1], unescape(match[2]), match[3], match[4]
        name = page_name(address)
        season = dict(parse_qsl(urlsplit(address).query)).get("season", newest)
        if name in names and season == newest:
            return f'<a{before} href="#{escape(name)}"{after}>{inside}</a>'
        return f"<span>{inside}</span>"
    return re.sub(r'<a([^>]*?) href="(/[^"]*)"([^>]*)>(.*?)</a>', swap, html, flags=re.S)


def _themed(css):
    """The preview's viewer can force light or dark, so repeat the colours for it."""
    light = re.search(r":root \{(.*?)\n\}", css, re.S)[1].replace("color-scheme: light dark;", "color-scheme: light;")
    dark = re.search(r"prefers-color-scheme: dark\) \{\s*:root \{(.*?)\n  \}", css, re.S)[1]
    return (f"{css}\n:root[data-theme=light] {{{light}\n}}\n"
            f":root[data-theme=dark] {{\n  color-scheme: dark;{dark}\n}}\n")
