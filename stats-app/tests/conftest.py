import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nrlstats import create_app
from nrlstats.importer import import_folder
from nrlstats.sample import write_sample


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    """The sample data as a folder of files and as an imported database."""
    folder = tmp_path_factory.mktemp("sample")
    write_sample(folder / "csv")
    result = import_folder(folder / "csv", folder / "nrl.db")
    return {"csv": folder / "csv", "db": folder / "nrl.db", "result": result}


@pytest.fixture
def client(sample):
    return create_app(sample["db"]).test_client()
