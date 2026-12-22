// The practice page: draws what practice.js works out, and passes on the keys, mouse and touch.
// It starts again whenever a page is drawn, because the preview changes pages without loading them.

(() => {
  "use strict";
  const SVG = "http://www.w3.org/2000/svg";
  const PHONE = 60; // metres of field shown on a phone

  function begin() {
    const root = document.querySelector("[data-practice]");
    if (!root || root.dataset.ready) return;
    root.dataset.ready = "true";
    const play = JSON.parse(root.dataset.practice);
    const part = (name) => root.querySelector(`[data-${name}]`);
    const [field, startButton, watchButton, status, you, speed] = ["field", "start", "watch", "status", "you", "speed"].map(part);
    const svg = field.querySelector("svg");
    svg.classList.add("scene");
    const men = drawPeople(play, part("people"));
    const held = new Set();
    let run = null; // while someone is defending
    let watching = null; // the time, while what happened is shown
    let pointer = null; // where on the screen the mouse or finger is held
    let before = 0; // when the last picture was drawn
    let turn = 0; // so that a new start ends the one before
    let first = true;

    function show(scene, jersey) {
      for (const [side, list] of [["us", scene.attack], ["them", scene.defence]]) {
        for (const man of list) {
          const mark = men[side][man.jersey];
          mark.setAttribute("transform", `translate(${man.x.toFixed(2)} ${man.y.toFixed(2)})`);
          if (side === "them") mark.querySelector(".watch").toggleAttribute("hidden", man.jersey !== jersey);
        }
      }
      const { x, y, height } = scene.ball;
      men.ball.setAttribute("transform", `translate(${x.toFixed(2)} ${y.toFixed(2)}) scale(${(1 + Math.min(height, 20) / 20).toFixed(2)})`);
      const me = scene.defence.find((man) => man.jersey === jersey);
      // On a phone, keep the ball and the defender in sight.
      const left = Math.min(Math.max((x + me.x) / 2 - PHONE / 2, -11), 111 - PHONE);
      field.style.setProperty("--from", (left + 11).toFixed(2));
    }
    const jersey = () => Number(you.value);

    function ready() {
      const mine = men.them[jersey()];
      mine.parentNode.insertBefore(mine, men.ball); // in front of everyone, so it can be followed
      show(Practice.scene(play, -play.lead), jersey());
      part("paths").replaceChildren();
    }

    // Where the pointer is on the field now, which changes as a phone's picture follows the ball.
    function pointed() {
      const spot = new DOMPoint(pointer.x, pointer.y).matrixTransform(svg.getScreenCTM().inverse());
      return [spot.x, spot.y];
    }

    function go(what) {
      turn += 1;
      const mine = turn;
      part("paths").replaceChildren();
      held.clear();
      pointer = null;
      run = what === "defend" ? Practice.start(play, jersey()) : null;
      watching = -play.lead;
      root.classList.toggle("running", Boolean(run));
      you.disabled = true;
      startButton.textContent = "Start again";
      startButton.blur();
      watchButton.blur();
      field.scrollIntoView({ block: "nearest" });
      say(run ? "Get set" : "What happened");
      before = performance.now();
      const next = (now) => {
        if (mine !== turn || !root.isConnected) return;
        // A page left in the background picks up where it was.
        const elapsed = Math.min(Math.max(now - before, 0), 100) / 1000 * Number(speed.value);
        before = now;
        if (!step(elapsed)) requestAnimationFrame(next);
      };
      requestAnimationFrame(next);
    }

    // Moves everything on. True when it is over.
    function step(elapsed) {
      watching += elapsed;
      if (!run) {
        const end = Practice.ends(play);
        show(Practice.scene(play, Math.min(watching, end)), jersey());
        if (watching < end) return false;
        you.disabled = false;
        return true;
      }
      if (watching < run.path.from) {
        show(Practice.scene(play, watching), run.jersey);
        return false;
      }
      say("Go");
      const steer = pointer ? Practice.towards(run, pointed()) : Practice.fromKeys(held);
      Practice.advance(run, steer, elapsed);
      show(Practice.scene(play, run.time, run), run.jersey);
      if (!run.done) return false;
      finish();
      return true;
    }

    function finish() {
      root.classList.remove("running");
      you.disabled = false;
      const result = Practice.result(run);
      const until = run.time, real = play.defence[run.jersey];
      const line = (spots, look) => {
        const trail = document.createElementNS(SVG, "polyline");
        trail.setAttribute("class", `trail ${look}`);
        trail.setAttribute("points", spots.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" "));
        return trail;
      };
      part("paths").replaceChildren(
        ...(result.real ? [line(real.path.slice(Math.round((run.path.from + play.lead) * play.hz)), "real")] : []),
        line(run.path.spots, "you"));
      part("verdict").textContent = verdict(result);
      part("real").textContent = real.name;
      part("real").hidden = !result.real;
      part("marks").replaceChildren(...rows(result).map(([label, ...cells]) => {
        const row = document.createElement("tr");
        const head = document.createElement("th");
        head.scope = "row";
        head.textContent = label;
        row.append(head, ...cells.map((words) => Object.assign(document.createElement("td"), { textContent: words })));
        return row;
      }));
      const more = part("more");
      const passed = result.you.pressed.map((jersey_) => play.attack[jersey_]?.name).filter(Boolean);
      more.hidden = !passed.length;
      more.textContent = `You reached ${passed.join(" and ")} before the ball was moved on. In a match that may have changed the play.`;
      part("before").hidden = true;
      part("after").hidden = false;
      watchButton.hidden = false;
      say(verdict(result));
      const onward = part("onward");
      if (onward && first) {
        const letter = (marks) => (marks ? (marks.got ? "y" : "n") : "-");
        onward.setAttribute("href", `${onward.dataset.onward}${letter(result.you)}${letter(result.real)}`);
        onward.textContent = "Next play";
      }
      first = false;
      run = null;
    }

    // Said once each, so that a screen reader does not repeat it.
    function say(words) {
      if (status.textContent !== words) status.textContent = words;
    }

    document.addEventListener("keydown", (event) => {
      if (!run || !root.isConnected || !(event.code in Practice.KEYS) || event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      pointer = null;
      held.add(event.code);
    });
    document.addEventListener("keyup", (event) => held.delete(event.code));
    addEventListener("blur", () => { held.clear(); pointer = null; });
    svg.addEventListener("pointerdown", (event) => {
      if (!run) return;
      event.preventDefault();
      svg.setPointerCapture(event.pointerId);
      pointer = { x: event.clientX, y: event.clientY };
    });
    svg.addEventListener("pointermove", (event) => { if (pointer) pointer = { x: event.clientX, y: event.clientY }; });
    for (const name of ["pointerup", "pointercancel"]) svg.addEventListener(name, () => { pointer = null; });
    startButton.addEventListener("click", () => go("defend"));
    watchButton.addEventListener("click", () => go("watch"));
    you.addEventListener("change", ready);
    ready();
  }

  function drawPeople(play, group) {
    const men = { us: {}, them: {} };
    const add = (parent, kind, attributes, text) => {
      const mark = document.createElementNS(SVG, kind);
      for (const [name, value] of Object.entries(attributes)) mark.setAttribute(name, value);
      if (text !== undefined) mark.textContent = text;
      parent.append(mark);
      return mark;
    };
    for (const jersey of Object.keys(play.defence)) {
      const man = men.them[jersey] = add(group, "g", { class: "them" });
      add(man, "circle", { class: "watch", r: 3.4 });
      add(man, "rect", { x: -1.7, y: -1.7, width: 3.4, height: 3.4, rx: 0.6 });
      add(man, "text", { y: 0.85 }, jersey);
    }
    for (const jersey of Object.keys(play.attack)) {
      const man = men.us[jersey] = add(group, "g", { class: "us" });
      add(man, "circle", { r: 1.95 });
      add(man, "text", { y: 0.85 }, jersey);
    }
    men.ball = add(group, "g", {});
    add(men.ball, "ellipse", { class: "ball", rx: 1.1, ry: 0.75 });
    return men;
  }

  function verdict({ you }) {
    if (you.kick) return you.got ? "You were there when it landed" : "You did not get back for the kick";
    return you.got ? "You got there" : "They got away from you";
  }

  // The table: a label, then what you did and what the real player did.
  function rows({ you, real }) {
    const metres = (value) => `${Math.abs(value).toFixed(0)} m`;
    const when = (time) => (Math.abs(time) < 0.05 ? "as the ball left" : `${Math.abs(time).toFixed(1)} s ${time < 0 ? "before" : "after"} the ball left`);
    const way = { right: "The right way", wrong: "The wrong way", still: "Stayed put", ahead: "It came straight at them" };
    const lines = [
      ["First move across", (marks, mine) => (marks.choice === "ahead" && mine ? "It came straight at you" : way[marks.choice])
        + (marks.moved === null ? "" : `, ${when(marks.moved)}`)],
      ["Onside", (marks) => (marks.onside ? "Yes" : "No, came up too early")],
      ["Got there", (marks) => {
        if (!marks.got) return marks.closest === null ? "No" : `No, ${metres(marks.closest)} away`;
        if (marks.kick) return "Yes";
        const { time, gained } = marks.got;
        return `Yes, after ${time.toFixed(1)} s, ${Math.round(gained) === 0 ? "with no metres gained" : `${metres(gained)} ${gained > 0 ? "past" : "behind"} the ruck`}`;
      }],
    ];
    return lines.map(([label, words]) => [label, words(you, true), ...(real ? [words(real, false)] : [])]);
  }

  document.addEventListener("drawn", begin);
  begin();
})();
