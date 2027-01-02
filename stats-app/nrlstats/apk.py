"""Wraps a saved preview (preview.py) in an Android app: one APK file that installs on a phone and works without the internet.

The phone runs the same pages and the same Python as the preview, in Android's own web viewer, and asks NRL.com for
new data by itself (phone.py). The APK holds the whole database, so whoever is given the file is given the data.

Android's usual build tool, Gradle, needs downloads from dl.google.com, which the machine that does the weekly
update cannot reach. The app is one small class, so this calls the tools Gradle would call.
"""

import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from contextlib import closing
from pathlib import Path

from .phone import bundle, mark_seen

ANDROID = Path(__file__).resolve().parent.parent / "android"
PROGRAMS = {"aapt2": "aapt", "zipalign": "zipalign", "apksigner": "apksigner", "javac": "openjdk-21-jdk-headless", "keytool": "openjdk-21-jdk-headless"}
# {file: (address, SHA-256)}. Android 14 itself, to compile against (aapt2 from Ubuntu 24.04 cannot read a newer one), and Google's compiler for Android.
DOWNLOADS = {
    "android-14.jar": ("https://repo1.maven.org/maven2/org/robolectric/android-all/14-robolectric-10818077/android-all-14-robolectric-10818077.jar",
                       "6be2218c6a53fe3c57bc22ebdc723edcb7270a8a6f187545708aa5c0ed813977"),
    "r8-8.7.18.jar": ("https://storage.googleapis.com/r8-releases/raw/8.7.18/r8.jar",
                      "badba8e0fd96dc9f41f53a0686f20fc08f1172a9816461fec13b6635b7c883fa"),
}
OLDEST, TARGET = "29", "35"  # Android 10 and Android 15
KEY_NAME = "nrl-match-prep"
KEY_PASSWORD = "nrl-match-prep"  # not a secret: whoever has the key file can sign, so the file is what to look after


class BuildFailed(Exception):
    pass


def write_apk(preview, db_path, kept, tools, key, target, stand_in=None):
    """`preview` is the folder from write_preview, `kept` the folder of NRL.com's answers that the database was made from, `tools` a folder that keeps the downloads, and `key` the file to
    sign with, which is made if there is none. A phone only updates an app when the new APK has the same
    key as the old one, so keep that file, and keep it private.
    `stand_in` is for tests only: an http address that answers in place of NRL.com. Such a build can also be driven from a computer.
    Returns the size in bytes."""
    preview, tools, key, target = Path(preview), Path(tools), Path(key), Path(target)
    missing = sorted({package for program, package in PROGRAMS.items() if not shutil.which(program)})
    if missing:
        raise BuildFailed(f"First install the build tools: sudo apt install {' '.join(missing)}")
    android, compiler = (_download(name, tools) for name in DOWNLOADS)
    if not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True)
        _run("keytool", "-genkeypair", "-keystore", key, "-storetype", "PKCS12", "-storepass", KEY_PASSWORD, "-alias", KEY_NAME,
             "-keyalg", "RSA", "-keysize", "4096", "-validity", "18250", "-dname", "CN=NRL match prep")
        key.chmod(0o600)

    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        site = work / "assets" / "site"
        shutil.copytree(preview, site)
        for script in ("app_start.js", "phone_data.js"):
            shutil.copyfile(ANDROID / script, site / script)
        version = int(time.time() // 60)  # a phone refuses an APK whose number is lower than the installed one, so count the minutes
        (site / "phone.json").write_text(json.dumps({"build": version, "kept": base64.b64encode(_start(kept, db_path, work)).decode()}), encoding="utf-8")
        front = (site / "index.html").read_text(encoding="utf-8")
        if "<head>" not in front:
            raise BuildFailed(f"{preview} is not a saved preview")
        (site / "index.html").write_text(front.replace("<head>", '<head>\n  <script src="app_start.js"></script>', 1), encoding="utf-8")

        _run("aapt2", "compile", "--dir", ANDROID / "res", "-o", work / "res.zip")
        manifest, changes = (ANDROID / "AndroidManifest.xml").read_text(encoding="utf-8"), []
        if stand_in:
            manifest = manifest.replace("<application ", '<application android:usesCleartextTraffic="true" ')
            (work / "test" / "values").mkdir(parents=True)
            (work / "test" / "values" / "values.xml").write_text(f'<resources><string name="sources">{stand_in}</string></resources>', encoding="utf-8")
            _run("aapt2", "compile", "--dir", work / "test", "-o", work / "test.zip")
            changes = ["--debug-mode", "-R", work / "test.zip"]
        (work / "AndroidManifest.xml").write_text(manifest, encoding="utf-8")
        _run("aapt2", "link", *changes, "-I", android, "--manifest", work / "AndroidManifest.xml", "-A", work / "assets", "--java", work / "java",
             "--min-sdk-version", OLDEST, "--target-sdk-version", TARGET,
             "--version-code", version, "--version-name", _data_date(db_path), "-o", work / "app.apk", work / "res.zip")
        sources = [*(ANDROID / "java").rglob("*.java"), *(work / "java").rglob("*.java")]
        _run("javac", "-nowarn", "-encoding", "UTF-8", "--release", "8", "-Xlint:-options", "-classpath", android, "-d", work / "classes", *sources)
        _run("java", "-cp", compiler, "com.android.tools.r8.D8", "--release", "--min-api", OLDEST, "--lib", android, "--output", work,
             *(work / "classes").rglob("*.class"))
        with zipfile.ZipFile(work / "app.apk", "a", zipfile.ZIP_DEFLATED) as apk:
            apk.write(work / "classes.dex", "classes.dex")
        _run("zipalign", "-p", "4", work / "app.apk", work / "aligned.apk")
        _run("apksigner", "sign", "--ks", key, "--ks-pass", f"pass:{KEY_PASSWORD}", "--ks-key-alias", KEY_NAME, "--v4-signing-enabled", "false",
             "--out", work / "signed.apk", work / "aligned.apk")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(work / "signed.apk", target)
    return target.stat().st_size


def _start(kept, db_path, work):
    """What the phone needs to carry on from this data by itself, see phone.py."""
    copy = work / "kept"
    copy.mkdir()
    with zipfile.ZipFile(io.BytesIO(bundle(kept, db_path))) as archive:
        archive.extractall(copy)
    mark_seen(copy, db_path, work / "csv")
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(copy.rglob("*.json")):
            archive.write(path, path.relative_to(copy).as_posix())
    return held.getvalue()


def _data_date(db_path):
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute("SELECT imported_at FROM source").fetchone()[0][:10].replace("-", ".")


def _download(name, folder):
    address, expected = DOWNLOADS[name]
    path = folder / name
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        with urllib.request.urlopen(address) as response, part.open("wb") as file:
            shutil.copyfileobj(response, file)
        part.replace(path)
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            raise BuildFailed(f"{path} is not the file expected from {address}. Delete it and try again")
    return path


def _run(*command):
    done = subprocess.run([str(part) for part in command], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C.UTF-8"})
    if done.returncode:
        raise BuildFailed(f"{command[0]} failed:\n{done.stdout}{done.stderr}")
