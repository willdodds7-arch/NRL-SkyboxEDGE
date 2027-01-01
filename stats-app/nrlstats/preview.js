// Shows the app's pages in the preview. The main ones are saved in pages*.json, so they open at once.
// preview_worker.js makes the others, with Python, which takes some seconds to load the first time.
// The page's address goes after the #, spelled with letters, digits and hyphens
// only, because that is all the preview's viewer passes on: "/" becomes "-2f".

const encode = (address) => [...new TextEncoder().encode(address)]
  .map((byte) => (/[A-Za-z0-9]/.test(String.fromCharCode(byte)) ? String.fromCharCode(byte)
    : `-${byte.toString(16).padStart(2, "0")}`)).join("");
const decode = (name) => decodeURIComponent(name.replace(/-([0-9a-f]{2})/g, "%$1"));

const STATIC = /^(\/real)?\/static\//; // these files sit beside this one

document.documentElement.classList.add("in-preview"); // where printing is not allowed
const main = document.getElementById("main");
const status = document.createElement("p");
status.className = "note";
status.setAttribute("role", "status");
const bar = document.createElement("progress");
const words = document.createElement("span");
bar.max = 1;
bar.style.cssText = "width: 8rem; margin-right: .6rem; vertical-align: middle; accent-color: var(--bar);";
status.append(bar, words);
status.hidden = true;
main.before(status);
status.classList.add("wrap");

let ready = false; // whether Python has started
let waiting = false; // whether the visitor is waiting for it
let turn = 0;
let asked; // the address of the latest turn
let keepPlace = false;
let slow; // timer for pages that take a while
const places = new Map(); // how far down each address was scrolled
const seen = new Map(); // the latest pages, so that Back does not work them out again

function tell(text, fraction) {
  status.hidden = false;
  words.textContent = text;
  bar.hidden = fraction === undefined;
  if (fraction !== undefined) bar.value = fraction;
}

// Keeps the message in sight when the visitor is far down the page.
function float(on) {
  status.style.cssText = on ? "position: fixed; inset: auto 0 4.5rem; z-index: 9; width: max-content; max-width: calc(100% - 2rem); margin: auto; "
    + "padding: .6rem 1rem; border-radius: 2rem; background: var(--ink); color: var(--page);" : "";
}

const address = () => {
  if (!location.hash.startsWith("#-2f")) return "/";
  try { return decode(location.hash.slice(1)); } catch { return "/"; }
};
let shown = address();

let worker = null;
let docsRead;
const keptDocs = new Promise((done) => { docsRead = done; });

// Loads Python: when a page needs it, or once the first page has been up for a while.
function engine() {
  if (worker) return worker;
  worker = new Worker(window.phone?.worker ?? "preview_worker.js", { type: "module" });
  worker.onerror = () => fail();
  worker.onmessage = answer;
  keptDocs.then((message) => worker.postMessage(message));
  return worker;
}
const SETTLE = 3000;
if (!navigator.connection?.saveData) setTimeout(engine, SETTLE);

// The saved pages. preview.py decides which file each one is in.
const files = new Map();
function savedPages(name) {
  if (!files.has(name)) files.set(name, fetch(name).then((found) => (found.ok ? found.json() : {}), () => { files.delete(name); return {}; }));
  return files.get(name);
}
async function saved(target) {
  // The Android app may have newer data than these files. Then it has its own pages, and Python makes the rest.
  const newer = await window.phone?.pages();
  if (newer) return newer[target];
  const team = target.match(/^\/(?:\?us=|teams\/|antistrat\?\w+=)([\w-]+)/);
  const player = target.match(/^\/players\/([\w-]+)/);
  if (player) return (await savedPages(`players-${player[1].slice(-2)}.json`))[target];
  if (/^\/draw\b/.test(target)) return (await savedPages("draw.json"))[target];
  if (!team && !/^\/(\?|$|(teams|players|season|insights|matchup|leaderboards|conditions)\b)/.test(target)) return undefined;
  return (await savedPages(team ? `pages-${team[1]}.json` : "pages.json"))[target];
}
// A team's file starts loading as soon as a finger or pointer is on its link.
for (const kind of ["pointerover", "touchstart"]) {
  document.addEventListener(kind, (event) => {
    const target = event.target.closest?.("a")?.getAttribute("href");
    if (target?.startsWith("/")) saved(target);
  }, { passive: true });
}

