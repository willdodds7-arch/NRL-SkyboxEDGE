// Edits plays in the nrl-replay format. Every function returns a new play and leaves the old one alone,
// which keeps undo simple. No DOM here, so Node can test it.
(function (root) {
  "use strict";

  const { sampleAt, holderAt } = root.NRLReplay;
  const PASS_SPEED = 16; // metres a second, a guess
  const KICK_SPEED = 15; // metres a second along the ground, a guess
  const OUTSIDE = 2; // metres a player may be drawn beyond the lines
  const round = (v) => Math.round(v * 100) / 100;
  const dist = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1]);
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const find = (play, id) => play.players.find((p) => p.id === id);

  const POSITIONS = ["Fullback", "Right wing", "Right centre", "Left centre", "Left wing", "Five-eighth",
    "Halfback", "Prop", "Hooker", "Prop", "Second row", "Second row", "Lock"];
  // A play-the-ball on halfway: lock playing it, hooker behind, defence back 10 m with two markers.
  const HOME = [[37, 34], [41, 64], [43, 56], [43, 12], [41, 4], [43, 24], [43, 44], [42, 38], [49, 34],
    [42, 30], [43, 18], [43, 50], [50, 34]];
  const AWAY = [[78, 34], [60, 4], [60, 11], [60, 57], [60, 64], [60, 48], [60, 20], [60, 30], [51.2, 34],
    [60, 38], [60, 43], [60, 25], [52.3, 34.2]];

  function newPlay(id, title) {
    const team = (side, prefix, spots) => spots.map(([x, y], i) => ({
      id: prefix + (i + 1), team: side, number: i + 1, position: POSITIONS[i], track: [[0, x, y]],
    }));
    return rebuildBall({
      format: "nrl-replay", version: 1, sample: false, id, title, description: "",
      source: "Drawn by hand",
      field: { length: 100, width: 68, inGoal: 8 },
      teams: { home: { name: "Our team", color: "#ffd02e" }, away: { name: "Opposition", color: "#16306b" } },
      duration: 5, events: [], possession: [[0, "H9"]],
      players: [...team("home", "H", HOME), ...team("away", "A", AWAY)],
    });
  }

  function copyPlay(play, id, title) {
    const copy = structuredClone(play);
    // A changed copy no longer matches the scouting plays the original covered.
    delete copy.taggedPlays;
    return { ...copy, id, title, source: `Drawn by hand from "${play.title}"` };
  }

  // Makes the ball follow whoever holds it, and bends each pass or kick to meet the players at its ends.
  function rebuildBall(play) {
    const possession = play.possession;
    if (!possession?.length) return play;
    const spot = (id, t) => [...sampleAt(find(play, id).track, t), 1];
    const ball = [];
    const add = (t, p) => {
      const at = round(t);
      if (ball.length && ball[ball.length - 1][0] >= at) ball.pop();
      ball.push([at, ...p.map(round)]);
    };
    if (play.ball && possession[0][0] > 0) ball.push(...play.ball.filter(([t]) => t < possession[0][0]));

    possession.forEach(([start, id], i) => {
      const next = possession[i + 1];
      const end = next ? next[0] : Math.max(play.duration, start);
      if (id) {
        for (let t = start; t < end; t += 0.1) add(t, spot(id, t));
        return add(end, spot(id, end));
      }
      const thrower = i ? possession[i - 1][1] : null;
      const from = thrower ? spot(thrower, start) : null;
      const to = next?.[1] ? spot(next[1], end) : null;
      const centre = [play.field.length / 2, play.field.width / 2, 0];
      const raw = play.ball?.length ? play.ball : [[start, ...(from ?? to ?? centre)]];
      const first = sampleAt(raw, start);
      const last = sampleAt(raw, end);
      const times = [start, ...raw.map(([t]) => t).filter((t) => t > start && t < end), end];
      for (const t of times) {
        const k = end > start ? (t - start) / (end - start) : 1;
        add(t, sampleAt(raw, t).map((v, j) =>
          v + (from ? (from[j] - first[j]) * (1 - k) : 0) + (to ? (to[j] - last[j]) * k : 0)));
      }
    });
    return { ...play, ball };
  }

  // Drops points that sit within `tolerance` metres of the line between their neighbours.
  function simplify(points, tolerance = 0.4) {
    if (points.length < 3) return points;
    const a = points[0];
    const b = points[points.length - 1];
    const length = dist(a, b);
    let worst = 0;
    let index = 0;
    for (let i = 1; i < points.length - 1; i++) {
      const p = points[i];
      const k = length ? clamp(((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / length ** 2, 0, 1) : 0;
      const off = dist(p, [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k]);
      if (off > worst) [worst, index] = [off, i];
    }
    if (worst <= tolerance) return [a, b];
    return [...simplify(points.slice(0, index + 1), tolerance).slice(0, -1), ...simplify(points.slice(index), tolerance)];
  }

  function withTrack(play, id, track, duration = play.duration) {
    return rebuildBall({
      ...play, duration, players: play.players.map((p) => (p.id === id ? { ...p, track } : p)),
    });
  }

  function inBounds(play, [x, y]) {
    const { length, width, inGoal } = play.field;
    return [clamp(x, -inGoal - OUTSIDE, length + inGoal + OUTSIDE), clamp(y, -OUTSIDE, width + OUTSIDE)];
  }

  // Replaces everything the player does after `time` with a run along `points`.
  function drawRun(play, id, time, points, speed) {
    const start = round(time);
    const track = find(play, id).track.filter(([t]) => t < start);
    const here = sampleAt(find(play, id).track, start);
    track.push([start, ...here.map(round)]);
    const route = simplify([here, ...points.map((p) => inBounds(play, p))]);
    let t = start;
    for (let i = 1; i < route.length; i++) {
      t += dist(route[i - 1], route[i]) / speed;
      if (round(t) > track[track.length - 1][0]) track.push([round(t), ...route[i].map(round)]);
    }
    return withTrack(play, id, track, Math.max(play.duration, round(t + 0.5)));
  }

  const removeRun = (play, id) => withTrack(play, id, [find(play, id).track[0]]);

  // Moves the starting spot, and the whole run with it.
  function place(play, id, point) {
    const track = find(play, id).track;
    const [x, y] = inBounds(play, point);
    const [dx, dy] = [x - track[0][1], y - track[0][2]];
    return withTrack(play, id, track.map(([t, a, b]) => [t, ...inBounds(play, [a + dx, b + dy]).map(round)]));
  }

  // Forgets what the ball did after `time`, and the events that described it.
  function cutBall(play, time) {
    const possession = (play.possession ?? [[0, null]]).filter(([t], i) => t < time || i === 0);
    return {
      ...play, possession,
      ball: play.ball?.filter(([t]) => t <= time),
      events: (play.events ?? []).filter((e) => e.t < time),
    };
  }

  // Passes to a player from whoever has the ball. If it is loose, the player takes it at `time`.
  // Returns { play, forward }, or null when nothing would change.
  function giveBall(play, time, id) {
    const start = round(time);
    const holder = holderAt(play, start);
    if (holder === id) return null;
    const next = cutBall(play, start);
    const to = find(play, id);
    if (!holder) {
      const at = start > next.possession[0][0] ? start : next.possession[0][0];
      next.possession = [...next.possession.filter(([t]) => t < at), [at, id]];
      if (play.ball && at > 0) next.ball = [...next.ball.filter(([t]) => t < at), [at, ...sampleAt(play.ball, at)]];
      next.events.push({ t: at, type: "catch", player: id, text: `${to.number} takes the ball` });
      next.duration = Math.max(play.duration, round(at + 1));
      return { play: rebuildBall(next), forward: false };
    }
    const from = sampleAt(find(play, holder).track, start);
    // The receiver keeps running while the ball is in the air, so settle on a meeting time.
    let flight = 0.2;
    for (let i = 0; i < 8; i++) flight = Math.max(0.2, dist(from, sampleAt(to.track, start + flight)) / PASS_SPEED);
    const end = round(start + flight);
    const caught = sampleAt(to.track, end);
    const gain = (caught[0] - from[0]) * (find(play, holder).team === "home" ? 1 : -1);
    next.possession = [...next.possession.filter(([t]) => t < start), [start, null], [end, id]];
    next.ball = [...(next.ball ?? []).filter(([t]) => t < start), [start, ...from, 1], [end, ...caught, 1]];
    next.duration = Math.max(play.duration, round(end + 1));
    next.events.push({ t: start, type: "pass", player: holder, text: `${find(play, holder).number} passes to ${to.number}` });
    return { play: rebuildBall(next), forward: to.team === find(play, holder).team && gain > 0.1 };
  }

  // Kicks from whoever has the ball to a spot on the grass. Returns null when nobody has it.
  function kick(play, time, point) {
    const start = round(time);
    const holder = holderAt(play, start);
    if (!holder) return null;
    const next = cutBall(play, start);
    const from = sampleAt(find(play, holder).track, start);
    const to = inBounds(play, point);
    const flight = clamp(dist(from, to) / KICK_SPEED, 0.6, 4);
    const peak = 1.23 * flight ** 2; // height a ball reaches when it stays up this long
    const path = [];
    for (let i = 0; i <= 20; i++) {
      const k = i / 20;
      path.push([
        round(start + flight * k),
        from[0] + (to[0] - from[0]) * k, from[1] + (to[1] - from[1]) * k, 1 - k + 4 * peak * k * (1 - k),
      ]);
    }
    next.possession = [...next.possession.filter(([t]) => t < start), [start, null]];
    next.ball = [...(next.ball ?? []).filter(([t]) => t < start), ...path];
    next.duration = Math.max(play.duration, round(start + flight + 1));
    next.events.push({ t: start, type: "kick", player: holder, text: `${find(play, holder).number} kicks` });
    return rebuildBall(next);
  }

  root.NRLEditor = { newPlay, copyPlay, drawRun, removeRun, place, giveBall, kick, rebuildBall, simplify };
})(globalThis);
