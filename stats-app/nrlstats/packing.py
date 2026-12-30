"""Makes the database and the code small for the preview, and gets the database ready again in the visitor's browser."""

import io
import re
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

# Pages that are saved as they are, so that they open before Python has loaded: the menu, and everything on
# the way from picking a team to beating another. Others wait for Python.
SAVED = r"/draw(\?(round|team)=[\w-]+)?|/antistrat(\?(us|them)=[\w-]+)?|/season|/matchup|/\?us=[\w-]+(&them=[\w-]+)?|/teams/[\w-]+|/(teams|players|season|insights|matchup|leaderboards|conditions|teams/[\w-]+|players/[\w-]+)\?season={}"
TEMPLATES = ".templates"  # the folder for the pages' compiled templates


def slim(db):
    """The database as one file, without its indexes: they are quick to make again and a tenth of the download."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "nrl.db"
        with closing(sqlite3.connect(path)) as copy:
            db.backup(copy)
            for name, in copy.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL").fetchall():
                copy.execute(f"DROP INDEX {name}")
            copy.commit()
            copy.execute("VACUUM")
        return path.read_bytes()


def finish(db_path, schema):
    """Makes the indexes that `slim` left out. preview_worker.js calls this in the visitor's browser."""
    with closing(sqlite3.connect(db_path)) as db:
        for command in re.findall(r"^CREATE INDEX .*?;", schema, flags=re.M | re.S):
            db.execute(command)
        db.execute("ANALYZE")  # tells SQLite how big each table is, which halves the time of the slower pages
        db.commit()


def archive(files):
    """An uncompressed archive, which Python can import from. The whole of it is compressed afterwards."""
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as held_files:
        for path in sorted(files):
            held_files.writestr(zipfile.ZipInfo(path), files[path])
    return held.getvalue()