function answer({ data }) {
  if (saves.has(data.turn)) {
    const { done, failed } = saves.get(data.turn);
    saves.delete(data.turn);
    forgetReal();
    if (data.failed || data.refused) failed(new Error(data.refused || "the app could not read it"));
    else store(data.tagged).then(done, failed);
    return;
  }
  if (data.tagged) store(data.tagged).catch(() => { tell("This change could not be kept, so it will be lost when you leave. Reload the page and try again."); });
  if (data.progress !== undefined && !ready) {
    if (waiting) tell(data.progress < 1 ? "Loading. Only slow the first time." : "Nearly there.", data.progress);
  } else if (data.ready) {
    ready = true;
    if (waiting) ask();
  } else if (data.failed) {
    if (!ready) { broken = true; if (waiting) fail(); }
    else if (data.turn === turn) { settle(); tell("That page did not open. Go back and try another."); }
    console.error(data.failed);
  } else if (data.turn === turn) {
    if (data.moved && data.moved !== address()) go(data.moved);
    else {
      keep(asked, data.html);
      draw(data.html);
    }
  }
}

// Tagged matches are kept in the page's own database, one document for each, because the app
// inside the browser forgets everything. Nothing is written until what is already there has been read.
let shelf = null;
let saveCount = 0;
const saves = new Map(); // saves from the tagging page that wait for the worker
const owed = new Map(); // changes that the database does not have yet: a match, or null once it is deleted
let writing = Promise.resolve(); // writes go one after another

(async () => {
  let docs = [], reading = true;
  const read = async () => {
    const kept = (await window.claude?.use("db"))?.collection("tagged");
    while (kept && reading) {
      const found = await kept.get();
      docs = found.docs.map((each) => each.data());
      if (!found.metadata?.fromCache) return kept;
      // Only a copy from an earlier visit, which can be out of date. Show it, but never write over the real one.
      await new Promise((done) => { setTimeout(done, 1000); });
    }
    return null;
  };
  try {
    shelf = await Promise.race([read(),
      new Promise((_, late) => { setTimeout(() => late(new Error("The database did not answer")), 15000); })]);
  } catch (problem) { console.error(problem); }
  reading = false;
  docsRead({ docs: JSON.stringify(docs), lasting: Boolean(shelf) });
})();

function store(changes) {
  if (!shelf) return Promise.resolve(); // the tagging pages say that nothing can be kept
  for (const [name, doc] of Object.entries(changes)) owed.set(name, doc);
  const written = writing.then(async () => {
    for (const [name, doc] of [...owed]) {
      await (doc ? shelf.doc(name).set(doc) : shelf.doc(name).delete());
      if (owed.get(name) === doc) owed.delete(name);
    }
  });
  writing = written.catch(() => {});
  return written;
}

// The tagging page calls this to save. It is done once the database has the match.
window.saveTagged = (target, doc) => new Promise((done, failed) => {
  saveCount += 1;
  const name = `save ${saveCount}`;
  saves.set(name, { done, failed });
  forgetReal();
  engine().postMessage({ turn: name, address: target, form: JSON.stringify(doc), kind: "application/json" });
});
const forgetReal = () => { for (const name of [...seen.keys()]) if (name.startsWith("/real")) seen.delete(name); };

let broken = false; // Python did not start
function fail() {
  broken = true;
  if (!waiting) return; // the saved pages work without it
  settle();
  tell("This page could not start in this browser. Go back, and the pages for picking a team still work. For the rest, update the browser, or try another one.");
}

function settle() {
  clearTimeout(slow);
  waiting = false;
  float(false);
  main.style.opacity = "";
  status.hidden = true;
}

// Saves a form. The worker answers with the page that follows and its address.
function send(target, form) {
  if (!ready) return;
  turn += 1;
  asked = address();
  seen.clear(); // a saved form can change any page
  engine().postMessage({ turn, address: target, form });
}

