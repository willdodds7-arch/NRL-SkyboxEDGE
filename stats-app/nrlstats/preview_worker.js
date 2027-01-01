// Runs the Python app away from the page, so the page never freezes.

import { loadPyodide } from "./pyodide.mjs";

const base = new URL("./", import.meta.url).href;
let done = 0;
let total = 0;

// Counts the bytes as they arrive, for the progress bar.
const plainFetch = self.fetch.bind(self);
const LIBRARY = `${base}library.zip`; // Python's standard library, which Pyodide fetches from here once it is unpacked
let library;
self.fetch = async (...request) => {
  if (String(request[0]?.url ?? request[0]) === LIBRARY) { mark("library asked"); return new Response(library); }
  const response = await plainFetch(...request);
  if (!response.ok || !response.body) return response;
  const counted = response.body.pipeThrough(new TransformStream({
    transform(chunk, controller) {
      done += chunk.byteLength;
      if (total) postMessage({ progress: Math.min(done / total, 1) });
      controller.enqueue(chunk);
    },
  }));
  return new Response(counted, { status: response.status, headers: response.headers });
};

// A file that preview.py compressed and wrote as text. Gives its bytes, or null when there is nothing to send.
async function unpacked(name) {
  const response = await self.fetch(`${base}${name}`);
  if (!response.ok) throw new Error(`${name}: ${response.status}`);
  const text = await response.json();
  if (!text) return null;
  const raw = atob(text);
  const bytes = new Uint8Array(raw.length);
  for (let at = 0; at < raw.length; at += 1) bytes[at] = raw.charCodeAt(at);
  // Without a Blob: on Android the browser can stop answering for those, and the app then waited for good.
  return new Response(new Response(bytes).body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
}

// The Android app names one more script in this one's address, which has newer data than the files here. See android/phone_data.js.
const extra = new URL(self.location.href).searchParams.get("with");

const marks = self.marks = []; // how far the start has come, for the phone tests
const mark = (what) => { marks.push(`${what} ${Math.round(performance.now())}`); };
for (const name of ["compile", "compileStreaming", "instantiate", "instantiateStreaming"]) {
  const real = WebAssembly[name];
  WebAssembly[name] = (...given) => {
    mark(`${name} begins`);
    const answer = real.apply(WebAssembly, given);
    answer.then(() => mark(`${name} ends`), (problem) => mark(`${name} fails ${problem}`));
    return answer;
  };
}

// On Android the browser sometimes never finishes starting Python right after a reload, though a second try works.
const LATE = 20000;
async function loadPython() {
  const load = () => loadPyodide({ indexURL: base, stdLibURL: LIBRARY });
  const first = load();
  const late = await Promise.race([first.then(() => false), new Promise((done) => { setTimeout(done, LATE, true); })]);
  if (!late) return first;
  console.warn(`Python has not started in ${LATE} ms, so starting it again. ${marks.join(", ")}`);
  return Promise.race([first, load()]);
}

async function start() {
  const phone = extra ? await import(`./${extra}`) : null;
  const newer = await phone?.database();
  const sizes = await (await plainFetch(`${base}sizes.json`)).json();
  total = Object.values(sizes).reduce((sum, size) => sum + size, 0);
  const rest = Promise.all([unpacked("app.json"), newer ?? unpacked("data.json"), unpacked("motion.json")]);
  library = await unpacked("library.json");
  const python = await loadPython();
  mark("python");
  library = null;
  const [app, data, motion] = await rest;
  mark("files");
  python.unpackArchive(app, "zip", { extractDir: "/app" });
  python.FS.writeFile("/app/nrl.db", new Uint8Array(data));
  python.globals.set("is_finished", Boolean(newer));
  if (motion) python.FS.writeFile("/app/nrl-motion.db", new Uint8Array(motion));
  python.runPython(`
import json, sys
from pathlib import Path

sys.path.insert(0, "/app")

from jinja2 import FileSystemBytecodeCache
from nrlstats import create_site
from nrlstats.packing import TEMPLATES, finish

if not is_finished:
    finish("/app/nrl.db", Path("/app/nrlstats/schema.sql").read_text(encoding="utf-8"))
templates = Path("/app", TEMPLATES)
site = create_site("/app/nrl.db", "/app/real")
real = site.extensions["tagged"]
for app in (site, real):
    app.config["PLAYBOOK_FORGETS"] = True
    if templates.exists():
        app.jinja_env.bytecode_cache = FileSystemBytecodeCache(str(templates))
real.config["NO_YOUTUBE"] = True  # the preview's viewer only shows files that come with it
store = real.extensions["store"]
client = site.test_client()
kept = {}  # what the page already has of the tagged matches

def tagged_changes():
    """The matches that changed since this was last asked, for the page to keep. None means removed."""
    latest = {doc["id"]: doc for doc in store.all()}
    found = {name: doc for name, doc in latest.items() if kept.get(name) != doc}
    found.update({name: None for name in kept if name not in latest})
    kept.clear()
    kept.update(latest)
    return found

def bring_back(docs, lasting):
    """Puts back the tagged matches that the page has kept, and says whether it can keep more."""
    real.config["TAGS_FORGET"] = not lasting
    for doc in json.loads(docs):
        try:
            store.put(doc)
        except (ValueError, KeyError, TypeError):
            continue  # left where the page keeps it, and not shown
    tagged_changes()

def visit(address, form=None, kind="application/x-www-form-urlencoded"):
    if form is None:
        return json.dumps({"html": client.get(address, follow_redirects=True).text})
    page = client.post(address, data=form, content_type=kind, follow_redirects=True)
    answer = {"tagged": tagged_changes()}
    if kind == "application/json":
        return json.dumps({**answer, "refused": None if page.status_code == 200 else (page.json or {}).get("problem", "it was refused")})
    return json.dumps({**answer, "html": page.text, "moved": page.request.root_path + page.request.full_path.rstrip("?")})
`);
  return { visit: python.globals.get("visit"), bringBack: python.globals.get("bring_back"), refresh: ({ team, pressed }) => phone.refresh(python, team, pressed) };
}

const app = start();
app.then(() => { mark("ready"); postMessage({ ready: true }); }, (error) => postMessage({ failed: String(error) }));

let broughtBack;
const brought = new Promise((done) => { broughtBack = done; });
self.onmessage = async ({ data: { turn, address, form, kind, docs, lasting, refresh } }) => {
  mark(`told ${turn ?? (docs ? "docs" : "refresh")}`);
  try {
    const { visit, bringBack, refresh: ask } = await app;
    if (refresh) {
      postMessage({ refreshed: await ask(refresh) });
      return;
    }
    if (docs) {
      bringBack(docs, lasting);
      broughtBack();
      return;
    }
    if (address.startsWith("/real")) await brought;
    postMessage({ turn, ...JSON.parse(kind ? visit(address, form, kind) : visit(address, form)) });
  } catch (error) {
    postMessage({ turn, failed: String(error) });
  }
};
