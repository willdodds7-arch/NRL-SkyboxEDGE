"""Saves the site as a folder of files that runs without a server.

The visitor's browser runs this same Python app, using Pyodide (Python built
for browsers). So every page and filter works, with nothing written twice.
`preview.js` shows the pages and `preview_worker.js` runs the app behind them.
Everything the visitor can open is in the folder, including the whole database,
so never share a preview of private data.
"""

import importlib.util
import json
import re
import shutil
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

from . import create_app

HERE = Path(__file__).parent
PACKAGES = ["flask", "werkzeug", "jinja2", "markupsafe", "click", "blinker", "itsdangerous"]
ENGINE = ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "pyodide-lock.json"]
UNUSED = ("unittest/", "xmlrpc/", "doctest.py", "pydoc.py", "imaplib.py", "mailbox.py")
ENCODINGS = {"__init__", "aliases", "ascii", "utf_8", "utf_8_sig", "latin_1", "idna", "punycode", "cp437",
             "cp1252", "unicode_escape", "raw_unicode_escape", "utf_16", "utf_32"}
DESCRIPTION = (
    "Rugby league statistics web app with made-up sample data. Browse team insights, plays on a field map, "
    "leaderboards, player and team pages, match pages and a two-team match-up, all with working filters."
)


def write_preview(db_path, engine, folder):
    """`engine` is an unpacked copy of the npm package `pyodide`. Returns the size in bytes."""
    engine, folder = Path(engine), Path(folder)
    missing = [name for name in [*ENGINE, "python_stdlib.zip"] if not (engine / name).is_file()]
    if missing:
        raise FileNotFoundError(f"{engine} is not the pyodide package: it has no {', '.join(missing)}")
    with closing(sqlite3.connect(db_path)) as db:
        if not db.execute("SELECT is_sample FROM source").fetchone()[0]:
            raise ValueError("A preview holds the whole database, so it is only made from sample data")
        data = _data(db)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)

    for name in ENGINE:
        shutil.copyfile(engine / name, folder / name)
    for script in ("preview.js", "preview_worker.js"):
        shutil.copyfile(HERE / script, folder / script)
    for path in (HERE / "static").iterdir():
        text = path.read_text(encoding="utf-8")
        (folder / path.name).write_text(_themed(text) if path.suffix == ".css" else text, encoding="utf-8")
    # Plain text, not archives: some hosts refuse those, and text can be read by whoever checks it.
    for name, content in (("library.json", _library(engine)), ("app.json", _app()), ("data.json", data)):
        (folder / name).write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    sizes = {path.name: path.stat().st_size for path in folder.iterdir() if path.suffix in (".json", ".wasm")}
    (folder / "sizes.json").write_text(json.dumps(sizes), encoding="utf-8")

    html = create_app(db_path).test_client().get("/").text.replace("/static/", "")
    html = html.replace("<title>", f'<meta name="claude:search" content="{DESCRIPTION}">\n  <title>', 1)
    html = re.sub(r"<title>.*?</title>", "<title>NRL stats preview</title>", html, flags=re.S)
    html = html.replace("</head>", '  <script src="preview.js" defer></script>\n</head>')
    (folder / "index.html").write_text(html, encoding="utf-8")
    return sum(path.stat().st_size for path in folder.iterdir())


def _library(engine):
    """Python's own library as {path: source}, without the parts a web app never uses."""
    with zipfile.ZipFile(engine / "python_stdlib.zip") as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()
                if name.endswith((".py", ".txt")) and not name.startswith(UNUSED)
                and not (name.startswith("encodings/") and Path(name).stem not in ENCODINGS)}


def _app():
    """This app and the packages it needs, as {path: source}."""
    files = {}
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


def _data(db):
    """Every table as {name: rows}. Tables are in the order schema.sql makes them."""
    names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY rowid")]
    return {name: db.execute(f"SELECT * FROM {name}").fetchall() for name in names}


def _themed(css):
    """The preview's viewer can force light or dark, so repeat the colours for each."""
    light = re.search(r"^:root \{(.*?)\}", css, re.S | re.M)
    dark = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root \{(.*?)\}\s*\}", css, re.S)
    if not (light and dark):
        return css
    return (f"{css}\n:root[data-theme=light] {{{light[1].replace('light dark', 'light')}}}\n"
            f":root[data-theme=dark] {{ color-scheme: dark; {dark[1]}}}\n")