function keep(name, html) {
  seen.delete(name);
  seen.set(name, html);
  if (seen.size > 20) seen.delete(seen.keys().next().value);
}

async function ask() {
  turn += 1;
  const mine = turn;
  asked = address();
  if (seen.has(asked)) {
    draw(seen.get(asked));
    return;
  }
  const page = await saved(asked);
  if (mine !== turn) return; // the visitor has moved on
  if (page) {
    draw(page);
    return;
  }
  main.style.opacity = ".5";
  waiting = true;
  engine();
  if (broken) fail();
  if (!ready) {
    if (!broken) { tell("Loading. Only slow the first time.", 0); float(true); }
    return;
  }
  clearTimeout(slow);
  slow = setTimeout(() => { tell("Working it out…"); float(true); }, 500);
  worker.postMessage({ turn, address: asked });
}

function draw(html) {
  // Fades from one page to the next where the browser can. The fade starts a little later, and by then the visitor may have
  // asked for another page. Drawing this one would end the wait for that one, and it would never come.
  const mine = turn;
  if (document.startViewTransition && !document.hidden) document.startViewTransition(() => { if (mine === turn) put(html); });
  else put(html);
}

function put(html) {
  const page = new DOMParser().parseFromString(html, "text/html");
  document.title = page.title;
  settle();
  main.replaceChildren(...page.getElementById("main").childNodes);
  document.querySelector(".top nav").replaceChildren(...page.querySelector(".top nav").childNodes);
  const footer = page.querySelector("body > footer");
  if (footer) document.querySelector("body > footer")?.replaceChildren(...footer.childNodes);
  const sheets = [...page.querySelectorAll("link[rel=stylesheet]")]
    .map((link) => link.getAttribute("href").replace(STATIC, ""));
  for (const name of sheets) {
    if (!document.querySelector(`link[href="${name}"]`)) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.setAttribute("href", name);
      document.head.append(link);
    }
  }
  for (const link of document.querySelectorAll("link[rel=stylesheet]")) {
    link.disabled = !sheets.includes(link.getAttribute("href"));
  }
  // Scripts that only some pages need. Each is loaded once, and told of later pages by the event.
  for (const script of page.querySelectorAll("head script[src]")) {
    const name = script.getAttribute("src").replace(STATIC, "");
    if (document.querySelector(`script[src="${name}"]`)) continue;
    const copy = document.createElement("script");
    copy.async = false;
    copy.setAttribute("src", name);
    document.head.append(copy);
  }
  document.dispatchEvent(new Event("drawn"));
  document.querySelector(".tip")?.setAttribute("hidden", "");
  shown = address();
  if (!keepPlace) scrollTo(0, places.get(shown) ?? 0);
  keepPlace = false;
}

function go(target) {
  places.set(shown, scrollY);
  places.delete(target); // a new visit starts at the top, only Back returns to a place
  const name = `#${encode(target)}`;
  if (location.hash === name) ask();
  else location.hash = name;
}

document.addEventListener("click", (event) => {
  const target = event.target.closest?.("a")?.getAttribute("href");
  if (!target || !(target.startsWith("/") || target.startsWith("?"))) return;
  event.preventDefault();
  go(target.startsWith("?") ? address().split("?")[0] + target : target);
});

document.addEventListener("submit", (event) => {
  event.preventDefault();
  const chosen = new URLSearchParams(new FormData(event.target));
  if (event.target.method === "post") {
    send(event.target.getAttribute("action"), chosen.toString());
    return;
  }
  for (const [name, value] of [...chosen]) if (!value) chosen.delete(name);
  keepPlace = true;
  go(`${address().split("?")[0]}${chosen.size ? "?" : ""}${chosen}`);
});

addEventListener("hashchange", () => {
  if (location.hash === "#main") return; // the "skip to content" link
  ask();
});
// Opens on the visitor's own team when app.js has kept one.
try { if (address() === "/" && localStorage.team) history.replaceState(null, "", `#${encode(`/?us=${localStorage.team}`)}`); } catch { /* storage is blocked */ }
if (address() !== "/") ask();
