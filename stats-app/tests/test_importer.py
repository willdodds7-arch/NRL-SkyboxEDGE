import csv
import json
import shutil
import sqlite3
from contextlib import closing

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


def only_rounds(sample, target, rounds, season="2026"):
    """A folder with just these rounds of one season, and the teams and players."""
    shutil.copytree(sample["csv"], target)
    ids = set()

    def pick(rows):
        chosen = [r for r in rows if r["season"] == season and int(r["round"]) in rounds]
        ids.update(r.get("match_id") for r in chosen)
        return chosen
    edit(target, "matches", pick)
    edit(target, "byes", pick)
    edit(target, "player_match_stats", lambda rows: [r for r in rows if r["match_id"] in ids])
    return target


def tables(database):
    with sqlite3.connect(database) as db:
        return {name: sorted(db.execute(f"SELECT * FROM {name}"))
                for name in ("teams", "players", "matches", "byes", "player_match_stats")}


def test_adding_a_week_equals_importing_it_all_at_once(sample, tmp_path):
    import_folder(only_rounds(sample, tmp_path / "both", {1, 2}), tmp_path / "both.db")
    import_folder(only_rounds(sample, tmp_path / "one", {1}), tmp_path / "weekly.db")
    second = only_rounds(sample, tmp_path / "two", {2})
    (second / "teams.csv").unlink()
    (second / "players.csv").unlink()
    result = import_folder(second, tmp_path / "weekly.db", add=True)
    assert result["counts"]["matches"] == 8
    assert tables(tmp_path / "weekly.db") == tables(tmp_path / "both.db")
    # Adding the same week again changes nothing.
    import_folder(second, tmp_path / "weekly.db", add=True)
    assert tables(tmp_path / "weekly.db") == tables(tmp_path / "both.db")


def test_a_corrected_match_replaces_its_old_line_up(sample, tmp_path):
    week = only_rounds(sample, tmp_path / "week", {1})
    import_folder(week, tmp_path / "nrl.db")
    before = tables(tmp_path / "nrl.db")["player_match_stats"]
    removed = {}

    def drop_first(rows):
        removed.update(rows[0])
        return rows[1:]
    edit(week, "player_match_stats", drop_first)
    import_folder(week, tmp_path / "nrl.db", add=True)
    after = tables(tmp_path / "nrl.db")["player_match_stats"]
    gone = set(before) - set(after)
    assert [row[:2] for row in gone] == [(removed["match_id"], removed["player_id"])]


def test_new_events_replace_only_those_of_their_own_match(sample, tmp_path):
    folders = [only_rounds(sample, tmp_path / name, {1}) for name in ("first", "second")]
    with (folders[0] / "matches.csv").open(newline="", encoding="utf-8") as handle:
        one, other = list(csv.DictReader(handle))[:2]

    def events(folder, rows):
        lines = [f"{match['match_id']},{number},{clock},Error,,{match['home_team_id']},," for match, number, clock in rows]
        (folder / "match_events.csv").write_text("\n".join(["match_id,number,clock,type,detail,team_id,player_id,other_player_id", *lines]), encoding="utf-8")
    events(folders[0], [(one, 1, 10), (one, 2, 20), (other, 1, 30)])
    events(folders[1], [(one, 1, 15)])
    import_folder(folders[0], tmp_path / "nrl.db")
    import_folder(folders[1], tmp_path / "nrl.db", add=True)
    with closing(sqlite3.connect(tmp_path / "nrl.db")) as db:
        found = set(db.execute("SELECT match_id, number, clock FROM match_events"))
    assert found == {(one["match_id"], 1, 15), (other["match_id"], 1, 30)}


def test_real_data_is_never_added_to_sample_data(folder, tmp_path):
    import_folder(folder, tmp_path / "nrl.db")
    (folder / "source.json").write_text(json.dumps({
        "name": "Some provider", "is_sample": False,
        "terms_url": "https://example.com/terms", "terms_checked": True}))
    with pytest.raises(ImportFailed, match="cannot be added"):
        import_folder(folder, tmp_path / "nrl.db", add=True)


def test_adding_needs_something_to_add_to(folder, tmp_path):
    with pytest.raises(ImportFailed, match="no data to add to"):
        import_folder(folder, tmp_path / "nrl.db", add=True)


def test_missing_statistics_show_as_not_recorded(folder, tmp_path):
    def without_line_breaks(rows):
        return [{key: value for key, value in row.items() if key != "line_breaks"} for row in rows]
    edit(folder, "player_match_stats", without_line_breaks)
    result = import_folder(folder, tmp_path / "nrl.db")
    assert any("line_breaks" in warning for warning in result["warnings"])
    client = create_app(tmp_path / "nrl.db").test_client()
    page = client.get("/leaderboards?stat=line_breaks")  # a statistic nobody recorded is not offered, so the usual one shows
    assert page.status_code == 200
    assert 'value="line_breaks"' not in page.text and 'value="run_metres" selected' in page.text
    assert client.get("/players/p001").status_code == 200
    assert client.get("/teams/ash").status_code == 200
