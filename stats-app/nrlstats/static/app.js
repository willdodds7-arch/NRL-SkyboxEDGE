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

// Light or dark follows the computer until the reader picks one, which this browser then remembers.
const root = document.documentElement;
const themeSwitch = document.querySelector("[data-theme-switch]");
const isDark = () => (root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
const nameSwitch = () => { themeSwitch.textContent = isDark() ? "Light mode" : "Dark mode"; };
themeSwitch.hidden = false;
themeSwitch.addEventListener("click", () => {
  root.dataset.theme = isDark() ? "light" : "dark";
  try { localStorage.theme = root.dataset.theme; } catch { /* storage is blocked, so it lasts for this page only */ }
});
new MutationObserver(nameSwitch).observe(root, { attributeFilter: ["data-theme"] });
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", nameSwitch);
nameSwitch();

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

document.addEventListener("click", (event) => {
  for (const menu of document.querySelectorAll(".more-pages[open]")) if (!menu.contains(event.target) || event.target.closest("a")) menu.open = false;
});
