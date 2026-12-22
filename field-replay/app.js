"use strict";
{
  const { validate, sampleAt, holderAt, ballAt } = globalThis.NRLReplay;
  const $ = (id) => document.getElementById(id);
  const canvas = $("canvas");
  const ctx = canvas.getContext("2d");
  const MARGIN = 4; // metres of grass shown outside the lines
  const TRAIL_SECONDS = 2;
  const BALL_COLOR = "#ff5a1f";

  const plays = [...(window.NRL_SAMPLES || [])];
  let play = null;
  let time = 0;
  let playing = false;
  let lastFrame = 0;
  let view = null; // metres-to-pixels mapping for the current canvas size
  let grass = null; // the field, drawn once per size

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

    if ($("trails").checked) {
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
    }

    const ball = ballAt(play, time);
    if (ball) drawBall(ball, radius, holder !== null);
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
    play = next;
    $("title").textContent = play.title;
    $("desc").textContent = play.description || "";
    $("sample").hidden = !play.sample;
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
    layout();
    setTime(0);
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
    plays.push(data);
    show(data);
  }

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
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest("select")) return;
    if (e.key === " " && !e.target.closest("button, input:not(#scrub)")) {
      e.preventDefault();
      setPlaying(!playing);
    } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      stepBy((e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : 0.1));
    }
  });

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
