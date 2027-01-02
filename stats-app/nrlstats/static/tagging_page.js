// The tagging page: plays the video, takes the tags and saves them. The rules are in tagging.js.
// It starts again whenever a page is drawn, because the preview changes pages without loading them.

(() => {
  "use strict";
  const T = window.Tagging;
  const JERSEYS = Array.from({ length: 17 }, (_, n) => n + 1);
  const escape = (text) => String(text).replace(/[&<>"']/g, (mark) => `&#${mark.charCodeAt(0)};`);
  const time = (seconds) => `${Math.floor(Math.max(0, seconds) / 60)}:${String(Math.floor(Math.max(0, seconds) % 60)).padStart(2, "0")}`;
  const copy = (value) => JSON.parse(JSON.stringify(value));
  const TWO_DIGITS = 900; // milliseconds in which 1 then 4 means 14
  let stop = () => {}; // ends the page that was open before

  // What can end a play. `key` is the shortcut, and `ask` is what to mark on the field.
  const EVENTS = {
    tackle: { label: "Tackle", key: "t", kind: "run", result: "Tackle", ask: "Where was he tackled?" },
    kick: { label: "Kick", key: "k", kind: "kick", result: "Kick", ask: "Where did the kick land?" },
    error: { label: "Error", key: "e", kind: "run", result: "Error", ask: "Where was the error?" },
    penalty: { label: "Penalty", key: "n", kind: "run", result: "Penalty", ask: "Where was the penalty?" },
    try: { label: "Try", key: "y", kind: "run", result: "Try", ask: "Where was the ball put down?" },
    touch: { label: "Into touch", key: "u", kind: "run", result: "Touch", ask: "Where did he go out?" },
    restart: { label: "Kick", key: "k", kind: "restart", result: "Kick", ask: "Where did the kick land?" },
    goal: { label: "Shot at goal", key: "g", kind: "goal", result: "Kick" },
  };

  // --- the video, a YouTube player or a stopwatch, all worked the same way ------

  function filePlayer(screen, file) {
    const video = document.createElement("video");
    const address = URL.createObjectURL(file);
    Object.assign(video, { src: address, controls: true, playsInline: true });
    screen.replaceChildren(video);
    return {
      kind: "file", time: () => video.currentTime, paused: () => video.paused,
      play: () => video.play().catch(() => {}), pause: () => video.pause(),
      seek: (to) => { video.currentTime = Math.max(0, to); }, rate: (speed) => { video.playbackRate = speed; },
      failed: (tell) => video.addEventListener("error", () => tell("This browser can't play that file. MP4 files made with H.264 play in every browser.")),
      close: () => { video.removeAttribute("src"); video.load(); URL.revokeObjectURL(address); },
    };
  }

  function youtubePlayer(screen, id) {
    const spot = document.createElement("div");
    screen.replaceChildren(spot);
    let player = null, wanted = 0, tell = () => {};
    const make = () => {
      player = new window.YT.Player(spot, {
        videoId: id, playerVars: { playsinline: 1, rel: 0 },
        events: {
          onReady: () => { if (wanted) player.seekTo(wanted, true); },
          onError: ({ data }) => tell([101, 150].includes(data)
            ? "The owner of this video doesn't let it play on other sites. Open it on YouTube, then choose “It's playing on another screen” here."
            : "YouTube could not play this video. Check the link."),
        },
      });
    };
    if (window.YT && window.YT.Player) make();
    else {
      window.onYouTubeIframeAPIReady = make;
      const script = document.createElement("script");
      script.src = "https://www.youtube.com/iframe_api";
      script.onerror = () => tell("YouTube could not be reached.");
      document.head.append(script);
    }
    const ready = () => player && player.getCurrentTime;
    return {
      kind: "youtube", time: () => (ready() ? player.getCurrentTime() || 0 : wanted),
      paused: () => !ready() || player.getPlayerState() !== 1, play: () => ready() && player.playVideo(),
      pause: () => ready() && player.pauseVideo(),
      seek: (to) => { wanted = Math.max(0, to); if (ready()) player.seekTo(wanted, true); },
      rate: (speed) => ready() && player.setPlaybackRate(speed), failed: (call) => { tell = call; },
      close: () => ready() && player.destroy(),
    };
  }

  function stopwatch(screen) {
    const face = document.createElement("p");
    face.className = "stopwatch";
    screen.replaceChildren(face);
    let held = 0, since = null, speed = 1;
    const read = () => held + (since === null ? 0 : (performance.now() - since) / 1000 * speed);
    return {
      kind: "elsewhere", time: read, paused: () => since === null,
      play: () => { since ??= performance.now(); }, pause: () => { held = read(); since = null; },
      seek: (to) => { held = Math.max(0, to); if (since !== null) since = performance.now(); },
      rate: (to) => { held = read(); if (since !== null) since = performance.now(); speed = to; },
      failed: () => {}, tick: () => { face.textContent = time(read()); }, close: () => {},
    };
  }

  // --- the page -----------------------------------------------------------------

  function begin() {
    const root = document.querySelector("[data-tagger]");
    if (root && root.dataset.ready) return;
    stop();
    stop = () => {};
    if (!root) { newMatchForm(); return; }
    root.dataset.ready = "true";
    const { doc: given, clubs, choices, save: saveTo, at } = JSON.parse(root.dataset.tagger);
    const ending = new AbortController();
    const listen = (target, name, call, more) => target.addEventListener(name, call, { signal: ending.signal, ...more });
    const part = (name) => root.querySelector(`[data-${name}]`);
    const backup = `tagging ${given.id}`;
    let doc = newer(given);
    let player = null;
    let draft = null; // the play being tagged, or a saved one being corrected
    let point = null; // which place the next touch of the field marks
    let group = 0; // which question the number keys answer
    let typed = { jersey: "", at: 0 };
    let changing = false; // whether "Change" is open
    let missed = ""; // why the last press did nothing
    let resume = false; // whether the video was playing before the details opened

    function newer(saved) {
      try {
        const kept = JSON.parse(localStorage[backup]);
        if (kept.id === saved.id && kept.changed > saved.changed) return kept;
      } catch { /* nothing kept, or storage is blocked */ }
      return saved;
    }

    // --- saving: one at a time, always the latest, and a copy in the browser until it is through

    let unsaved = false, saving = false;
    const said = part("saved");
    async function send() {
      if (saving) return;
      saving = true;
      while (unsaved) {
        unsaved = false;
        const sent = copy(doc);
        said.textContent = "Saving…";
        try {
          await (window.saveTagged || saveOverNetwork)(saveTo, sent);
          said.textContent = "Saved";
          try { if (!unsaved) localStorage.removeItem(backup); } catch { /* storage is blocked */ }
        } catch (problem) {
          unsaved = true;
          said.textContent = `Not saved yet: ${problem.message || "no connection"}. Trying again soon.`;
          await new Promise((done) => { setTimeout(done, 5000); });
          if (ending.signal.aborted) break;
        }
      }
      saving = false;
    }
    async function saveOverNetwork(address, body) {
      const answer = await fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!answer.ok) throw new Error((await answer.json().catch(() => ({}))).problem || `error ${answer.status}`);
    }
    function changed() {
      doc.changed = Date.now();
      unsaved = true;
      try { localStorage[backup] = JSON.stringify(doc); } catch { /* storage is blocked */ }
      send();
    }

    // --- names, clocks and the play being tagged

    const watch = () => (player ? Math.round(player.time() * 10) / 10 : 0);
    const state = () => draft || T.now(doc);
    const who = (side, jersey) => {
      if (!jersey) return clubs[side].name;
      return doc.names[side][jersey] || `${clubs[side].name} ${jersey}`;
    };

    function start(marked) {
      const now = T.now(doc);
      const seconds = watch();
      if (!doc.sync || doc.sync.half !== now.half) doc.sync = { half: now.half, t: seconds, clock: (now.half - 1) * T.HALF };
      draft = { ...copy(now), passes: [], t: marked ? seconds : null, clock: T.clockAt(doc, now.half, seconds) };
      group = 0;
    }

    function hold() {
      resume = resume || Boolean(player && !player.paused());
      if (doc.hold !== false && player) player.pause();
    }

    function choose(name) {
      const now = state();
      if (name === "kick" && ["kick-off", "drop-out"].includes(now.phase)) name = "restart";
      // The kick key again says when the ball came down, which times the kick in the air.
      if (draft && ["kick", "restart"].includes(draft.event) && draft.event === name && draft.kick.t !== null && draft.kick.landed === null) {
        draft.kick.landed = watch();
        hold();
        return;
      }
      if (!draft) start(false);
      const seconds = watch();
      const event = EVENTS[name];
      const kept = { runner: draft.runner, to: draft.to };
      Object.assign(draft, { event: name, kind: event.kind, result: event.result, to: kept.to ?? null, runner: kept.runner ?? lastReceiver(),
        kick: null, goal: null, error: null, penalty: null });
      if (draft.index === undefined) draft.end = seconds;
      if (name === "kick" || name === "restart") {
        draft.kick = { type: name === "kick" ? null : now.phase === "kick-off" ? "Kick-off" : now.phase === "drop-out" ? "Drop-out" : "Touch finder",
          by: lastReceiver(), other: null, outcome: name === "restart" && now.phase === "penalty" ? "Touch" : null, contested: null,
          from: null, t: draft.index === undefined ? seconds : null, landed: null };
        draft.runner = null;
      }
      if (name === "goal") draft.goal = { type: now.phase === "conversion" ? "Conversion" : "Penalty goal", by: null, outcome: null };
      if (name === "error") draft.error = { type: null, by: draft.runner, reason: null, contact: null };
      if (name === "penalty") draft.penalty = { team: T.other(draft.team), type: null, by: null };
      point = name === "goal" ? null : "to";
      group = 0;
      typed.at = 0;
      if (!draft.kick) hold();
    }
    const lastReceiver = () => (draft && draft.passes.length ? draft.passes[draft.passes.length - 1].to : null);

    function pass() {
      if (!draft) start(false);
      if (draft.event) return;
      const first = !draft.passes.length && !["Kick return", "Kick-off", "Drop-out"].includes(draft.start);
      draft.passes.push({ by: first ? lastDummyHalf() : lastReceiver(), to: null, at: null, type: first ? "Dummy half" : null, t: watch() });
      point = "pass";
      group = 1;
      typed.at = 0;
      hold();
    }
    // Usually the same player as last time, and the number 9 to begin with.
    function lastDummyHalf() {
      for (let n = doc.plays.length - 1; n >= 0; n -= 1) {
        const found = doc.plays[n].team === draft.team && (doc.plays[n].passes || [])[0];
        if (found && found.type === "Dummy half" && found.by) return found.by;
      }
      return 9;
    }

    // What still has to be filled in before a play means anything.
    function lacking() {
      if (draft.event === "goal") return draft.goal.outcome ? "" : "Choose whether the shot went over.";
      if (draft.kick && !draft.kick.type) return "Choose the kind of kick.";
      if (draft.kick && !draft.kick.outcome) return "Choose what happened to the kick.";
      if (draft.kick && draft.kick.type === "Field goal") return "";
      return draft.to ? "" : "Mark the place on the field.";
    }

    function finish() {
      if (!draft || !draft.event) return false;
      missed = lacking();
      if (missed) return false;
      const { event, phase, index, insert, ...play } = draft;
      play.passes = play.passes.filter((each) => each.to || each.at);
      const last = play.passes[play.passes.length - 1];
      if (event === "error" && last) {
        last.outcome = { "Knock-on from a pass": "Dropped", "Forward pass": "Forward" }[play.error.type] || "Caught";
        if (play.error.type === "Knock-on from a pass" && !last.to) last.to = play.error.by;
      }
      if (event === "error") play.runner = null;
      for (const [name, value] of Object.entries(play)) {
        if (value === null && !["tackle", "start"].includes(name)) delete play[name];
        else if (Array.isArray(value) && !value.length) delete play[name];
      }
      if (insert !== undefined) doc.plays.splice(insert, 0, play);
      else if (index !== undefined) doc.plays[index] = play;
      else { doc.plays.push(play); doc.now = null; }
      leave();
      changed();
      return true;
    }
    function leave() {
      draft = null;
      point = null;
      missed = "";
      changing = false;
      if (resume && player) player.play();
      resume = false;
    }

    // The ball is played: this saves the play before and starts the next one, so the two times give the ruck speed.
    function ballPlayed() {
      if (draft && draft.event && !finish()) return;
      if (draft) draft.t = watch();
      else start(true);
      if (player && player.paused()) player.play();
    }

    function open(index) {
      const play = copy(doc.plays[index]);
      const event = play.kind === "run" ? Object.keys(EVENTS).find((name) => EVENTS[name].result === play.result && EVENTS[name].kind === "run") : play.kind;
      draft = { to: null, runner: null, passes: [], ...play, event, index, phase: "open" };
      point = event === "goal" ? null : "to";
      group = 0;
      missed = "";
      const from = play.t ?? (play.end === undefined ? undefined : play.end - 5);
      if (player && from !== undefined) { player.seek(from); player.pause(); }
      render();
      part("pad").scrollIntoView({ block: "nearest" });
    }

    // --- drawing the page

    const button = (label, attributes, on, key) => `<button type="button" ${attributes}${on === undefined ? "" : ` aria-pressed="${Boolean(on)}"`}>${escape(label)}${key ? ` <kbd>${key.toUpperCase()}</kbd>` : ""}</button>`;
    const chips = (label, path, options, value) => `<div class="question"><h3>${label}</h3><div class="chips">${options.map((option) => {
      const [stored, shown] = Array.isArray(option) ? option : [option, option];
      return button(shown, `data-set="${path}" data-choice="${escape(JSON.stringify(stored))}"`, value === stored);
    }).join("")}</div></div>`;

    // The questions that a player's number answers, in order: [words, side, where it is kept, whether several fit].
    function questions() {
      if (!draft) return [];
      const us = draft.team, them = T.other(us);
      if (!draft.event) {
        if (!draft.passes.length) return [];
        const n = draft.passes.length - 1;
        return [["Who passed it?", us, `passes.${n}.by`], ["Who caught it?", us, `passes.${n}.to`]];
      }
      const runner = ["Who had the ball?", us, "runner"], tacklers = ["Who tackled him?", them, "tacklers", true], missedBy = ["Who missed him?", them, "missed", true];
      return {
        tackle: [runner, tacklers, missedBy], try: [["Who scored?", us, "runner"], missedBy], touch: [runner, tacklers],
        error: [["Who made the error?", us, "error.by"]],
        penalty: [["Who gave it away?", draft.penalty && draft.penalty.team, "penalty.by"], runner],
        goal: [["Who kicked it?", us, "goal.by"]],
        kick: [["Who kicked it?", us, "kick.by"], receiver(us, them)], restart: [["Who kicked it?", us, "kick.by"], receiver(us, them)],
      }[draft.event].filter(Boolean);
    }
    function receiver(us, them) {
      if (!draft.kick) return null;
      const { type, outcome } = draft.kick;
      if (type === "Field goal" || ["Touch", "Dead", "40/20"].includes(outcome)) return null;
      return outcome === "Try" ? ["Who scored?", us, "kick.other"] : ["Who got to it?", outcome === "Regathered" ? us : them, "kick.other"];
    }
    const read = (path) => path.split(".").reduce((from, name) => (from ? from[name] : undefined), draft);
    function write(path, value) {
      const names = path.split(".");
      const last = names.pop();
      names.reduce((from, name) => from[name], draft)[last] = value;
    }

    function numbers([label, side, path, several], index) {
      const value = read(path);
      const on = (jersey) => (several ? (value || []).includes(jersey) : value === jersey);
      return `<div class="question${index === group ? " active" : ""}"><h3>${label}</h3><div class="numbers" style="--club:${clubs[side].colour}">${JERSEYS.map((jersey) => {
        const name = doc.names[side][jersey];
        return `<button type="button" data-question="${index}" data-jersey="${jersey}" aria-pressed="${on(jersey)}" aria-label="${escape(who(side, jersey))}">${jersey}${name ? `<span>${escape(name.split(" ").pop())}</span>` : ""}</button>`;
      }).join("")}</div></div>`;
    }

    function details() {
      const asked = questions().map(numbers);
      const { event } = draft;
      if (!event) {
        if (!asked.length) return "";
        const n = draft.passes.length - 1;
        return `<h2>Pass ${n + 1}</h2>${asked[1]}${asked[0]}${chips("Kind of pass", `passes.${n}.type`, choices.pass, draft.passes[n].type)}
          <p>${button("Remove this pass", 'data-do="unpass"')}</p>`;
      }
      const parts = [];
      if (event === "tackle") {
        parts.push(asked[0], asked[1], chips("Anything else?", "broke", [[true, "Broke the line"]], draft.broke), chips("", "restart", [[true, "Six again"]], draft.restart), asked[2], chips("Kind of run", "run", choices.run, draft.run));
      } else if (event === "try") parts.push(asked[0], chips("Anything else?", "broke", [[true, "Broke the line"]], draft.broke), asked[1]);
      else if (event === "error") {
        parts.push(chips("What went wrong?", "error.type", choices.error, draft.error.type), asked[0], chips("Why?", "error.reason", choices.reason, draft.error.reason),
          chips("Defenders touching him", "error.contact", choices.contact, draft.error.contact));
      } else if (event === "penalty") {
        parts.push(chips("Against", "penalty.team", ["home", "away"].map((side) => [side, clubs[side].name]), draft.penalty.team),
          chips("What for?", "penalty.type", choices.penalty, draft.penalty.type), ...asked);
      } else if (event === "goal") {
        parts.push(chips(draft.goal.type, "goal.outcome", [["Goal", "Went over"], ["Missed", "Missed"]], draft.goal.outcome), ...asked);
      } else if (event === "touch") parts.push(...asked);
      else {
        const { type, outcome, contested, t, landed } = draft.kick;
        const outcomes = type === "Field goal" ? ["Goal", "Missed"] : event === "kick" ? choices.kick_outcome
          : ["Caught", "Regathered", "Knocked on by them", "Touch", "Dead"];
        if (event === "kick") parts.push(chips("Kind of kick", "kick.type", choices.kick, type));
        parts.push(chips("What happened?", "kick.outcome", outcomes, outcome), ...asked);
        if (type !== "Field goal") parts.push(chips("Anything else?", "kick.contested", [[true, "Contested in the air"], [false, "Not contested"]], contested));
        if (t !== null && draft.index === undefined && type !== "Field goal") {
          parts.push(`<p class="note">${landed === null ? "Press Kick again when the ball comes down to time it in the air." : `${Math.max(0, landed - t).toFixed(1)} seconds in the air.`}</p>`);
        }
      }
      const places = [["start", "Where the play started"], ...(draft.kick ? [["from", "Where it was kicked from"]] : []), ...(event === "goal" ? [] : [["to", EVENTS[event].ask.replace("?", "")]])];
      const correct = places.length > 1 ? `<details class="places"${["start", "from"].includes(point) ? " open" : ""}><summary>Correct a place</summary><div class="chips">${places.map(([name, label]) => button(label, `data-point="${name}"`, point === name)).join("")}</div></details>` : "";
      const title = draft.kick && draft.kind === "restart" ? draft.kick.type : EVENTS[event].label;
      return `<h2>${title}</h2>${parts.join("")}${correct}`;
    }

    function nowLine() {
      const now = state();
      const club = clubs[now.team];
      const chip = `<span class="chip" style="background:${club.colour};color:${club.ink}">${escape(club.short)}</span>`;
      const words = { "kick-off": `${club.name} to kick off`, "drop-out": `${club.name} to drop out from their line`, conversion: `${club.name} to take the conversion` }[now.phase]
        || `${club.name} ball${now.tackle === null || now.tackle === undefined ? "" : `, tackle ${now.tackle}`}${now.from ? `, ${T.place(doc, now.half, now.team, now.from)}` : ""}`;
      const line = `<div class="now"><p>${chip} <strong>${escape(words)}</strong> <span>${["", "First half", "Second half"][now.half] || "Extra time"}</span></p>${button(changing ? "Done" : "Change", 'data-do="change"')}</div>`;
      if (!changing) return line;
      const pick = (label, name, options, value) => `<label>${label}<select data-now="${name}">${options.map(([stored, shown]) => `<option value="${escape(JSON.stringify(stored))}"${stored === (value ?? null) ? " selected" : ""}>${escape(shown)}</option>`).join("")}</select></label>`;
      return `${line}<div class="tag-form changing">${pick("Team with the ball", "team", ["home", "away"].map((side) => [side, clubs[side].name]), now.team)}
        ${pick("Tackle", "tackle", [[null, "Not sure"], ...[0, 1, 2, 3, 4, 5, 6].map((n) => [n, String(n)])], now.tackle)}
        ${pick("Set started from", "start", [[null, "Same set as before"], ...choices.start.map((name) => [name, name])], now.start)}
        ${draft && draft.index !== undefined ? "" : pick("What's next", "phase", [["open", "Open play"], ["penalty", "A penalty"], ["kick-off", "A kick-off"], ["drop-out", "A drop-out"], ["conversion", "A conversion"]], now.phase)}</div>
        ${draft && draft.event ? "" : `<p class="note">To move the ball, ${button("mark where it is", 'data-point="start"', point === "start")} on the field.</p>`}`;
    }

    function padButtons() {
      const { phase } = state();
      const event = (name, label = EVENTS[name].label) => button(label, `data-event="${name}"`, draft ? draft.event === name : false, EVENTS[name].key);
      if (phase === "conversion") return `${event("goal", "Conversion")}${button("Skip it", 'data-do="skip"')}`;
      if (phase === "kick-off") return event("restart", "Kick-off");
      if (phase === "drop-out") return event("restart", "Drop-out");
      const extra = phase === "penalty" && !(draft && (draft.t !== null || draft.passes.length)) ? `${event("restart", "Kick for touch").replace("<kbd>K</kbd>", "")}${event("goal")}` : "";
      return `${button("Ball played", 'data-do="played"', undefined, "b")}${button("Pass", 'data-do="pass"', draft ? !draft.event && draft.passes.length > 0 : false, "p")}
        ${["tackle", "kick", "error", "penalty", "try", "touch"].map((name) => event(name)).join("")}${extra}`;
    }

    function renderPad() {
      const focus = root.contains(document.activeElement) && document.activeElement.closest("[data-pad]") ? selector(document.activeElement) : null;
      const open = draft && (draft.event || draft.passes.length);
      const saveRow = open ? `<div class="save-row">${missed ? `<p class="problem" role="alert">${missed}</p>` : ""}${draft.event ? button(draft.index === undefined ? "Save play" : "Save change", 'data-do="finish" class="button"', undefined, "enter") : ""}
        ${button("Cancel", 'data-do="cancel"', undefined, "esc")}${draft.index === undefined ? "" : button("Delete this play", 'data-do="delete"')}${draft.index === undefined ? "" : button("Add a play after it", 'data-do="insert"')}</div>` : "";
      part("pad").innerHTML = `${nowLine()}
        ${doc.done && !draft ? `<p class="empty">Full time. ${button("Carry on tagging", 'data-do="undone"')}</p>` : `<div class="events">${padButtons()}</div>`}
        ${open ? `<div class="details">${details()}</div>${saveRow}` : `<div class="save-row">${doc.plays.length ? button("Undo last play", 'data-do="undo"', undefined, "z") : ""}${button("Half time", 'data-do="half"')}${button("Full time", 'data-do="full"')}
          <label class="check"><input type="checkbox" data-hold${doc.hold === false ? "" : " checked"}> Pause while I fill in details</label></div>
          <p class="note">${draft ? "The play has started. Press what happens next, or touch the field where he is tackled." : "The quick way: touch the field at each tackle, then enter the ball carrier's number. Use “Ball played” each time the ball is played to time the ruck. Everything except the place is optional."}</p>`}`;
      if (focus) root.querySelector(focus)?.focus();
    }
    const selector = (element) => {
      const names = ["event", "do", "set", "choice", "question", "jersey", "point"].filter((name) => element.dataset[name] !== undefined);
      return names.length ? `[data-pad] ${names.map((name) => `[data-${name}="${CSS.escape(element.dataset[name])}"]`).join("")}` : null;
    };

    function renderField() {
      const now = state();
      const marks = [];
      const dot = (spot, look, label) => spot && marks.push(`<g class="tag-mark ${look}"><circle cx="${spot[0]}" cy="${spot[1]}" r="1.7"/>${label ? `<text x="${spot[0]}" y="${spot[1] + 0.95}">${label}</text>` : ""}</g>`);
      const line = (from, to, look) => from && to && marks.push(`<line class="tag-line ${look}" x1="${from[0]}" y1="${from[1]}" x2="${to[0]}" y2="${to[1]}"/>`);
      if (!draft) {
        for (const play of doc.plays.slice(-6)) if (play.half === now.half && play.kind !== "goal") line(play.from, play.to, play.kick ? "past kick" : "past");
      }
      dot(now.from, "ball");
      if (draft) {
        let ball = draft.from;
        draft.passes.forEach((each, n) => { line(ball, each.at, "pass"); dot(each.at, "caught", n + 1); ball = each.at || ball; });
        if (draft.kick && draft.kick.from) { dot(draft.kick.from, "caught"); ball = draft.kick.from; }
        line(ball, draft.to, draft.kick ? "kick" : "run");
        dot(draft.to, "end");
      }
      part("marks").innerHTML = marks.join("");
      const ask = part("ask");
      ask.textContent = point === "start" ? "Mark where the ball is." : point === "from" ? "Mark where it was kicked from." : point === "pass" ? "Mark where the pass was caught."
        : draft && draft.event && EVENTS[draft.event].ask ? EVENTS[draft.event].ask : ["kick-off", "drop-out"].includes(now.phase) ? "Mark where the kick lands." : now.phase === "conversion" ? "" : "Mark where he is tackled.";
      const side = T.right(doc, now.half);
      root.querySelector('[data-way="right"]').textContent = `${clubs[side].name} attack →`;
      root.querySelector('[data-way="left"]').textContent = `← ${clubs[T.other(side)].name} attack`;
    }

    function renderList() {
      part("plays").innerHTML = doc.plays.map((play, index) => `<li><button type="button" data-open="${index}"${draft && draft.index === index ? ' aria-current="true"' : ""}>
        <time>${time(play.clock)}</time><span class="chip" style="background:${clubs[play.team].colour};color:${clubs[play.team].ink}">${escape(clubs[play.team].short)}</span>
        <span>${typeof play.tackle === "number" && ["run", "kick"].includes(play.kind) ? `${play.tackle}. ` : ""}${escape(T.words(play, doc, who))}</span></button></li>`).reverse().join("") || "<li>Nothing yet. Plays appear here as you tag them, and you can open any of them to correct it.</li>";
      const points = T.score(doc);
      part("score").textContent = `${points.home}–${points.away}${doc.home_score === null ? "" : ` so far, ${doc.home_score}–${doc.away_score ?? "?"} at full time`}`;
    }

    function renderSetup() {
      const names = (side) => Array.from({ length: 17 }, (_, n) => doc.names[side][n + 1] || "").join("\n").trimEnd();
      part("setup").innerHTML = `
        <form class="tag-form" data-clock><label>Clock on the screen now, from 0:00 to 80:00<input name="clock" placeholder="12:30" inputmode="text" required></label><button class="button">Set the clock</button></form>
        <p class="note">The clock starts at the first kick-off you tag in each half. Set it again after a stoppage or a break in the video.</p>
        <div class="team-lists">${["home", "away"].map((side) => `<label>${escape(clubs[side].name)}, one name on each line from 1 to 17<textarea rows="8" data-names="${side}">${escape(names(side))}</textarea></label>`).join("")}</div>
        <p class="note">Without a name, a player is known by club and number. Leave a line empty to skip a number.</p>
        <h3>Interchanges</h3>
        <form class="tag-form" data-change><label>Team<select name="team"><option value="home">${escape(clubs.home.name)}</option><option value="away">${escape(clubs.away.name)}</option></select></label>
          <label>Off<input name="off" inputmode="numeric" required></label><label>On<input name="on" inputmode="numeric" required></label><button class="button">Add at this moment</button></form>
        <ul class="changes">${doc.changes.map((each, index) => `<li>${time(each.clock)} ${escape(who(each.team, each.off))} off, ${escape(who(each.team, each.on))} on ${button("Remove", `data-unchange="${index}"`)}</li>`).join("")}</ul>
        <p class="problem" data-setup-problem role="alert"></p>`;
    }

    function render() { renderPad(); renderField(); renderList(); }

    // --- what the buttons, keys and field do

    const ACTIONS = {
      play: () => player && (player.paused() ? player.play() : player.pause()),
      back: () => player && player.seek(player.time() - 3), on: () => player && player.seek(player.time() + 3),
      video: () => { closePlayer(); },
      played: ballPlayed, pass, finish,
      cancel: () => {
        if (draft && draft.event && draft.index === undefined && (draft.t !== null || draft.passes.length)) {
          Object.assign(draft, { event: null, kick: null, goal: null, error: null, penalty: null, to: null, runner: null });
          point = null;
          missed = "";
          if (resume && player) player.play();
          resume = false;
        } else leave();
      },
      unpass: () => { draft.passes.pop(); point = draft.passes.length ? "pass" : null; },
      delete: () => { doc.plays.splice(draft.index, 1); leave(); changed(); },
      insert: () => {
        const index = draft.index, next = T.after(doc.plays[index], doc), { clock } = doc.plays[index];
        leave();
        draft = { ...next, passes: [], t: null, clock, insert: index + 1 };
      },
      undo: () => {
        if (draft || !doc.plays.length) return;
        const last = doc.plays.pop();
        doc.now = null;
        doc.done = false;
        if (player && last.end !== undefined) player.seek(last.t ?? last.end - 5);
        changed();
      },
      skip: () => { doc.now = T.after({ ...T.now(doc), kind: "goal", goal: { type: "Conversion", outcome: "Missed" } }, doc); leave(); changed(); },
      half: () => { doc.now = T.nextHalf(doc); leave(); changed(); }, full: () => { doc.done = true; leave(); changed(); },
      undone: () => { doc.done = false; changed(); },
      change: () => { changing = !changing; if (!changing && point === "start") point = draft && draft.event ? "to" : null; },
      swap: () => { const { half } = state(); doc.right[half] = T.other(T.right(doc, half)); changed(); },
    };

    function mark(spot) {
      if (point === "start") {
        if (draft) draft.from = spot;
        else { doc.now = { ...T.now(doc), from: spot }; changed(); }
        return;
      }
      if (point === "pass") { draft.passes[draft.passes.length - 1].at = spot; return; }
      if (point === "from") { draft.kick.from = spot; return; }
      if (!draft || !draft.event) {
        const { phase } = state();
        if (phase === "conversion" || doc.done) return;
        choose(["kick-off", "drop-out"].includes(phase) ? "restart" : "tackle");
      }
      if (draft.event === "goal") return;
      if (draft.kick && draft.kick.landed === null && draft.kick.t !== null) hold();
      draft.to = spot;
      missed = "";
    }

    function setJersey(index, jersey, adding = true) {
      const [, , path, several] = questions()[index];
      group = index;
      if (!several) { write(path, read(path) === jersey && adding ? null : jersey); return; }
      const list = read(path) || [];
      write(path, list.includes(jersey) ? (adding ? list.filter((each) => each !== jersey) : list) : [...list, jersey]);
    }

    function typeDigit(digit) {
      if (!questions().length) return;
      group = Math.min(group, questions().length - 1);
      const [, , path, several] = questions()[group];
      const together = Number(`${typed.jersey}${digit}`);
      if (typed.jersey && Date.now() - typed.at < TWO_DIGITS && together >= 10 && together <= 17) {
        if (several) write(path, (read(path) || []).filter((each) => each !== Number(typed.jersey)));
        setJersey(group, together, false);
        typed.jersey = "";
      } else if (digit !== "0") {
        setJersey(group, Number(digit), false);
        typed = { jersey: digit, at: Date.now() };
      }
    }

    listen(root, "mousedown", (event) => {
      // Keeps the keyboard shortcuts working after a button is pressed with the mouse.
      if (event.target.closest("[data-pad] button, .deck button, [data-plays] button, .ways button")) event.preventDefault();
    });
    listen(root, "click", (event) => {
      const pressed = event.target.closest("button");
      if (!pressed || pressed.type === "submit") return;
      const { dataset } = pressed;
      if (dataset.do) ACTIONS[dataset.do]();
      else if (dataset.event) choose(dataset.event);
      else if (dataset.jersey) { typed.jersey = ""; setJersey(Number(dataset.question), Number(dataset.jersey)); } else if (dataset.set) {
        const value = JSON.parse(dataset.choice);
        write(dataset.set, read(dataset.set) === value && dataset.set !== "penalty.team" ? null : value);
        missed = "";
      } else if (dataset.point) point = point === dataset.point ? "to" : dataset.point;
      else if (dataset.open) { open(Number(dataset.open)); return; } else if (dataset.unchange) { doc.changes.splice(Number(dataset.unchange), 1); changed(); renderSetup(); return; } else if (dataset.elsewhere !== undefined) { use(stopwatch(part("screen")), { kind: "elsewhere" }); return; } else return;
      render();
    });
    listen(root, "change", (event) => {
      const { target } = event;
      if (target.matches("[data-file]") && target.files[0]) use(filePlayer(part("screen"), target.files[0]), { kind: "file", name: target.files[0].name });
      else if (target.matches("[data-rate]")) player?.rate(Number(target.value));
      else if (target.matches("[data-hold]")) { doc.hold = target.checked; changed(); } else if (target.matches("[data-now]")) {
        const value = JSON.parse(target.value), name = target.dataset.now;
        const next = { [name]: value };
        if (name === "phase" && value === "kick-off") next.from = [50, 34];
        if (draft) Object.assign(draft, next);
        else { doc.now = { ...T.now(doc), ...next }; changed(); }
        render();
      } else if (target.matches("[data-names]")) {
        const lines = target.value.split("\n").slice(0, 17).map((name) => name.replace(/^\s*\d{1,2}\s*[.):-]?\s*/, "").trim().slice(0, 60));
        doc.names[target.dataset.names] = Object.fromEntries(lines.map((name, n) => [n + 1, name]).filter(([, name]) => name));
        changed();
        render();
      }
    });
    listen(root, "submit", (event) => {
      event.preventDefault();
      event.stopPropagation(); // the preview would send the form to the app
      const form = event.target;
      const complain = (words) => { const spot = form.closest("[data-setup]") ? part("setup-problem") : part("remember"); spot.textContent = words; };
      if (form.matches("[data-youtube]")) {
        const id = T.link(form.link.value);
        if (id) use(youtubePlayer(part("screen"), id), { kind: "youtube", id });
        else complain("That doesn't look like a link to a YouTube video.");
      } else if (form.matches("[data-clock]")) {
        const found = /^(\d{1,3}):([0-5]\d)$/.exec(form.clock.value.trim());
        if (!found) { complain("Write the clock as minutes and seconds, such as 12:30."); return; }
        const { half } = state(), clock = Number(found[1]) * 60 + Number(found[2]);
        if (clock < (half - 1) * T.HALF || clock > half * T.HALF) { complain(`In this half the clock runs from ${(half - 1) * 40}:00 to ${half * 40}:00.`); return; }
        doc.sync = { half, t: watch(), clock };
        if (draft && draft.index === undefined) draft.clock = clock;
        complain("");
        form.reset();
        changed();
        tick();
      } else if (form.matches("[data-change]")) {
        const off = Number(form.off.value), on = Number(form.on.value);
        if (![off, on].every((n) => Number.isInteger(n) && n > 0 && n < 18) || off === on) { complain("Use two different numbers from 1 to 17."); return; }
        doc.changes.push({ team: form.team.value, off, on, clock: T.clockAt(doc, state().half, watch()) });
        changed();
        renderSetup();
      }
    });

    const field = part("field");
    function spotOf(event) {
      const at = new DOMPoint(event.clientX, event.clientY).matrixTransform(field.getScreenCTM().inverse());
      const tidy = (value, low, high) => Math.round(Math.min(Math.max(value, low), high) * 10) / 10;
      return [tidy(at.x, -10, 110), tidy(at.y, 0, 68)];
    }
    let dragging = false;
    listen(field, "pointerdown", (event) => {
      event.preventDefault();
      root.focus({ preventScroll: true }); // so that the keys answer the questions that follow
      dragging = true;
      field.setPointerCapture(event.pointerId);
      mark(spotOf(event));
      render();
    });
    listen(field, "pointermove", (event) => { if (dragging && (draft || point)) { mark(spotOf(event)); renderField(); } });
    for (const name of ["pointerup", "pointercancel"]) {
      listen(field, name, () => {
        if (!dragging) return;
        dragging = false;
        // One place is enough for these, so the next touch marks what the play needs.
        if (point === "start" || point === "from") point = draft && draft.event ? "to" : null;
        render();
      });
    }

    listen(document, "keydown", (event) => {
      if (event.altKey || event.ctrlKey || event.metaKey || event.target.closest?.("input, select, textarea")) return;
      const key = event.key.toLowerCase();
      if ((key === "enter" || key === " ") && event.target.closest?.("button, a, summary")) return;
      if (event.repeat && !key.startsWith("arrow")) return;
      const { phase } = state();
      const allowed = phase === "conversion" ? ["g"] : ["kick-off", "drop-out"].includes(phase) ? ["k"] : phase === "penalty" ? "tkenyubpg" : "tkenyubp";
      const event_ = Object.keys(EVENTS).find((name) => EVENTS[name].key === key && name !== "restart");
      if (/^\d$/.test(key)) typeDigit(key);
      else if (key === "arrowdown" || key === "arrowup") {
        if (!questions().length) return;
        group = Math.min(Math.max(group + (key === "arrowdown" ? 1 : -1), 0), questions().length - 1);
        typed.jersey = "";
      } else if (key === "arrowleft") ACTIONS.back();
      else if (key === "arrowright") ACTIONS.on();
      else if (key === " ") ACTIONS.play();
      else if (key === "enter") finish();
      else if (key === "escape") ACTIONS.cancel();
      else if (key === "z") ACTIONS.undo();
      else if (doc.done || !allowed.includes(key)) return;
      else if (key === "b") ballPlayed();
      else if (key === "p") pass();
      else if (event_) choose(event_);
      else return;
      event.preventDefault();
      render();
    });

    // --- opening and closing the video

    function use(next, about) {
      player?.close();
      player = next;
      doc.video = about;
      player.failed((words) => { closePlayer(); part("remember").textContent = words; });
      const last = doc.plays[doc.plays.length - 1];
      const from = at ?? (last ? last.end ?? last.t : 0);
      if (from) player.seek(from);
      part("pick").hidden = true;
      part("screen").hidden = part("deck").hidden = false;
      part("rate").value = "1";
      changed();
      render();
    }
    function closePlayer() {
      player?.close();
      player = null;
      part("screen").replaceChildren();
      part("pick").hidden = false;
      part("screen").hidden = part("deck").hidden = true;
      remember();
    }
    function remember() {
      const { kind, name, id } = doc.video || {};
      part("remember").textContent = kind === "file" ? `Last time you used “${name}”. Choose it again to carry on where you stopped.`
        : kind === "elsewhere" ? "Last time the match was playing on another screen." : "";
      if (kind === "youtube" && root.querySelector("[data-youtube]")) root.querySelector("[data-youtube]").link.value = `https://www.youtube.com/watch?v=${id}`;
    }
    function tick() {
      if (!player) return;
      player.tick?.();
      const text = `Match ${time(T.clockAt(doc, state().half, player.time()))}, video ${time(player.time())}`;
      if (part("time").textContent !== text) part("time").textContent = text;
      const label = player.paused() ? "Play" : "Pause";
      const play = root.querySelector('[data-do="play"]');
      if (play.textContent !== label) play.textContent = label;
    }
    // A click on the YouTube player takes the keyboard with it, so take it back.
    root.tabIndex = -1;
    listen(window, "blur", () => setTimeout(() => { if (document.activeElement?.tagName === "IFRAME" && root.contains(document.activeElement)) root.focus({ preventScroll: true }); }));

    const timer = setInterval(tick, 200);
    stop = () => { clearInterval(timer); ending.abort(); player?.close(); };
    remember();
    renderSetup();
    render();
    if (doc !== given) changed(); // tags from last time that had not been saved
  }

  // The form for a new match: a chosen result fills in the rest.
  function newMatchForm() {
    const results = document.querySelector("[data-fixtures]");
    if (!results || results.dataset.ready) return;
    results.dataset.ready = "true";
    results.addEventListener("change", () => {
      if (!results.value) return;
      const form = document.querySelector("[data-new-match]");
      for (const [name, value] of Object.entries(JSON.parse(results.value))) form.elements[name].value = value;
    });
  }

  document.addEventListener("drawn", begin);
  begin();
})();
