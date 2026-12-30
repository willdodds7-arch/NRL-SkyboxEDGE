import shutil
import zipfile

import pytest

from nrlstats import apk
from nrlstats.apk import BuildFailed, write_apk

NEEDED = all(shutil.which(program) for program in apk.PROGRAMS)


def test_a_missing_build_tool_is_named(sample, tmp_path, monkeypatch):
    monkeypatch.setattr(apk.shutil, "which", lambda program: None if program == "aapt2" else program)
    with pytest.raises(BuildFailed, match="sudo apt install aapt$"):
        write_apk(tmp_path, sample["db"], tmp_path, tmp_path, tmp_path / "key", tmp_path / "app.apk")


def test_a_changed_download_is_not_used(tmp_path):
    name = next(iter(apk.DOWNLOADS))
    (tmp_path / name).write_text("something else")
    with pytest.raises(BuildFailed, match="not the file expected"):
        apk._download(name, tmp_path)


@pytest.mark.skipif(not NEEDED or not all((apk.ANDROID.parent / "data" / "android-tools" / name).exists() for name in apk.DOWNLOADS),
                    reason="needs the Android build tools, which `manage.py apk` downloads")
def test_the_apk_holds_the_preview_and_keeps_its_key(sample, tmp_path, monkeypatch):
    monkeypatch.setattr(apk, "_start", lambda *_: b"what the phone starts from")  # needs real answers, see test_phone.py
    preview = tmp_path / "preview"
    preview.mkdir()
    (preview / "index.html").write_text("<!doctype html><html><head><title>x</title></head></html>")
    (preview / "data.json").write_text("{}")
    tools, key, out = apk.ANDROID.parent / "data" / "android-tools", tmp_path / "key.p12", tmp_path / "app.apk"
    assert write_apk(preview, sample["db"], tmp_path, tools, key, out) == out.stat().st_size
    with zipfile.ZipFile(out) as archive:
        assert {"classes.dex", "AndroidManifest.xml", "assets/site/data.json", "assets/site/app_start.js", "assets/site/phone_data.js", "assets/site/phone.json"} <= set(archive.namelist())
        assert b'<head>\n  <script src="app_start.js"></script>' in archive.read("assets/site/index.html")
    first = key.read_bytes()
    write_apk(preview, sample["db"], tmp_path, tools, key, out)
    assert key.read_bytes() == first
