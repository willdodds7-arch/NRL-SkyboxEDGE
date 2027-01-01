// Runs before the app's own scripts, only in the Android app. Gives the page what a Claude artifact gives it,
// and keeps the phone's status bar in step with light and dark mode.

{ // a block, so that these names stay out of the way of the other scripts
  // The place where preview.js keeps tagged matches. Here it is this phone's own storage.
  const shelf = (name) => {
    const start = `${name}/`;
    const names = () => Object.keys(localStorage).filter((key) => key.startsWith(start));
    return {
      get: async () => ({ docs: names().map((key) => ({ data: () => JSON.parse(localStorage[key]) })), metadata: { fromCache: false } }),
      doc: (id) => ({
        set: async (doc) => { localStorage.setItem(start + id, JSON.stringify(doc)); },
        delete: async () => { localStorage.removeItem(start + id); },
      }),
    };
  };
  window.claude = { use: async (what) => (what === "db" ? { collection: shelf } : undefined) };

  const matchPhone = () => {
    const light = document.documentElement.dataset.theme === "light";
    window.Phone?.setLight(light, light ? "#e6e6e8" : "#111112"); // --page in style.css
  };
  new MutationObserver(matchPhone).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  matchPhone();

  // Newer data than the APK came with. phone_data.js fetches it and keeps it in the same place.
  const WORKER = "preview_worker.js?with=phone_data.js";
  const AGAIN = 15 * 60 * 1000; // leave NRL.com alone for this long after a check
  const REFUSED = 24 * 60 * 60 * 1000; // and for this long once it says no
  const SETTLE = 5000; // lets the first page open before a check starts

  // Android's web viewer sometimes never answers a read that comes right after a reload, though the same read a moment later
  // works. So this asks again, and takes the first answer, good or bad.
  const AGAIN_AFTER = [0, 2000, 6000, 14000, 30000];
  const persist = (ask) => {
    let answered = false;
    return Promise.race(AGAIN_AFTER.map((wait) => new Promise((done, failed) => {
      setTimeout(() => {
        if (answered) return;
        if (wait) console.warn(`The phone's storage has not answered in ${wait} ms, so asking again`);
        ask().finally(() => { answered = true; }).then(done, failed);
      }, wait);
    })));
  };
  const read = (...names) => persist(() => new Promise((done, failed) => {
    const request = indexedDB.open("nrl", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("kept");
    request.onerror = () => failed(request.error);
    request.onsuccess = () => {
      const kept = request.result.transaction("kept").objectStore("kept");
      const found = names.map((name) => kept.get(name));
      kept.transaction.oncomplete = () => { request.result.close(); done(found.map((each) => each.result)); };
      kept.transaction.onerror = kept.transaction.onabort = () => failed(kept.transaction.error);
    };
  }));
  const newer = Promise.all([read("state", "pages"), fetch("phone.json").then((found) => found.json())])
    .then(([[state, pages], { build }]) => (state?.build === build && state.updated ? pages : null))
    .catch((problem) => { console.error(problem); return null; });
  window.phone = { worker: WORKER, pages: () => newer };

  const note = document.createElement("p");
  note.className = "note wrap";
  note.style.cssText = "display: flex; flex-wrap: wrap; align-items: center; gap: .6rem;";
  note.setAttribute("role", "status");
  const words = document.createElement("span");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "button";
  note.append(words, button);
  const say = (text, action, press) => {
    words.textContent = text;
    button.hidden = !action;
    button.textContent = action ?? "";
    button.onclick = press;
  };
  const clock = (when) => new Date(when).toLocaleString("en-AU", { weekday: "short", hour: "numeric", minute: "2-digit" });

  // Shown over the page once there is something new. Nothing changes under the reader until it is pressed.
  const news = document.createElement("button");
  news.type = "button";
  news.hidden = true;
  news.style.cssText = "position: fixed; inset: auto 0 calc(4.5rem + env(safe-area-inset-bottom)); z-index: 9; width: max-content; max-width: calc(100% - 2rem); min-height: 3rem; "
    + "margin: auto; padding: .6rem 1.2rem; border: 0; border-radius: 2rem; background: var(--ink); color: var(--page); font: inherit; font-weight: 600;";
  news.onclick = () => location.reload();

  let checking = null;
  let waiting = false; // whether there is new data that the page does not show yet
  const isTagging = () => location.hash.startsWith("#-2freal"); // a reload would lose the place in the video
  const finish = () => { checking?.terminate(); checking = null; };
  const later = (key, wait) => { localStorage.setItem("askAfter", String(Date.now() + wait)); if (key) localStorage.setItem("checked", String(key)); };
  const rest = () => {
    const last = Number(localStorage.getItem("checked"));
    say(last ? `Last checked with NRL.com ${clock(last)}.` : "Not checked with NRL.com yet.", "Check now", () => check(true));
  };

  function check(pressed) {
    if (checking || waiting || !pressed && Date.now() < Number(localStorage.getItem("askAfter"))) return;
    say("Checking NRL.com for anything new…");
    checking = new Worker(WORKER, { type: "module" });
    const failed = (problem) => {
      console.error(problem);
      finish();
      later(null, AGAIN);
      say("The check for new data did not work. You still have the data from before.", "Try again", () => check(true));
    };
    checking.onerror = failed;
    checking.onmessage = ({ data }) => {
      if (data.failed) failed(data.failed);
      if (!data.refreshed) return;
      finish();
      const { lines, checked, refused } = data.refreshed;
      if (refused === 403) {
        later(null, REFUSED);
        say("NRL.com refused to send new data. You still have the data from before, and the app will ask again tomorrow.");
      } else if (refused === -1) {
        failed("NRL.com's answer made no sense");
      } else if (refused !== undefined) {
        later(null, [0, 504].includes(refused) ? 0 : AGAIN); // no connection, or a busy site
        say("Couldn't reach NRL.com. You still have the data from before.", "Try again", () => check(true));
      } else {
        later(checked, AGAIN);
        rest();
        if (!lines) return;
        waiting = true;
        news.textContent = lines.length ? `${lines.length} new or corrected result${lines.length === 1 ? "" : "s"}. Show` : "New squads, injuries or draw. Show";
        news.hidden = false;
      }
    };
    checking.postMessage({ refresh: { team: localStorage.team, pressed: pressed === true } });
  }

  // preview.js follows the links, and it runs last. One that is touched before then waits for it, because Android knows no such page.
  let touched = null;
  const hold = (event) => {
    const target = event.type === "click" ? event.target.closest?.("a")?.getAttribute("href") : "a form";
    if (!target || target.startsWith("#") || /^\w+:/.test(target)) return;
    event.preventDefault();
    event.stopPropagation();
    touched = event.type === "click" ? () => go(target.startsWith("?") ? address().split("?")[0] + target : target) : () => event.target.requestSubmit();
  };
  for (const kind of ["click", "submit"]) document.addEventListener(kind, hold, true);

  document.addEventListener("DOMContentLoaded", () => {
    for (const kind of ["click", "submit"]) document.removeEventListener(kind, hold, true);
    touched?.();
    document.body.append(note, news);
    rest();
    setTimeout(check, SETTLE);
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    if (waiting && !isTagging()) location.reload(); // the reader has been away, so nothing is pulled from under them
    else check();
  });
  addEventListener("online", () => check());
}
