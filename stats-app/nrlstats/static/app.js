// The site works without this file. It adds conveniences: filters that apply as soon as they
// change, arrow keys for next and previous, values shown over the charts, and a light and dark switch.
// Events are handled on the document, so content added later works too.

document.documentElement.classList.add("js");

document.addEventListener("change", (event) => {
  if (event.target.matches("form[data-autosubmit] select")) event.target.form.requestSubmit();
});

// Leave out filters that are not set, to keep addresses short enough to share.
document.addEventListener("formdata", ({ formData }) => {
  for (const [name, value] of [...formData]) if (!value) formData.delete(name);
});

// A link with data-key can also be followed by pressing that key.
document.addEventListener("keydown", (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.target.closest?.("input, select, textarea, .scroll")) return;
  document.querySelector(`a[data-key="${event.key}"]`)?.click();
});

const tip = document.createElement("div");
tip.className = "tip";
tip.hidden = true;
const tipValue = document.createElement("strong");
const tipLabel = document.createElement("span");
tip.append(tipValue, tipLabel);
document.body.append(tip);

function showTip(event) {
  const column = event.target.closest?.("[data-value]");
  tip.hidden = !column;
  if (!column) return;
  tipValue.textContent = column.dataset.value;
  tipLabel.textContent = column.dataset.label;
  const box = column.getBoundingClientRect();
  const centre = box.left + box.width / 2 - tip.offsetWidth / 2;
  const furthest = document.documentElement.clientWidth - tip.offsetWidth - 8;
  tip.style.left = `${Math.max(8, Math.min(centre, furthest)) + scrollX}px`;
  tip.style.top = `${box.top + scrollY - tip.offsetHeight - 6}px`;
}

document.addEventListener("pointerover", showTip);
document.addEventListener("focusin", showTip);
document.addEventListener("focusout", () => { tip.hidden = true; });

// The app is dark until the reader picks light, which this browser then remembers. The menu can be redrawn, hence the event.
const root = document.documentElement;
const nameSwitch = () => {
  for (const button of document.querySelectorAll("[data-theme-switch]")) {
    button.hidden = false;
    button.textContent = root.dataset.theme === "light" ? "Dark mode" : "Light mode";
  }
};
document.addEventListener("click", (event) => {
  if (!event.target.closest("[data-theme-switch]")) return;
  root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
  try { localStorage.theme = root.dataset.theme; } catch { /* storage is blocked, so it lasts for this page only */ }
  nameSwitch();
});
document.addEventListener("drawn", nameSwitch);
nameSwitch();

// On a phone, a plan has buttons for its parts. The part being read is marked.
const jumps = () => [...document.querySelectorAll("[data-jump]")].map((button) => [button, document.getElementById(button.dataset.jump)]);
function markJump() {
  const reached = jumps().filter(([, part]) => part?.getBoundingClientRect().top < innerHeight / 3);
  const now = reached.sort((first, second) => first[1].getBoundingClientRect().top - second[1].getBoundingClientRect().top).at(-1)?.[0];
  for (const [button] of jumps()) {
    if (button === (now ?? jumps()[0][0])) button.setAttribute("aria-current", "true"); else button.removeAttribute("aria-current");
  }
}
function showJumps() {
  const bar = document.querySelector(".jump");
  if (bar) { bar.hidden = false; markJump(); }
  const round = document.querySelector(".rounds [aria-current]");
  if (round) round.parentElement.scrollLeft = round.offsetLeft - round.parentElement.clientWidth / 2 + round.clientWidth / 2;
}
document.addEventListener("click", (event) => {
  const name = event.target.closest("[data-jump]")?.dataset.jump;
  if (name) document.getElementById(name)?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
});
addEventListener("scroll", () => { if (document.querySelector(".jump")) markJump(); }, { passive: true });
document.addEventListener("drawn", showJumps);
showJumps();

function showPrint() { for (const button of document.querySelectorAll("[data-print]")) button.hidden = false; }
document.addEventListener("drawn", showPrint);
document.addEventListener("click", (event) => { if (event.target.closest("[data-print]")) print(); });
showPrint();

// The last game someone looked up is offered on the page for picking a team. Pages can be swapped without a reload, hence the event.
function lastGame() {
  try {
    const game = document.querySelector("[data-game]");
    if (game) localStorage.game = JSON.stringify([game.dataset.game, game.dataset.address]);
    const offer = document.querySelector("[data-last-game]");
    const [words, address] = JSON.parse(localStorage.game ?? "[]");
    if (!offer || !address) return;
    offer.firstElementChild.textContent = `Carry on with ${words}`;
    offer.firstElementChild.setAttribute("href", address);
    offer.hidden = false;
  } catch { /* storage is blocked, so there is nothing to offer */ }
}
document.addEventListener("drawn", lastGame);
lastGame();

// Your team is remembered, so the site opens on your next game. "Change" still leads to the list of teams.
function yourTeam() {
  try {
    const team = document.querySelector("[data-team]")?.dataset.team;
    if (team) localStorage.team = team;
    if (!localStorage.team) return;
    // In the draw, your games are marked, and open as your plan even when you are the away side.
    for (const game of document.querySelectorAll("a[data-home]")) {
      const { home, away } = game.dataset;
      if (![home, away].includes(localStorage.team)) continue;
      game.classList.add("yours");
      if (away === localStorage.team) game.setAttribute("href", `/?us=${encodeURIComponent(away)}&them=${encodeURIComponent(home)}`);
    }
    for (const link of document.querySelectorAll('.brand[href="/"], .top nav > a[href="/"]')) link.setAttribute("href", `/?us=${encodeURIComponent(localStorage.team)}`);
  } catch { /* storage is blocked, so the team is asked for each time */ }
}
document.addEventListener("drawn", yourTeam);
yourTeam();
try {
  const arrived = location.pathname === "/" && !location.search && !document.referrer.startsWith(location.origin);
  if (arrived && localStorage.team && !document.querySelector('script[src="preview.js"]')) location.replace(`/?us=${encodeURIComponent(localStorage.team)}`);
} catch { /* storage is blocked */ }

// Puts a plan's headlines on the clipboard, short enough for a message.
function planWords() {
  const lines = [...document.querySelectorAll(".simple h1")].map((title) => title.textContent.trim());
  for (const section of document.querySelectorAll(".simple section")) {
    const tips = [...section.querySelectorAll(".do h3, .watch h3")].map((tip) => `- ${tip.textContent.trim()}`);
    if (tips.length) lines.push("", section.querySelector("h2").textContent.trim(), ...tips);
  }
  return lines.join("\n");
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* not allowed here, so try the older way */ }
  const box = document.createElement("textarea");
  box.value = text;
  box.style.cssText = "position: fixed; opacity: 0";
  document.body.append(box);
  box.select();
  const done = document.execCommand("copy");
  box.remove();
  return done;
}
const showCopy = () => { for (const button of document.querySelectorAll("[data-copy-plan]")) button.hidden = false; };
document.addEventListener("drawn", showCopy);
showCopy();
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy-plan]");
  if (button) button.textContent = await copy(planWords()) ? "Copied. Paste it into a message" : "This browser won't let us copy";
});

document.addEventListener("click", (event) => {
  for (const menu of document.querySelectorAll(".more-pages[open]")) if (!menu.contains(event.target) || event.target.closest("a")) menu.open = false;
});
