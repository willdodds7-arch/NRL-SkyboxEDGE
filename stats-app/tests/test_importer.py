import csv
import json
import shutil

import pytest

from nrlstats import create_app
from nrlstats.importer import ImportFailed, import_folder


@pytest.fixture
def folder(sample, tmp_path):
    return shutil.copytree(sample["csv"], tmp_path / "csv")


def edit(folder, name, change):
    path = folder / f"{name}.csv"
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    rows = change(rows) or rows
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, rows[0])
        writer.writeheader()
        writer.writerows(rows)


def test_sample_imports_without_warnings(sample):
    assert sample["result"]["warnings"] == []


@pytest.mark.parametrize("name, column, value, message", [
    ("player_match_stats", "tackles", "-1", "player_match_stats.csv line 2: tackles must be a whole number"),
    ("player_match_stats", "position", "Goalie", "position must be one of"),
    ("player_match_stats", "team_id", "nobody", "did not play in this match"),
    ("player_match_stats", "player_id", "nobody", "unknown player_id"),
    ("matches", "date", "5/3/2026", "must look like 2026-03-05"),
    ("teams", "colour", "red;}", "must look like #1a2b3c"),
])
def test_bad_rows_are_reported_and_nothing_changes(folder, tmp_path, name, column, value, message):
    database = tmp_path / "nrl.db"
    import_folder(folder, database)
    before = database.read_bytes()
    edit(folder, name, lambda rows: rows[0].update({column: value}))
    with pytest.raises(ImportFailed, match=message):
        import_folder(folder, database)
    assert database.read_bytes() == before
    assert [path.name for path in tmp_path.glob("*.importing")] == []


def test_duplicate_rows_are_rejected(folder, tmp_path):
    edit(folder, "player_match_stats", lambda rows: [rows[0], *rows])
    with pytest.raises(ImportFailed, match="duplicate"):
        import_folder(folder, tmp_path / "nrl.db")


def test_real_data_needs_its_terms_checked(folder, tmp_path):
    source = {"name": "Some provider", "is_sample": False}
    (folder / "source.json").write_text(json.dumps(source))
    with pytest.raises(ImportFailed, match="terms_checked"):
        import_folder(folder, tmp_path / "nrl.db")

    source.update(terms_url="https://example.com/terms", terms_checked=True)
    (folder / "source.json").write_text(json.dumps(source))
    import_folder(folder, tmp_path / "nrl.db")
    page = create_app(tmp_path / "nrl.db").test_client().get("/").text
    assert "Sample data." not in page and "Some provider" in page


def test_missing_statistics_show_as_not_recorded(folder, tmp_path):
    def without_line_breaks(rows):
        return [{key: value for key, value in row.items() if key != "line_breaks"} for row in rows]
    edit(folder, "player_match_stats", without_line_breaks)
    result = import_folder(folder, tmp_path / "nrl.db")
    assert any("line_breaks" in warning for warning in result["warnings"])
    client = create_app(tmp_path / "nrl.db").test_client()
    assert "Nobody matches" in client.get("/leaderboards?stat=line_breaks").text
    assert client.get("/players/p001").status_code == 200
    assert client.get("/teams/ash").status_code == 200
