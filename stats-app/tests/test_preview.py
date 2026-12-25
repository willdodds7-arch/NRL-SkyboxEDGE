import base64
import json
import shutil
import sqlite3
import zipfile
from contextlib import closing

import pytest

from nrlstats import preview
from nrlstats.importer import SCHEMA
from nrlstats.packing import unpack


@pytest.fixture
def engine(tmp_path):
    """Stands in for the npm package, which is too big to keep in the tests."""
    folder = tmp_path / "package"
    folder.mkdir()
    for name in preview.ENGINE:
        (folder / name).write_text("{}")
    with zipfile.ZipFile(folder / "python_stdlib.zip", "w") as archive:
        for name in ("json/__init__.py", "unittest/case.py", "encodings/utf_8.py", "encodings/cp850.py"):
            archive.writestr(name, "# source")
    return folder


def test_the_preview_holds_the_app_and_all_its_data(sample, engine, tmp_path):
    out = tmp_path / "out"
    size = preview.write_preview(sample["db"], engine, out, saved=False)
    assert size == sum(path.stat().st_size for path in out.iterdir())
    assert set(json.loads((out / "library.json").read_text())) == {"json/__init__.py", "encodings/utf_8.py"}
    app = json.loads((out / "app.json").read_text())
    assert {"nrlstats/web.py", "nrlstats/schema.sql", "nrlstats/templates/base.html", "flask/app.py"} <= set(app)

    # Built the way preview_worker.js builds it.
    with closing(sqlite3.connect(sample["db"])) as original, closing(sqlite3.connect(":memory:")) as copy:
        copy.executescript(SCHEMA.read_text())
        unpack(copy, json.loads((out / "data.json").read_text(encoding="utf-8")))
        assert sorted(copy.iterdump()) == sorted(original.iterdump())

    page = (out / "index.html").read_text()
    assert "/static/" not in page and 'src="preview.js"' in page
    assert ":root[data-theme=dark]" in (out / "style.css").read_text()
    assert (out / "barlow-400.woff2").read_bytes().startswith(b"wOF2")


def test_a_preview_can_tag_matches_and_fill_in_the_form(sample, engine, tmp_path):
    preview.write_preview(sample["db"], engine, tmp_path / "without", saved=False)
    assert 'href="/real/tag"' in (tmp_path / "without" / "index.html").read_text()
    assert "real/fixtures.csv" not in json.loads((tmp_path / "without" / "app.json").read_text())
    (tmp_path / "fixtures.csv").write_text("results")
    preview.write_preview(sample["db"], engine, tmp_path / "with", tmp_path / "fixtures.csv", saved=False)
    app = json.loads((tmp_path / "with" / "app.json").read_text())
    assert app["real/fixtures.csv"] == "results" and "nrlstats/templates/tag_match.html" in app


def test_recorded_movement_goes_with_the_preview(sample, engine, tmp_path):
    db = tmp_path / "nrl.db"
    shutil.copyfile(sample["db"], db)
    preview.write_preview(db, engine, tmp_path / "without", saved=False)
    assert json.loads((tmp_path / "without" / "motion.json").read_text()) is None
    (tmp_path / "nrl-motion.db").write_bytes(b"moves")
    preview.write_preview(db, engine, tmp_path / "with", saved=False)
    assert base64.b64decode(json.loads((tmp_path / "with" / "motion.json").read_text())) == b"moves"


def test_real_data_is_never_put_in_a_preview(sample, engine, tmp_path):
    with closing(sqlite3.connect(sample["db"])) as original, closing(sqlite3.connect(tmp_path / "real.db")) as real, real:
        original.backup(real)
        real.execute("UPDATE source SET is_sample = 0")
    with pytest.raises(ValueError, match="only made from sample data"):
        preview.write_preview(tmp_path / "real.db", engine, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_wrong_engine_folder_is_explained(sample, tmp_path):
    with pytest.raises(FileNotFoundError, match="not the pyodide package"):
        preview.write_preview(sample["db"], tmp_path, tmp_path / "out")


def test_the_main_pages_are_saved_ready_to_open(sample, engine, tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "SAVED", r"/\?us=(ash|bnk)(&them=(ash|bnk))?|/teams\?season={}")
    preview.write_preview(sample["db"], engine, tmp_path / "out")
    files = {path.name: json.loads(path.read_text(encoding="utf-8")) for path in (tmp_path / "out").glob("pages*.json")}
    assert set(files) == {"pages.json", "pages-ash.json", "pages-bnk.json"}
    assert set(files["pages-ash.json"]) == {"/?us=ash", "/?us=ash&them=bnk"}
    assert "How to beat the" in files["pages-ash.json"]["/?us=ash&them=bnk"]
    assert "/" in files["pages.json"] and len(files["pages.json"]) == 2
