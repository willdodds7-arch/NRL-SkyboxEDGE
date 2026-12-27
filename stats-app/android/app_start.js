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
}
