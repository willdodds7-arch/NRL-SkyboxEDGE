// Runs the Python app away from the page, so the page never freezes.

import { loadPyodide } from "./pyodide.mjs";

const base = new URL("./", import.meta.url).href;
let done = 0;
let total = 0;

// Counts the bytes as they arrive, for the progress bar.
const plainFetch = self.fetch.bind(self);
self.fetch = async (...request) => {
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

async function json(name) {
  const response = await self.fetch(`${base}${name}`);
  if (!response.ok) throw new Error(`${name}: ${response.status}`);
  return response.text();
}

const CRC = Uint32Array.from({ length: 256 }, (_, n) => {
  for (let bit = 0; bit < 8; bit += 1) n = n & 1 ? (n >>> 1) ^ 0xedb88320 : n >>> 1;
  return n;
});

// Python reads its library from a zip file, so put the sources into one, uncompressed.
function zip(files) {
  const text = new TextEncoder();
  const parts = [];
  const index = [];
  let at = 0;
  for (const [path, source] of Object.entries(files)) {
    const name = text.encode(path);
    const bytes = text.encode(source);
    let crc = 0xffffffff;
    for (const byte of bytes) crc = (crc >>> 8) ^ CRC[(crc ^ byte) & 255];
    // Version, flags, method, time, date (1 January 1980), check, sizes, name length, extra length.
    const about = new DataView(new ArrayBuffer(26));
    [[0, 20], [8, 0x21], [22, name.length]].forEach(([place, value]) => about.setUint16(place, value, true));
    [[10, ~crc >>> 0], [14, bytes.length], [18, bytes.length]].forEach(([place, value]) => about.setUint32(place, value, true));
    const local = new Uint8Array(30);
    local.set([0x50, 0x4b, 3, 4]);
    local.set(new Uint8Array(about.buffer), 4);
    const central = new DataView(new ArrayBuffer(46));
    central.setUint32(0, 0x02014b50, true);
    central.setUint16(4, 20, true);
    new Uint8Array(central.buffer).set(new Uint8Array(about.buffer), 6);
    central.setUint32(42, at, true);
    parts.push(local, name, bytes);
    index.push(new Uint8Array(central.buffer), name);
    at += 30 + name.length + bytes.length;
  }
  const end = new DataView(new ArrayBuffer(22));
  const count = index.length / 2;
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, count, true);
  end.setUint16(10, count, true);
  end.setUint32(12, index.reduce((sum, part) => sum + part.length, 0), true);
  end.setUint32(16, at, true);
  return new Blob([...parts, ...index, end.buffer]);
}

async function start() {
  const sizes = await (await plainFetch(`${base}sizes.json`)).json();
  total = Object.values(sizes).reduce((sum, size) => sum + size, 0);
  const rest = Promise.all([json("app.json"), json("data.json"), json("motion.json")]);
  const library = URL.createObjectURL(zip(JSON.parse(await json("library.json"))));
  const python = await loadPyodide({ indexURL: base, stdLibURL: library });
  URL.revokeObjectURL(library);
  const [app, data, motion] = await rest;
  python.globals.set("app_json", app);
  python.globals.set("data_json", data);
  python.globals.set("motion_json", motion);
  python.runPython(`
import base64, json, sqlite3, sys
from pathlib import Path

for name, source in json.loads(app_json).items():
    path = Path("/app", name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
sys.path.insert(0, "/app")

from nrlstats import create_site
from nrlstats.packing import unpack

db = sqlite3.connect("/app/nrl.db")
db.executescript(Path("/app/nrlstats/schema.sql").read_text(encoding="utf-8"))
unpack(db, json.loads(data_json))
db.commit()
db.close()
if movement := json.loads(motion_json):
    Path("/app/nrl-motion.db").write_bytes(base64.b64decode(movement))
del app_json, data_json, motion_json

site = create_site("/app/nrl.db", "/app/real")
real = site.extensions["tagged"]
for app in (site, real):
    app.config["PLAYBOOK_FORGETS"] = True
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
  return { visit: python.globals.get("visit"), bringBack: python.globals.get("bring_back") };
}

const app = start();
app.then(() => postMessage({ ready: true }), (error) => postMessage({ failed: String(error) }));

let broughtBack;
const brought = new Promise((done) => { broughtBack = done; });
self.onmessage = async ({ data: { turn, address, form, kind, docs, lasting } }) => {
  try {
    const { visit, bringBack } = await app;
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
