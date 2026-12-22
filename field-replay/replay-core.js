// Reads and samples plays in the nrl-replay format. No DOM here, so Node can test it.
(function (root) {
  "use strict";

  const FORMAT = "nrl-replay";
  const VERSION = 1;
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

  // Returns a list of problems. An empty list means the play can be shown.
  function validate(play) {
    const errs = [];
    if (!isObj(play)) return ["The file must hold one JSON object."];
    if (play.format !== FORMAT) errs.push(`"format" must be "${FORMAT}".`);
    if (play.version !== VERSION) errs.push(`"version" must be ${VERSION}.`);
    if (typeof play.title !== "string" || !play.title) errs.push('"title" is missing.');
    if (play.id !== undefined && typeof play.id !== "string") errs.push('"id" must be text.');
    if (play.taggedPlays !== undefined &&
      !(Array.isArray(play.taggedPlays) && play.taggedPlays.every((id) => typeof id === "string"))) {
      errs.push('"taggedPlays" must be a list of play ids.');
    }
    if (typeof play.sample !== "boolean") errs.push('"sample" must be true or false.');
    if (!isNum(play.duration) || play.duration <= 0) errs.push('"duration" must be a number of seconds above 0.');

    const f = play.field;
    if (!isObj(f) || !["length", "width", "inGoal"].every((k) => isNum(f[k]) && f[k] > 0)) {
      errs.push('"field" needs length, width and inGoal in metres.');
    }
    for (const side of ["home", "away"]) {
      const team = isObj(play.teams) ? play.teams[side] : null;
      if (!isObj(team) || typeof team.name !== "string") errs.push(`"teams.${side}" needs a name.`);
      else if (!/^#[0-9a-f]{6}$/i.test(team.color)) errs.push(`"teams.${side}.color" must look like #1a2b3c.`);
    }

    const checkTrack = (track, size, label) => {
      if (!Array.isArray(track) || !track.length) return errs.push(`${label} has no samples.`);
      let last = -Infinity;
      for (const s of track) {
        if (!Array.isArray(s) || s.length !== size || !s.every(isNum)) {
          return errs.push(`${label} has a sample that is not ${size} numbers.`);
        }
        if (s[0] <= last) return errs.push(`${label} times must increase.`);
        last = s[0];
      }
    };

    const ids = new Set();
    if (!Array.isArray(play.players) || !play.players.length) errs.push('"players" is empty.');
    else {
      play.players.forEach((p, i) => {
        const label = isObj(p) && p.id ? `Player ${p.id}` : `Player at index ${i}`;
        if (!isObj(p) || typeof p.id !== "string" || !p.id) return errs.push(`${label} needs an id.`);
        if (ids.has(p.id)) errs.push(`${label} appears twice.`);
        ids.add(p.id);
        if (p.team !== "home" && p.team !== "away") errs.push(`${label} team must be "home" or "away".`);
        if (!isNum(p.number)) errs.push(`${label} needs a jersey number.`);
        checkTrack(p.track, 3, label);
      });
    }
    if (play.ball !== undefined) checkTrack(play.ball, 4, "Ball");

    if (play.possession !== undefined) {
      if (!Array.isArray(play.possession)) errs.push('"possession" must be a list.');
      else {
        let last = -Infinity;
        for (const s of play.possession) {
          if (!Array.isArray(s) || !isNum(s[0]) || !(s[1] === null || ids.has(s[1]))) {
            errs.push("Possession needs [time, player id or null] entries.");
            break;
          }
          if (s[0] <= last) {
            errs.push("Possession times must increase.");
            break;
          }
          last = s[0];
        }
      }
    }
    if (play.ball === undefined && !(Array.isArray(play.possession) && play.possession.length)) {
      errs.push('Give "ball", "possession" or both.');
    }
    if (play.events !== undefined) {
      const ok = Array.isArray(play.events) &&
        play.events.every((e) => isObj(e) && isNum(e.t) && typeof e.text === "string");
      if (!ok) errs.push("Each event needs t and text.");
    }
    return errs;
  }

  // Index of the last sample at or before t, or -1.
  function indexAt(track, t) {
    let lo = 0;
    let hi = track.length - 1;
    let found = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (track[mid][0] <= t) {
        found = mid;
        lo = mid + 1;
      } else hi = mid - 1;
    }
    return found;
  }

  // Straight-line interpolation between samples; holds the first and last sample outside the track.
  function sampleAt(track, t) {
    const i = indexAt(track, t);
    if (i < 0) return track[0].slice(1);
    if (i === track.length - 1) return track[i].slice(1);
    const a = track[i];
    const b = track[i + 1];
    const k = (t - a[0]) / (b[0] - a[0]);
    return a.slice(1).map((v, j) => v + (b[j + 1] - v) * k);
  }

  function holderAt(play, t) {
    if (!play.possession) return null;
    const i = indexAt(play.possession, t);
    return i < 0 ? null : play.possession[i][1];
  }

  // [x, y, z], or null when the data does not say where the ball is.
  function ballAt(play, t) {
    if (play.ball) return sampleAt(play.ball, t);
    const id = holderAt(play, t);
    const p = id && play.players.find((q) => q.id === id);
    return p ? [...sampleAt(p.track, t), 1] : null;
  }

  root.NRLReplay = { FORMAT, VERSION, validate, sampleAt, holderAt, ballAt };
})(globalThis);
