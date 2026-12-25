"""Saves the site as a folder of files that runs without a server.

The visitor's browser runs this same Python app, using Pyodide (Python built
for browsers). So every page and filter works, with nothing written twice.
`preview.js` shows the pages and `preview_worker.js` runs the app behind them.
Everything the visitor can open is in the folder, including the whole database,
so never share a preview of private data.
"""

import base64
import html as escapes
import importlib.util
import json
import re
import shutil
import sqlite3
import zipfile
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path

from . import create_app, motion
from .packing import pack
from .web import REAL_MATCHES

HERE = Path(__file__).parent
PACKAGES = ["flask", "werkzeug", "jinja2", "markupsafe", "click", "blinker", "itsdangerous"]
ENGINE = ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "pyodide-lock.json"]
UNUSED = ("unittest/", "xmlrpc/", "doctest.py", "pydoc.py", "imaplib.py", "mailbox.py")
ENCODINGS = {"__init__", "aliases", "ascii", "utf_8", "utf_8_sig", "latin_1", "idna", "punycode", "cp437",
             "cp1252", "unicode_escape", "raw_unicode_escape", "utf_16", "utf_32"}
# Pages that are saved as they are, so that they open before Python has loaded: the menu, and everything on
# the way from picking a team to beating another. Others wait for Python.
SAVED = r"/draw(\?(round|team)=[\w-]+)?|/season|/matchup|/\?us=[\w-]+(&them=[\w-]+)?|/teams/[\w-]+|/(teams|players|season|insights|matchup|leaderboards|conditions|teams/[\w-]+|players/[\w-]+)\?season={}"
DESCRIPTION = (
    "Rugby league match preparation. Pick your team and who you are playing to get three ways to beat them and "
    "what to watch out for, in plain words. Also team, player, match and results pages."
)


def write_preview(db_path, engine, folder, fixtures=None, private=False, saved=True):
    """`engine` is an unpacked copy of the npm package `pyodide`. `fixtures` is a file of results, to fill in
    the form for tagging a match, so its terms must let it be shared. `private` allows data that
    may not be shared, for a preview that only its owner can open. `saved` keeps the main pages ready to open. Returns the size in bytes."""
    engine, folder = Path(engine), Path(folder)
    missing = [name for name in [*ENGINE, "python_stdlib.zip"] if not (engine / name).is_file()]
    if missing:
        raise FileNotFoundError(f"{engine} is not the pyodide package: it has no {', '.join(missing)}")
    with closing(sqlite3.connect(db_path)) as db:
        if not private and not any(db.execute("SELECT is_sample, may_share FROM source").fetchone()):
            raise ValueError("A preview holds the whole database, so it is only made from sample data,"
                             " or from a source whose terms let the data be shared")
        data = pack(db)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)

    for name in ENGINE:
        shutil.copyfile(engine / name, folder / name)
    for script in ("preview.js", "preview_worker.js"):
        shutil.copyfile(HERE / script, folder / script)
    for path in (HERE / "static").iterdir():
        shutil.copyfile(path, folder / path.name)
    # Plain text, not archives: some hosts refuse those, and text can be read by whoever checks it.
    moves = motion.beside(db_path)
    movement = base64.b64encode(moves.read_bytes()).decode() if moves.exists() else None
    for name, content in (("library.json", _library(engine)), ("app.json", _app(fixtures)), ("data.json", data), ("motion.json", movement)):
        (folder / name).write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    sizes = {path.name: path.stat().st_size for path in folder.iterdir() if path.suffix in (".json", ".wasm")}
    (folder / "sizes.json").write_text(json.dumps(sizes), encoding="utf-8")

    site = create_app(db_path)
    site.config["REAL_MATCHES"] = REAL_MATCHES
    html = site.test_client().get("/").text.replace("/static/", "")
    html = html.replace("<title>", f'<meta name="claude:search" content="{DESCRIPTION}">\n  <title>', 1)
    html = re.sub(r"<title>.*?</title>", "<title>NRL stats preview</title>", html, flags=re.S)
    html = html.replace("</head>", '  <script src="preview.js" defer></script>\n</head>')
    (folder / "index.html").write_text(html, encoding="utf-8")
    if saved:
        for name, pages in _saved_pages(db_path).items():
            (folder / name).write_text(json.dumps(pages, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return sum(path.stat().st_size for path in folder.iterdir())


def _saved_pages(db_path):
    """{file: {address: page}}, with a file for each team, one for the players whose ids
    end in the same two characters, and one for the rest. preview.js picks the file the same way."""
    with closing(sqlite3.connect(db_path)) as db:
        wanted = re.compile(SAVED.format(db.execute("SELECT MAX(season) FROM matches").fetchone()[0]))
    pages, waiting = {}, ["/"]
    with ProcessPoolExecutor(initializer=_open_site, initargs=(db_path,)) as workers:
        while waiting:
            pages.update(zip(waiting, workers.map(_page, waiting, chunksize=4)))
            links = {escapes.unescape(link) for address in waiting for link in re.findall(r'href="(/[^"]*)"', pages[address])}
            waiting = sorted(link for link in links if link not in pages and wanted.fullmatch(link))
    files = {}
    for address, page in pages.items():
        team, player = re.match(r"/(?:\?us=|teams/)([\w-]+)", address), re.match(r"/players/([\w-]+)", address)
        name = f"pages-{team[1]}.json" if team else f"players-{player[1][-2:]}.json" if player else "draw.json" if address.startswith("/draw") else "pages.json"
        files.setdefault(name, {})[address] = page
    return files


def _open_site(db_path):
    global _client
    site = create_app(db_path)
    site.config["REAL_MATCHES"] = REAL_MATCHES
    _client = site.test_client()


def _page(address):
    # Indents and empty lines are a third of a page.
    return re.sub(r"\s*\n\s*", "\n", _client.get(address).text)


def _library(engine):
    """Python's own library as {path: source}, without the parts a web app never uses."""
    with zipfile.ZipFile(engine / "python_stdlib.zip") as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()
                if name.endswith((".py", ".txt")) and not name.startswith(UNUSED)
                and not (name.startswith("encodings/") and Path(name).stem not in ENCODINGS)}


def _app(fixtures=None):
    """This app and the packages it needs, as {path: source}."""
    files = {}
    if fixtures and Path(fixtures).exists():
        files["real/fixtures.csv"] = Path(fixtures).read_text(encoding="utf-8")
    for name in [__package__, *PACKAGES]:
        root = Path(importlib.util.find_spec(name).origin).parent
        for path in sorted(root.rglob("*")):
            if path.suffix in (".py", ".html", ".sql"):
                files[(Path(name) / path.relative_to(root)).as_posix()] = path.read_text(encoding="utf-8")
    # Werkzeug and Flask look up their own versions.
    for name in PACKAGES:
        packages = Path(importlib.util.find_spec(name).origin).parent.parent
        for path in packages.glob(f"{name}-*.dist-info/METADATA"):
            files[f"{path.parent.name}/METADATA"] = path.read_text(encoding="utf-8")
    return files

