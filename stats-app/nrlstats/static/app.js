// The site works without this file. It adds two conveniences:
// filters that apply as soon as they change, and values shown over the charts.

for (const form of document.querySelectorAll("form[data-autosubmit]")) {
  form.classList.add("auto");
  form.addEventListener("change", (event) => {
    if (event.target.matches("select")) form.requestSubmit();
  });
  // Leave out filters that are not set, to keep addresses short enough to share.
  form.addEventListener("formdata", ({ formData }) => {
    for (const [name, value] of [...formData]) if (!value) formData.delete(name);
  });
}

const tip = document.createElement("div");
tip.className = "tip";
tip.hidden = true;
const tipValue = document.createElement("strong");
const tipLabel = document.createElement("span");
tip.append(tipValue, tipLabel);
document.body.append(tip);

function showTip(column) {
  tipValue.textContent = column.dataset.value;
  tipLabel.textContent = column.dataset.label;
  tip.hidden = false;
  const box = column.getBoundingClientRect();
  const centre = box.left + box.width / 2 - tip.offsetWidth / 2;
  const furthest = document.documentElement.clientWidth - tip.offsetWidth - 8;
  tip.style.left = `${Math.max(8, Math.min(centre, furthest)) + scrollX}px`;
  tip.style.top = `${box.top + scrollY - tip.offsetHeight - 6}px`;
}

for (const column of document.querySelectorAll("[data-value]")) {
  column.addEventListener("pointerenter", () => showTip(column));
  column.addEventListener("focus", () => showTip(column));
  column.addEventListener("pointerleave", () => { tip.hidden = true; });
  column.addEventListener("blur", () => { tip.hidden = true; });
}
