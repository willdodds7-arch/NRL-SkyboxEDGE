// Runs inside preview_worker.js in the Android app. Asks NRL.com for what is new and keeps the answer on the phone,
// with nrlstats/phone.py. The app's files hold the data as it was when the APK was made, and this holds what came after.

const store = () => new Promise((done, failed) => {
  const request = indexedDB.open("nrl", 1);
  request.onupgradeneeded = () => request.result.createObjectStore("kept");
  request.onsuccess = () => done(request.result);
  request.onerror = () => failed(request.error);
});

async function read(name) {
  const db = await store();
  try {
    return await new Promise((done, failed) => {
      const request = db.transaction("kept").objectStore("kept").get(name);
      request.onsuccess = () => done(request.result);
      request.onerror = () => failed(request.error);
    });
  } finally { db.close(); }
}

// All of it or none of it, so an update that is cut off leaves the data from before.
async function write(entries) {
  const db = await store();
  try {
    await new Promise((done, failed) => {
      const change = db.transaction("kept", "readwrite");
      for (const [name, value] of Object.entries(entries)) change.objectStore("kept").put(value, name);
      change.oncomplete = done;
      change.onerror = () => failed(change.error);
      change.onabort = () => failed(change.error);
    });
  } finally { db.close(); }
}

const start = fetch("phone.json").then((found) => found.json());

// What was kept for another version of the app may not fit this one, and this one may be newer.
async function current() {
  const [{ build }, state] = await Promise.all([start, read("state")]);
  return state?.build === build ? state : null;
}

export async function database() {
  try {
    return (await current())?.updated ? await read("database") ?? null : null;
  } catch (problem) {
    console.error(problem);
    return null; // the data that came with the app still works
  }
}

const KEPT = "/phone/kept";

/** `pressed` says that the reader asked for this check. Returns { lines, checked }. `lines` is the new results in words, or null when nothing has changed. */
export async function refresh(python, team, pressed) {
  const laps = [`Python ${Math.round(performance.now())}`]; // how long each part took, for the phone's log
  let last = performance.now();
  const lap = (what) => { laps.push(`${what} ${Math.round(performance.now() - last)}`); last = performance.now(); };
  const { build, kept } = await start;
  const state = await current() ?? { build };
  const folder = state.started ? await read("folder") : Uint8Array.from(atob(kept), (each) => each.charCodeAt(0));
  python.FS.mkdirTree(KEPT);
  python.unpackArchive(folder, "zip", { extractDir: KEPT });
  python.globals.set("kept_folder", KEPT);
  python.globals.set("is_pressed", Boolean(pressed));
  python.runPython(`
import io, urllib.error, zipfile
from js import XMLHttpRequest
from nrlstats import phone

def ask(address):
    """What an address answers. The app passes the question on to NRL.com, see MainActivity.java."""
    request = XMLHttpRequest.new()
    request.open("GET", "/net/" + address.removeprefix("https://"), False)
    try:
        request.send()
    except Exception as problem:
        raise urllib.error.URLError("no connection") from problem
    if request.status >= 400:
        raise urllib.error.HTTPError(address, request.status, request.statusText, {}, None)
    return request.responseText

def folder_now():
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(Path(kept_folder).rglob("*.json")):
            archive.write(path, path.relative_to(kept_folder).as_posix())
    return held.getvalue()

def step(name):
    """The code NRL.com refused with, 0 if it could not be reached, -1 if its answer made no sense, or None if all went well."""
    try:
        phone.fetch(name, kept_folder, ask, pressed=is_pressed)
    except urllib.error.HTTPError as problem:
        return problem.code
    except OSError:
        return 0
    except (ValueError, KeyError, TypeError):
        return -1

def add_to_database():
    lines = phone.apply(kept_folder, "/app/nrl.db", "/phone/work")
    return None if lines is None else json.dumps(lines)

def pages(team):
    return json.dumps(phone.main_pages(create_site("/app/nrl.db", "/app/real").test_client(), "/app/nrl.db", team))
`);
  const bytes = () => { const held = python.globals.get("folder_now")(); const copy = held.toJs(); held.destroy(); return copy; };
  const step = python.globals.get("step");
  lap("folder");
  for (const name of python.runPython("list(phone.STEPS)").toJs()) {
    const refused = step(name);
    lap(name);
    // Kept after each step, so that a check that is cut off carries on from there next time.
    await write({ folder: bytes(), state: { ...state, started: true } });
    if (refused !== undefined && refused !== null) return { refused };
  }
  const lines = JSON.parse(python.globals.get("add_to_database")() ?? "null");
  const checked = Date.now();
  lap("database");
  if (!lines) {
    await write({ folder: bytes(), state: { ...state, started: true, checked } });
    return { lines, checked };
  }
  const pages = JSON.parse(python.globals.get("pages")(team ?? null));
  lap("pages");
  await write({
    folder: bytes(), database: python.FS.readFile("/app/nrl.db"), pages,
    state: { build, started: true, updated: checked, checked },
  });
  lap("saving");
  console.info(`Update, in ms: ${laps.join(", ")}`);
  return { lines, checked };
}
