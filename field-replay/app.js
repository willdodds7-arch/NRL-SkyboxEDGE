"use strict";
{
  const { validate, sampleAt, holderAt, ballAt } = globalThis.NRLReplay;
  const edit = globalThis.NRLEditor;
  const $ = (id) => document.getElementById(id);
  const canvas = $("canvas");
  const ctx = canvas.getContext("2d");
  const MARGIN = 4; // metres of grass shown outside the lines
  const TRAIL_SECONDS = 2;
  const BALL_COLOR = "#ff5a1f";

  const STORE = "nrl-replay-my-plays";
  const HINTS = {
    run: "Drag from a player along the line they run. It starts at the time on the slider, so everyone can move at once.",
    ball: "Move the slider to the moment, then tap a player to pass to them or tap the grass to kick there.",
    place: "Drag players to where they start.",
  };

  const plays = [...(window.NRL_SAMPLES || [])];
  const mine = new Set(); // ids of plays kept in this browser
  let play = null;
  let time = 0;
  let playing = false;
  let lastFrame = 0;
  let view = null; // metres-to-pixels mapping for the current canvas size
  let grass = null; // the field, drawn once per size
  let tool = null; // null while watching, else "run", "ball" or "place"
  let undo = [];
  let redo = [];
  let picked = null; // id of the last player touched
  let stroke = null; // the drag in progress

  const el = (tag, text) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  };

  // ---- Field ----

  // Wide screens show home attacking left to right; narrow ones show it attacking up.
  function layout() {
    const { length, width, inGoal } = play.field;
    const cssWidth = $("field").clientWidth;
    if (!cssWidth) return;
    const long = length + 2 * (inGoal + MARGIN);
    const wide = width + 2 * MARGIN;
    const upright = cssWidth < 560;
    const scale = cssWidth / (upright ? wide : long);
    const cssHeight = scale * (upright ? long : wide);
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(cssWidth * dpr);
    canvas.height = Math.round(cssHeight * dpr);
    canvas.style.height = `${cssHeight}px`;
    const edge = inGoal + MARGIN;
    view = {
      scale, dpr, upright, cssWidth, cssHeight,
      at: upright
        ? (x, y) => [(y + MARGIN) * scale, (length + edge - x) * scale]
        : (x, y) => [(x + edge) * scale, (y + MARGIN) * scale],
      metres: upright
        ? (px, py) => [length + edge - py / scale, px / scale - MARGIN]
        : (px, py) => [px / scale - edge, py / scale - MARGIN],
    };
    grass = document.createElement("canvas");
    grass.width = canvas.width;
    grass.height = canvas.height;
    const g = grass.getContext("2d");
    g.scale(dpr, dpr);
    drawField(g);
    renderTeams();
  }

  function drawField(g) {
    const { length: L, width: W, inGoal: G } = play.field;
    const { at, scale, upright, cssWidth, cssHeight } = view;
    const rect = (x0, y0, x1, y1, color) => {
      const [ax, ay] = at(x0, y0);
      const [bx, by] = at(x1, y1);
      g.fillStyle = color;
      g.fillRect(Math.min(ax, bx), Math.min(ay, by), Math.abs(bx - ax), Math.abs(by - ay));
    };
    // Lines are 15 cm wide (10 cm for the broken ones), but never thinner than a visible stroke.
    const line = (x0, y0, x1, y1, color = "#fff", metres = 0.15) => {
      g.strokeStyle = color;
      g.lineWidth = Math.max(metres * scale, color === "#fff" ? metres * 8 : 2);
      g.beginPath();
      g.moveTo(...at(x0, y0));
      g.lineTo(...at(x1, y1));
      g.stroke();
    };

    g.fillStyle = "#2c7a3f";
    g.fillRect(0, 0, cssWidth, cssHeight);
    for (let x = 0; x < L; x += 10) rect(x, 0, Math.min(x + 10, L), W, (x / 10) % 2 ? "#36904a" : "#3b9950");
    rect(-G, 0, 0, W, "#2f8344");
    rect(L, 0, L + G, W, "#2f8344");

    // Broken lines, 10 m and 20 m in from each touch line.
    for (const y of [10, 20, W - 20, W - 10]) {
      for (let x = 0; x < L; x += 2) line(x + 0.5, y, x + 1.5, y, "#fff", 0.1);
    }
    for (let x = 10; x < L; x += 10) line(x, 0, x, W, x === 40 || x === L - 40 ? "#ff3b30" : "#fff");
    for (const x of [-G, 0, L, L + G]) line(x, 0, x, W);
    for (const y of [0, W]) line(-G, y, L + G, y);

    // Distance numbers beside each 10 m line.
    g.textAlign = "center";
    g.textBaseline = "middle";
    g.lineJoin = "round";
    const size = Math.max(2 * scale, 11);
    g.font = `700 ${size}px Barlow, sans-serif`;
    for (let x = 10; x < L; x += 10) {
      for (const y of [6, W - 6]) {
        const [px, py] = at(x, y);
        const label = String(Math.min(x, L - x));
        g.lineWidth = size / 5;
        g.strokeStyle = "#d32f28";
        g.strokeText(label, px, py);
        g.fillStyle = "#fff";
        g.fillText(label, px, py);
      }
    }

    // Posts are 5.5 m apart on the goal line; corner posts stand where touch meets goal.
    for (const x of [0, L]) {
      line(x, W / 2 - 2.75, x, W / 2 + 2.75, "#ffd02e", 0.35);
      for (const y of [W / 2 - 2.75, W / 2 + 2.75]) dot(g, x, y, Math.max(0.45 * scale, 2.5), "#ffd02e", "#5a4700", 1);
      for (const y of [0, W]) dot(g, x, y, Math.max(0.3 * scale, 2), "#e0322b", "#fff", 1);
    }

    for (const [x, turn] of [[-G / 2, -1], [L + G / 2, 1]]) {
      const [px, py] = at(x, W / 2);
      g.save();
      g.translate(px, py);
      if (!upright) g.rotate((turn * Math.PI) / 2);
      g.font = `600 ${Math.max(2.6 * scale, 12)}px Barlow, sans-serif`;
      g.fillStyle = "rgba(255,255,255,.75)";
      g.fillText(play.sample ? "Sample play" : "In-goal", 0, 0);
      g.restore();
    }
  }

  function dot(g, x, y, radius, fill, stroke, lineWidth) {
    const [px, py] = view.at(x, y);
    g.beginPath();
    g.arc(px, py, radius, 0, Math.PI * 2);
    g.fillStyle = fill;
    g.fill();
    g.lineWidth = lineWidth;
    g.strokeStyle = stroke;
    g.stroke();
  }

  // Black or white, whichever reads better on the team colour.
  function inkOn(hex) {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
    return r * 0.299 + g * 0.587 + b * 0.114 > 140 ? "#111" : "#fff";
  }

  // ---- Frame ----

  function drawTrail(sample, color, width) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    for (let i = 0; i < 10; i++) {
      const from = time - TRAIL_SECONDS * (1 - i / 10);
      if (from + TRAIL_SECONDS / 10 <= 0) continue;
      const a = sample(Math.max(0, from));
      const b = sample(from + TRAIL_SECONDS / 10);
      if (!a || !b) continue;
      ctx.globalAlpha = 0.07 * (i + 1);
      ctx.beginPath();
      ctx.moveTo(...view.at(a[0], a[1]));
      ctx.lineTo(...view.at(b[0], b[1]));
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }

  function draw() {
    if (!view) return;
    const { scale, dpr } = view;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(grass, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const radius = Math.max(1.05 * scale, 7);
    const holder = holderAt(play, time);

    if (tool) drawPlan(radius);
    else if ($("trails").checked) {
      for (const p of play.players) drawTrail((t) => sampleAt(p.track, t), play.teams[p.team].color, radius * 0.7);
      drawTrail((t) => ballAt(play, t), BALL_COLOR, radius * 0.45);
    }

    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = `700 ${radius * 1.15}px Barlow, sans-serif`;
    // The carrier is drawn last so a tackle never hides them.
    const order = [...play.players].sort((a, b) => (a.id === holder) - (b.id === holder));
    for (const p of order) {
      const [x, y] = sampleAt(p.track, time);
      const color = play.teams[p.team].color;
      dot(ctx, x, y, radius, color, p.id === holder ? BALL_COLOR : inkOn(color), p.id === holder ? 3 : 1.5);
      const [px, py] = view.at(x, y);
      ctx.fillStyle = inkOn(color);
      ctx.fillText(String(p.number), px, py + radius * 0.07);
      if (tool && p.id === picked) ring(px, py, radius + 4);
    }

    const ball = ballAt(play, time);
    if (ball) drawBall(ball, radius, holder !== null);
  }

  function ring(px, py, radius) {
    ctx.beginPath();
    ctx.arc(px, py, radius, 0, Math.PI * 2);
    ctx.lineWidth = 2;
    ctx.strokeStyle = "#fff";
    ctx.stroke();
  }

  function path(points, color, width, dash = []) {
    if (points.length < 2) return;
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.setLineDash(dash);
    ctx.beginPath();
    points.forEach(([x, y], i) => ctx[i ? "lineTo" : "moveTo"](...view.at(x, y)));
    ctx.stroke();
    ctx.setLineDash([]);
  }

  function arrow(points, color, size) {
    const [ex, ey] = view.at(...points[points.length - 1]);
    // Take the direction from a point far enough back that a tiny last step can't twist the head.
    const back = points.map((p) => view.at(...p)).reverse().find(([x, y]) => Math.hypot(ex - x, ey - y) > size);
    if (!back) return;
    const angle = Math.atan2(ey - back[1], ex - back[0]);
    ctx.beginPath();
    ctx.moveTo(ex + Math.cos(angle) * size, ey + Math.sin(angle) * size);
    for (const turn of [2.4, -2.4]) ctx.lineTo(ex + Math.cos(angle + turn) * size, ey + Math.sin(angle + turn) * size);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  }

  // While editing: every run still to come as a solid arrow, every pass or kick as a dashed one.
  function drawPlan(radius) {
    for (const p of play.players) {
      const points = [sampleAt(p.track, time), ...p.track.filter(([t]) => t > time).map((s) => s.slice(1))];
      const color = play.teams[p.team].color;
      path(points, color, radius * 0.4);
      arrow(points, color, radius * 0.75);
    }
    (play.possession || []).forEach(([start, id], i, all) => {
      const end = all[i + 1] ? all[i + 1][0] : play.duration;
      if (id || !play.ball || end <= time) return;
      const from = Math.max(start, time);
      const points = [
        ballAt(play, from),
        ...play.ball.filter(([t]) => t > from && t < end).map((s) => s.slice(1)),
        ballAt(play, end),
      ].map((p) => p.slice(0, 2));
      path(points, BALL_COLOR, radius * 0.3, [6, 5]);
      arrow(points, BALL_COLOR, radius * 0.6);
    });
    if (stroke && tool === "run") path([stroke.from, ...stroke.points], "#fff", radius * 0.4);
  }

  // Height lifts the ball off its shadow and makes it larger.
  function drawBall([x, y, z], radius, held) {
    const [px, py] = view.at(x, y);
    const lift = held ? 0 : Math.max(0, z - 1) * view.scale * 0.35;
    const size = radius * (0.5 + (held ? 0 : Math.min(z, 25) * 0.02));
    const ellipse = (cx, cy, fill) => {
      ctx.beginPath();
      ctx.ellipse(cx, cy, size * 1.35, size * 0.9, -0.5, 0, Math.PI * 2);
      ctx.fillStyle = fill;
      ctx.fill();
    };
    if (lift > 1) ellipse(px, py, "rgba(0,0,0,.35)");
    // Held: tuck the ball beside the jersey number instead of over it.
    const cx = held ? px + radius * 0.9 : px;
    const cy = held ? py - radius * 0.9 : py - lift;
    ellipse(cx, cy, BALL_COLOR);
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = "#fff";
    ctx.stroke();
  }

  // ---- Playback ----

  function setTime(t) {
    time = Math.min(play.duration, Math.max(0, t));
    $("scrub").value = time;
    $("scrub").setAttribute("aria-valuetext", `${time.toFixed(1)} seconds`);
    $("clock").textContent = `${time.toFixed(1)} / ${play.duration.toFixed(1)} s`;
    const events = play.events || [];
    const now = events.reduce((best, e, i) => (e.t <= time + 1e-6 && (best < 0 || e.t >= events[best].t) ? i : best), -1);
    [...$("events").children].forEach((li, i) => li.firstChild.setAttribute("aria-current", String(i === now)));
    draw();
  }

  function setPlaying(on) {
    if (on === playing) return;
    playing = on;
    $("play").textContent = on ? "Pause" : "Play";
    if (!on) return;
    if (time >= play.duration) setTime(0);
    lastFrame = performance.now();
    requestAnimationFrame(tick);
  }

  function tick(now) {
    if (!playing) return;
    // A hidden tab stops frames, so cap the step instead of jumping ahead on return.
    const step = Math.min(0.1, Math.max(0, now - lastFrame) / 1000);
    lastFrame = now;
    setTime(time + step * Number($("speed").value));
    if (time >= play.duration) setPlaying(false);
    else requestAnimationFrame(tick);
  }

  function stepBy(seconds) {
    setPlaying(false);
    setTime(time + seconds);
  }

  // ---- Page ----

  function show(next) {
    setPlaying(false);
    if (tool) setTool(null);
    play = next;
    undo = [];
    redo = [];
    picked = null;
    renderPlay();
    layout();
    setTime(0);
  }

  // Everything on the page that depends on the play but not on the time.
  function renderPlay() {
    const own = mine.has(play.id);
    $("title").textContent = play.title;
    $("desc").textContent = play.description || "";
    const origin = play.sample ? "Sample play: made up, not from a real match" : play.source || "";
    $("sample").textContent = own ? `Your play${play.sample ? ", from a made-up sample" : ""}` : origin;
    $("sample").hidden = !$("sample").textContent;
    $("edit").hidden = !own || Boolean(tool);
    $("copy").hidden = Boolean(tool);
    $("undo").disabled = !undo.length;
    $("redo").disabled = !redo.length;
    $("clear").disabled = !picked || play.players.find((p) => p.id === picked).track.length < 2;
    $("scrub").max = play.duration;

    const events = play.events || [];
    $("events").replaceChildren(...events.map((e) => {
      const button = el("button");
      button.type = "button";
      button.append(el("span", `${e.t.toFixed(1)} s`), el("span", e.text));
      button.addEventListener("click", () => {
        setPlaying(false);
        setTime(e.t);
      });
      const li = el("li");
      li.append(button);
      return li;
    }));
    $("ticks").replaceChildren(...events.map((e) => {
      const mark = el("i");
      mark.style.left = `${(e.t / play.duration) * 100}%`;
      return mark;
    }));
    renderPicker();
  }

  function renderTeams() {
    const ways = view.upright ? ["up", "down"] : ["right", "left"];
    $("teams").replaceChildren(...["home", "away"].map((side, i) => {
      const swatch = el("i");
      swatch.style.background = play.teams[side].color;
      const li = el("li");
      li.append(swatch, el("span", `${play.teams[side].name}, attacking ${ways[i]}`));
      return li;
    }));
  }

  function renderPicker() {
    $("picker").replaceChildren(...plays.map((p) => {
      const button = el("button", p.title);
      button.type = "button";
      button.setAttribute("aria-pressed", String(p === play));
      button.addEventListener("click", () => {
        showError("");
        show(p);
      });
      return button;
    }));
  }

  function showError(text) {
    $("error").textContent = text;
    $("error").hidden = !text;
  }

  async function openFile(file) {
    let data;
    try {
      data = JSON.parse(await file.text());
    } catch {
      return showError(`${file.name} is not valid JSON.`);
    }
    const errs = validate(data);
    if (errs.length) {
      const more = errs.length > 5 ? `\nand ${errs.length - 5} more` : "";
      return showError(`${file.name} can't be shown:\n${errs.slice(0, 5).join("\n")}${more}`);
    }
    showError("");
    // Ids decide which plays are mine, so a file must not reuse one that is already open.
    if (plays.some((p) => p.id === data.id)) data.id = newId();
    plays.push(data);
    show(data);
  }

  // ---- Own plays ----

  function loadMine() {
    let stored = [];
    try {
      stored = JSON.parse(localStorage.getItem(STORE));
    } catch {
      return; // storage is blocked or damaged: start with none
    }
    for (const p of Array.isArray(stored) ? stored : []) {
      if (validate(p).length || !p.id || mine.has(p.id)) continue;
      mine.add(p.id);
      plays.push(p);
    }
  }

  function save() {
    try {
      localStorage.setItem(STORE, JSON.stringify(plays.filter((p) => mine.has(p.id))));
      $("saved").textContent = "Saved in this browser";
    } catch {
      $("saved").textContent = "Not saved: this browser has no room or blocks storage.";
    }
  }

  // Swaps in a changed version of the current play and keeps it.
  function replace(next) {
    plays[plays.indexOf(play)] = next;
    play = next;
    renderPlay();
    setTime(time);
    save();
  }

  function change(next) {
    undo.push(play);
    if (undo.length > 100) undo.shift();
    redo = [];
    replace(next);
  }

  function travel(from, to) {
    if (!from.length || stroke) return;
    setPlaying(false);
    to.push(play);
    // The name and notes are typed, not drawn, so undoing a run must not undo them.
    replace({ ...from.pop(), title: play.title, description: play.description });
  }

  function addOwn(next) {
    mine.add(next.id);
    plays.push(next);
    showError("");
    show(next);
    setTool("run");
    save();
  }

  function setTool(next) {
    const wasEditing = Boolean(tool);
    tool = next;
    canvas.classList.toggle("drawing", Boolean(tool));
    $("editor").hidden = $("details").hidden = !tool;
    for (const b of $("tools").querySelectorAll("[data-tool]")) {
      b.setAttribute("aria-pressed", String(b.dataset.tool === tool));
    }
    $("hint").textContent = tool ? HINTS[tool] : "";
    if (tool && !wasEditing) {
      $("name").value = play.title;
      $("notes").value = play.description || "";
      $("saved").textContent = "";
    }
    $("delete").textContent = "Delete play";
    renderPlay();
    if (tool === "place") {
      setPlaying(false);
      setTime(0);
    } else draw();
  }

  const newId = () => `play-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;

  function freshTitle(base) {
    const taken = new Set(plays.map((p) => p.title));
    let title = base;
    for (let n = 2; taken.has(title); n++) title = `${base} ${n}`;
    return title;
  }

  // ---- Drawing on the field ----

  function pointAt(e) {
    const box = canvas.getBoundingClientRect();
    return view.metres(e.clientX - box.left, e.clientY - box.top);
  }

  function playerAt(point) {
    let best = null;
    let nearest = Math.max(1.8, 20 / view.scale); // metres, at least a fingertip
    for (const p of play.players) {
      const [x, y] = sampleAt(p.track, time);
      const gap = Math.hypot(x - point[0], y - point[1]);
      if (gap < nearest) [best, nearest] = [p, gap];
    }
    return best;
  }

  function moveBall(point) {
    const hint = (text) => { $("hint").textContent = text; };
    const target = playerAt(point);
    if (target) {
      const result = edit.giveBall(play, time, target.id);
      if (!result) return hint(`${target.number} already has the ball.`);
      change(result.play);
      const caught = play.possession[play.possession.length - 1][0];
      setTime(caught);
      return hint(result.forward
        ? `That pass to ${target.number} goes forward. Undo it, or have ${target.number} run from deeper.`
        : `${target.number} has the ball at ${caught.toFixed(1)} s.`);
    }
    const next = edit.kick(play, time, point);
    if (!next) return hint("Nobody has the ball now. Tap a player to have them take it.");
    change(next);
    hint("Kick added. Move the slider to where it is caught, then tap the player who takes it.");
  }

  canvas.addEventListener("pointerdown", (e) => {
    if (!tool || e.button || stroke) return;
    setPlaying(false);
    const point = pointAt(e);
    if (tool === "ball") return moveBall(point);
    const player = playerAt(point);
    picked = player ? player.id : null;
    renderPlay();
    draw();
    if (!player) return;
    canvas.setPointerCapture(e.pointerId);
    stroke = { id: player.id, pointer: e.pointerId, from: sampleAt(player.track, time), points: [], before: play };
  });

  canvas.addEventListener("pointermove", (e) => {
    if (!stroke || e.pointerId !== stroke.pointer) return;
    const point = pointAt(e);
    stroke.points.push(point);
    if (tool === "place") play = edit.place(stroke.before, stroke.id, point);
    draw();
  });

  function endStroke(e, keep) {
    if (!stroke || e.pointerId !== stroke.pointer) return;
    const { id, from, points, before } = stroke;
    stroke = null;
    play = before;
    // A tap only picks the player. It takes a real drag to change anything.
    const moved = points.some(([x, y]) => Math.hypot(x - from[0], y - from[1]) > 0.8);
    if (!keep || !moved) return draw();
    change(tool === "place"
      ? edit.place(before, id, points[points.length - 1])
      : edit.drawRun(before, id, time, points, Number($("pace").value)));
  }
  canvas.addEventListener("pointerup", (e) => endStroke(e, true));
  canvas.addEventListener("pointercancel", (e) => endStroke(e, false));

  $("new").addEventListener("click", () => addOwn(edit.newPlay(newId(), freshTitle("New play"))));
  $("copy").addEventListener("click", () => addOwn(edit.copyPlay(play, newId(), freshTitle(`${play.title} (copy)`))));
  $("edit").addEventListener("click", () => setTool("run"));
  $("done").addEventListener("click", () => setTool(null));
  $("undo").addEventListener("click", () => travel(undo, redo));
  $("redo").addEventListener("click", () => travel(redo, undo));
  $("clear").addEventListener("click", () => change(edit.removeRun(play, picked)));
  $("tools").addEventListener("click", (e) => {
    const button = e.target.closest("[data-tool]");
    if (button) setTool(button.dataset.tool);
  });
  $("name").addEventListener("input", (e) => replace({ ...play, title: e.target.value.trim() || "Untitled play" }));
  $("notes").addEventListener("input", (e) => replace({ ...play, description: e.target.value }));
  $("delete").addEventListener("click", (e) => {
    if (e.target.textContent !== "Delete for good?") {
      e.target.textContent = "Delete for good?";
      return;
    }
    mine.delete(play.id);
    plays.splice(plays.indexOf(play), 1);
    save();
    show(plays[0]);
  });

  // Sandboxed frames ignore downloads, so only offer one where it works.
  $("download").hidden = window.top !== window;
  $("download").addEventListener("click", () => {
    const link = el("a");
    const name = play.title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(play)], { type: "application/json" }));
    link.download = `${name || "play"}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });

  $("play").addEventListener("click", () => setPlaying(!playing));
  $("back").addEventListener("click", () => stepBy(-0.1));
  $("forward").addEventListener("click", () => stepBy(0.1));
  $("trails").addEventListener("change", draw);
  $("scrub").addEventListener("input", (e) => {
    setPlaying(false);
    setTime(Number(e.target.value));
  });
  $("file").addEventListener("change", (e) => {
    const [file] = e.target.files;
    e.target.value = "";
    if (file) openFile(file);
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("select, textarea, input[type=text]")) return;
    if (tool && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) travel(redo, undo);
      else travel(undo, redo);
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === " " && !e.target.closest("button, input:not(#scrub)")) {
      e.preventDefault();
      setPlaying(!playing);
    } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      stepBy((e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : 0.1));
    }
  });

  loadMine();
  show(plays[0]);
  const resized = new ResizeObserver(() => {
    layout();
    draw();
  });
  resized.observe($("field"));
  // Redraw the field numbers once the web font arrives.
  document.fonts?.ready.then(() => {
    layout();
    draw();
  });
}
