"""Saves the site as a folder of files that runs without a server.

The visitor's browser runs this same Python app, using Pyodide (Python built
for browsers). So every page and filter works, with nothing written twice.
`preview.js` shows the pages and `preview_worker.js` runs the app behind them.
Everything the visitor can open is in the folder, including the whole database,
so never share a preview of private data.
"""

import base64
import gzip
import html as escapes
import importlib.util
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import warnings
import zipfile
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path

from . import create_app, motion
from .packing import archive, slim
from .web import REAL_MATCHES

HERE = Path(__file__).parent
PACKAGES = ["flask", "werkzeug", "jinja2", "markupsafe", "click", "blinker", "itsdangerous"]
ENGINE = ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "pyodide-lock.json"]
UNUSED = ("unittest/", "xmlrpc/", "doctest.py", "pydoc.py", "imaplib.py", "mailbox.py", "multiprocessing/", "xml/",
          "ctypes/", "pickletools.py", "optparse.py", "smtplib.py", "ftplib.py", "poplib.py", "plistlib.py", "wave.py", "trace.py",
          "pstats.py", "profile.py", "cProfile.py", "modulefinder.py", "symtable.py", "pyclbr.py", "timeit.py", "filecmp.py", "tabnanny.py")
MADE_UP = ("sample.py", "sample_plays.py")  # what writes made-up data, which a preview never needs
ENCODINGS = {"__init__", "aliases", "ascii", "utf_8", "utf_8_sig", "latin_1", "idna", "punycode", "cp437",
             "cp1252", "unicode_escape", "raw_unicode_escape", "utf_16", "utf_32"}
# Pages that are saved as they are, so that they open before Python has loaded: the menu, and everything on
# the way from picking a team to beating another. Others wait for Python.
SAVED = r"/draw(\?(round|team)=[\w-]+)?|/antistrat(\?(us|them)=[\w-]+)?|/season|/matchup|/\?us=[\w-]+(&them=[\w-]+)?|/teams/[\w-]+|/(teams|players|season|insights|matchup|leaderboards|conditions|teams/[\w-]+|players/[\w-]+)\?season={}"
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
        data = slim(db)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)

    for name in ENGINE:
        shutil.copyfile(engine / name, folder / name)
    for script in ("preview.js", "preview_worker.js"):
        shutil.copyfile(HERE / script, folder / script)
    for path in (HERE / "static").iterdir():
        shutil.copyfile(path, folder / path.name)
    moves = motion.beside(db_path)
    library, app = _compiled(engine, _library(engine), _app(fixtures))
    for name, held in (("library.json", archive(library)), ("app.json", archive(app)), ("data.json", data),
                       ("motion.json", moves.read_bytes() if moves.exists() else None)):
        # As text, because some hosts refuse archives.
        text = held and base64.b64encode(gzip.compress(held, mtime=0)).decode()
        (folder / name).write_text(json.dumps(text), encoding="utf-8")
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
        team, player = re.match(r"/(?:\?us=|teams/|antistrat\?\w+=)([\w-]+)", address), re.match(r"/players/([\w-]+)", address)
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


def _compiled(engine, library, app):
    """The two sets of files as {path: bytes}, with the Python in them compiled where Node.js is there to do it."""
    node = shutil.which("node")
    if not node:
        warnings.warn("Node.js is not installed, so the preview will take about three times as long to start", stacklevel=3)
        return [{path: source.encode() for path, source in files.items()} for files in (library, app)]
    with tempfile.TemporaryDirectory() as folder:
        given, trimmed, out = (Path(folder) / name for name in ("sources.json", "library.zip", "compiled.json"))
        given.write_text(json.dumps({"library": library, "app": app}), encoding="utf-8")
        trimmed.write_bytes(archive(library))  # so that a part of the library that turns out to be needed is missed here
        ran = subprocess.run([node, str(HERE / "preview_compile.mjs"), *map(str, (engine, trimmed, given, out))], capture_output=True, text=True)
        if ran.returncode:
            raise ValueError(f"The preview's Python does not start: {ran.stderr.strip()[-1500:]}")
        done = json.loads(out.read_text(encoding="utf-8"))
    return [{path: base64.b64decode(held) for path, held in done[name].items()} for name in ("library", "app")]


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
            if path.suffix in (".py", ".html", ".sql") and path.name not in MADE_UP:
                files[(Path(name) / path.relative_to(root)).as_posix()] = path.read_text(encoding="utf-8")
    # Werkzeug and Flask look up their own versions.
    for name in PACKAGES:
        packages = Path(importlib.util.find_spec(name).origin).parent.parent
        for path in packages.glob(f"{name}-*.dist-info/METADATA"):
            files[f"{path.parent.name}/METADATA"] = path.read_text(encoding="utf-8")
    return files

