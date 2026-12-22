// Stands in for the server in the saved preview: shows the page named after the #.
// The page names must match page_name() in preview.py.

const CHOICES = {
  insights: ["team"],
  leaderboards: ["stat", "by", "mode", "position", "team"],
  players: ["team", "position", "page"],
  matchup: ["us", "them"],
};
const DEFAULTS = { stat: "run_metres", by: "players", mode: "game", page: "1" };
const main = document.getElementById("main");
const files = new Map();

function load(file) {
  if (!files.has(file)) {
    const loading = fetch(file).then((response) => {
      if (!response.ok) throw new Error(`${file}: ${response.status}`);
      return response.json();
    });
    loading.catch(() => files.delete(file)); // so that the next visit tries again
    files.set(file, loading);
  }
  return files.get(file);
}

function say(text) {
  const note = document.createElement("p");
  note.className = "empty";
  note.textContent = text;
  main.replaceChildren(note);
}

let latest = 0;
async function show() {
  const name = location.hash.slice(1) || "home";
  if (name === "main") return; // the "skip to content" link
  const turn = ++latest;
  main.style.opacity = ".5";
  try {
    const where = await load("where.json");
    const page = name in where ? (await load(`pages-${where[name]}.json`))[name] : null;
    if (turn !== latest) return; // another page was asked for meanwhile
    if (page) main.innerHTML = page.html;
    else say("This combination is not in the saved preview. Go back, or pick a page from the menu.");
    document.title = page ? page.title : "Not in the preview";
    for (const link of document.querySelectorAll(".top nav a")) {
      const current = name.split("-")[0] === link.hash.slice(1).split("-")[0];
      link.toggleAttribute("aria-current", current);
    }
    scrollTo(0, 0);
  } catch {
    if (turn === latest) say("The page did not load. Check your connection and try again.");
  }
  main.style.opacity = "";
}

document.addEventListener("submit", (event) => {
  event.preventDefault();
  const { route } = event.target.dataset;
  const values = new FormData(event.target);
  // A team and a position together are only saved for the player list.
  if (route === "leaderboards" && values.get("team") && values.get("position")) {
    values.delete(changed === "team" ? "position" : "team");
  }
  if (route === "leaderboards" && values.get("team")) values.delete("by");
  if (route === "matchup" && values.get("us") === values.get("them")) return;
  const words = [route];
  for (const key of CHOICES[route] ?? []) {
    const value = values.get(key);
    if (value && value !== DEFAULTS[key]) words.push(value);
  }
  location.hash = words.join("-").replace(/[^A-Za-z0-9]+/g, "-");
});

let changed = "";
document.addEventListener("change", (event) => { changed = event.target.name; }, true);
addEventListener("hashchange", show);
if (location.hash) show();
