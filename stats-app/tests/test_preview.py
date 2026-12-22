import json
import sqlite3
import zipfile
from contextlib import closing

import pytest

from nrlstats import preview
from nrlstats.importer import SCHEMA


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
    size = preview.write_preview(sample["db"], engine, out)
    assert size == sum(path.stat().st_size for path in out.iterdir())
    assert set(json.loads((out / "library.json").read_text())) == {"json/__init__.py", "encodings/utf_8.py"}
    app = json.loads((out / "app.json").read_text())
    assert {"nrlstats/web.py", "nrlstats/schema.sql", "nrlstats/templates/base.html", "flask/app.py"} <= set(app)

    # Built the way preview_worker.js builds it.
    with closing(sqlite3.connect(sample["db"])) as original, closing(sqlite3.connect(":memory:")) as copy:
        copy.executescript(SCHEMA.read_text())
        for table, rows in json.loads((out / "data.json").read_text()).items():
            if rows:
                copy.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)
        assert sorted(copy.iterdump()) == sorted(original.iterdump())

    page = (out / "index.html").read_text()
    assert "/static/" not in page and 'src="preview.js"' in page
    assert ":root[data-theme=dark]" in (out / "style.css").read_text()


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
