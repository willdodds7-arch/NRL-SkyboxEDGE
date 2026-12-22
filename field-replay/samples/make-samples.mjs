// Writes the made-up sample plays. Run: node samples/make-samples.mjs
// Each player gets a few [time, x, y] waypoints by hand. A smooth curve through
// them is sampled ten times a second, the rate quoted for NRL wearable data.
import { writeFileSync } from "node:fs";

const HZ = 10;
const POSITIONS = {
  1: "Fullback", 2: "Right wing", 3: "Right centre", 4: "Left centre", 5: "Left wing",
  6: "Five-eighth", 7: "Halfback", 8: "Prop", 9: "Hooker", 10: "Prop",
  11: "Second row", 12: "Second row", 13: "Lock",
};
const r2 = (v) => Math.round(v * 100) / 100;

// Monotone cubic (Fritsch-Carlson): smooth, and never overshoots a waypoint.
function curve(pts) {
  const n = pts.length;
  const slope = (k, i) => (pts[i + 1][k] - pts[i][k]) / (pts[i + 1][0] - pts[i][0]);
  const tangents = (k) => pts.map((_, i) => {
    if (i === 0 || i === n - 1) return 0;
    const a = slope(k, i - 1);
    const b = slope(k, i);
    return a * b <= 0 ? 0 : (2 * a * b) / (a + b);
  });
  const m = { 1: tangents(1), 2: tangents(2) };
  const at = (k, t) => {
    if (t <= pts[0][0]) return pts[0][k];
    if (t >= pts[n - 1][0]) return pts[n - 1][k];
    const i = pts.findIndex((p, j) => t < pts[j + 1][0]);
    const h = pts[i + 1][0] - pts[i][0];
    const s = (t - pts[i][0]) / h;
    return (2 * s ** 3 - 3 * s ** 2 + 1) * pts[i][k] + (s ** 3 - 2 * s ** 2 + s) * h * m[k][i] +
      (3 * s ** 2 - 2 * s ** 3) * pts[i + 1][k] + (s ** 3 - s ** 2) * h * m[k][i + 1];
  };
  return (t) => [at(1, t), at(2, t)];
}

// ball: a list of steps in time order.
//   { t, hold: "H9" }                 carried by a player from t
//   { t, to: [x, y, z], peak }        loose from t, reaching [x, y, z] at the next step's time
//   { t, pass: true }                 loose from t, reaching the next holder
function build({ id, title, description, duration, home, away, ball, events }) {
  const paths = {};
  const players = [];
  for (const [side, prefix, moves] of [["home", "H", home], ["away", "A", away]]) {
    for (let number = 1; number <= 13; number++) {
      const path = curve(moves[number]);
      paths[prefix + number] = path;
      const track = [];
      for (let i = 0; i <= duration * HZ; i++) track.push([i / HZ, ...path(i / HZ).map(r2)]);
      players.push({ id: prefix + number, team: side, number, position: POSITIONS[number], track });
    }
  }

  const held = (who, t) => [...paths[who](t), 1];
  const samples = new Map();
  const possession = [];
  let at = null;
  ball.forEach((step, i) => {
    const next = ball[i + 1];
    const end = next ? next.t : duration;
    if (step.hold) {
      possession.push([step.t, step.hold]);
      for (let t = step.t; t <= end + 1e-9; t += 0.05) samples.set(r2(t), held(step.hold, t));
      at = held(step.hold, end);
      return;
    }
    if (!possession.length || possession.at(-1)[1] !== null) possession.push([step.t, null]);
    const from = at ?? step.to;
    const to = step.pass ? held(next.hold, end) : step.to;
    const peak = step.peak ?? 0;
    for (let t = step.t; t <= end + 1e-9; t += 0.05) {
      const k = Math.min(1, (t - step.t) / (end - step.t));
      const p = from.map((v, j) => v + (to[j] - v) * k);
      p[2] += 4 * peak * k * (1 - k);
      samples.set(r2(t), p);
    }
    at = to;
  });

  return {
    format: "nrl-replay", version: 1, sample: true, id, title, description,
    source: "Made up by hand for this prototype. Not from a real match.",
    field: { length: 100, width: 68, inGoal: 8 },
    teams: {
      home: { name: "Sample Golds", color: "#ffd02e" },
      away: { name: "Sample Blues", color: "#16306b" },
    },
    duration, events, possession,
    ball: [...samples].sort((a, b) => a[0] - b[0]).map(([t, p]) => [t, ...p.map(r2)]),
    players,
  };
}

const shift = build({
  id: "right-edge-shift",
  title: "Right-edge shift for a try",
  description: "A prop carries, then the ball goes wide behind a decoy runner and the wing scores in the corner.",
  duration: 14,
  home: {
    1: [[0, 56, 30], [4, 62, 40], [6.5, 67, 46], [7.9, 72, 53], [9.1, 77.5, 56.5], [10, 83.5, 58], [11, 87, 58.5], [13.5, 95, 61]],
    2: [[0, 58, 63], [6.5, 67, 65], [9.5, 76, 65.5], [11.4, 88.2, 65.5], [13, 100.8, 66], [14, 102, 66]],
    3: [[0, 60, 54], [6.5, 68, 59], [8.5, 73.5, 61], [10.4, 83, 62.5], [11.1, 88.5, 62], [12, 91, 62], [14, 97, 64]],
    4: [[0, 61, 9], [6.5, 69, 10], [12.7, 82, 22], [14, 84, 24]],
    5: [[0, 58, 4], [6.5, 67, 5], [12.7, 82, 14], [14, 84, 15]],
    6: [[0, 63, 22], [4, 66, 30], [6.5, 70, 37], [9, 76, 48], [12.7, 90, 58], [14, 94, 61]],
    7: [[0, 64, 37], [3.6, 65, 39], [6.2, 69, 42], [7.5, 73, 43], [8.5, 79, 47], [9.4, 81, 48.5], [12.7, 91, 56], [14, 95, 60]],
    8: [[0, 62, 31], [0.8, 62.5, 31], [1.7, 66.5, 31], [3.6, 76.5, 32], [7, 76.5, 32], [10, 80, 36], [14, 88, 44]],
    9: [[0, 69, 26], [1.2, 69, 26], [2.5, 70, 29], [5.2, 75.3, 32], [6.9, 75.4, 32], [9, 80, 37], [12.7, 92, 48], [14, 94, 51]],
    10: [[0, 62, 35], [1.9, 67, 36], [3.6, 73, 38], [6, 71, 38], [7.5, 76, 38.5], [9.5, 84, 41], [14, 91, 50]],
    11: [[0, 63, 16], [6.5, 69, 18], [12.7, 81, 28], [14, 83, 30]],
    12: [[0, 63, 48], [6, 67, 52], [7.6, 74, 52], [9, 83.6, 51.5], [10, 85, 52], [14, 93, 58]],
    13: [[0, 70, 26], [0.9, 70, 26], [3.6, 71, 29], [6.2, 72, 30], [9, 79, 40], [12.7, 90, 51], [14, 92, 53]],
  },
  away: {
    1: [[0, 94, 34], [3.5, 94, 34], [6, 96, 39], [9, 97, 50], [11.8, 97.5, 60], [13, 99.7, 64.4], [14, 100.5, 65]],
    2: [[0, 80, 4], [1, 80, 4], [3.5, 77.5, 5], [6.2, 86.5, 6], [6.8, 86.5, 6], [9, 83.5, 12], [14, 93, 27]],
    3: [[0, 80, 11], [1, 80, 11], [3.5, 77.5, 12], [6.2, 86.5, 13], [6.8, 86.5, 13], [9, 83.5, 19], [14, 94, 34]],
    4: [[0, 80, 57], [1, 80, 57], [3.5, 77.5, 57], [6.2, 86.5, 57], [6.8, 86.5, 57], [8.8, 84.5, 57.4], [10.1, 84.7, 58.2], [11, 87.4, 58.8], [14, 96, 62]],
    5: [[0, 80, 63], [1, 80, 63], [3.5, 78, 63], [6.2, 87, 63.5], [6.8, 87, 63.5], [9.8, 88.5, 63], [11.2, 89.4, 62.2], [12, 91.8, 62.4], [14, 98, 65]],
    6: [[0, 80, 44], [1, 80, 44], [3.5, 77, 43], [6.2, 86.5, 45], [6.8, 86.5, 45], [8.7, 80.3, 47.3], [10, 83, 50], [14, 95, 60]],
    7: [[0, 80, 23], [1, 80, 23], [3.5, 77, 25], [6.2, 86.5, 26], [6.8, 86.5, 26], [9, 84, 33], [14, 95, 48]],
    8: [[0, 80, 29], [1, 80, 29], [3.5, 77.4, 31.4], [5, 77.4, 31.6], [6, 77.7, 32], [7, 77.9, 33], [10, 82, 43], [14, 91, 54]],
    9: [[0, 71.2, 26], [0.9, 71.2, 26], [3.5, 76, 34], [4.6, 79.5, 34], [6.05, 86.5, 33], [6.8, 86.5, 33], [9, 83.5, 41], [14, 95, 57]],
    10: [[0, 80, 35], [1, 80, 35], [3.6, 77.3, 33.1], [4.4, 78.2, 34], [6.05, 86.5, 39], [6.8, 86.5, 39], [9, 84, 45], [14, 96, 60]],
    11: [[0, 80, 51], [1, 80, 51], [3.5, 77.3, 50], [6.2, 86.5, 51], [6.8, 86.5, 51], [9, 84.7, 51.6], [10, 86, 52.5], [14, 96, 61]],
    12: [[0, 80, 17], [1, 80, 17], [3.5, 77.3, 19], [6.2, 86.5, 19.5], [6.8, 86.5, 19.5], [9, 84, 26], [14, 94, 41]],
    13: [[0, 72.3, 26.3], [0.9, 72.3, 26.3], [3.7, 76.1, 30.8], [5, 77.6, 31], [6.1, 78.9, 32.2], [7, 79, 33.4], [10, 84, 45], [14, 92, 56]],
  },
  ball: [
    { t: 0, to: [69, 26, 0.1] }, { t: 0.8, hold: "H9" }, { t: 1.2, pass: true, peak: 0.4 },
    { t: 1.7, hold: "H8" }, { t: 6.1, to: [75.4, 32, 0.1] }, { t: 6.5, hold: "H9" },
    { t: 6.9, pass: true, peak: 0.5 }, { t: 7.5, hold: "H7" }, { t: 8.5, pass: true, peak: 0.5 },
    { t: 9.1, hold: "H1" }, { t: 10, pass: true, peak: 0.2 }, { t: 10.4, hold: "H3" },
    { t: 11.1, pass: true, peak: 0.2 }, { t: 11.4, hold: "H2" }, { t: 13, to: [101, 66.2, 0.1] },
  ],
  events: [
    { t: 0, type: "play-the-ball", player: "H13", text: "Play-the-ball, 30 m out" },
    { t: 1.7, type: "run", player: "H8", text: "Prop takes the hit-up" },
    { t: 3.6, type: "tackle", player: "H8", text: "Tackled 23.5 m out" },
    { t: 6.1, type: "play-the-ball", player: "H8", text: "Play-the-ball, defence back 10 m" },
    { t: 8.5, type: "pass", player: "H7", text: "Halfback goes behind the decoy" },
    { t: 10, type: "pass", player: "H1", text: "Fullback draws the centre" },
    { t: 11.1, type: "pass", player: "H3", text: "Centre draws the wing" },
    { t: 13, type: "try", player: "H2", text: "Try in the right corner" },
  ],
});

const bomb = build({
  id: "last-tackle-bomb",
  title: "Last-tackle bomb to the left wing",
  description: "The halfback puts up a high kick and the wing beats the defence to it in the air.",
  duration: 9,
  home: {
    1: [[0, 62, 30], [2.9, 68, 26], [6.5, 88, 17], [9, 94, 14]],
    2: [[0, 65, 64], [2.9, 69, 63], [6.5, 84, 58], [9, 88, 56]],
    3: [[0, 66, 56], [2.9, 70, 55], [6.5, 88, 49], [9, 92, 46]],
    4: [[0, 65, 14], [2.9, 71, 14], [6.5, 95, 11.6], [7.5, 98, 11.5], [9, 99.5, 11]],
    5: [[0, 65, 8], [2, 67.5, 7.4], [2.9, 71, 7.2], [6.5, 97.4, 8.2], [7.3, 100.8, 8.8], [9, 101.5, 9]],
    6: [[0, 68, 22], [2.9, 70.5, 21], [6.5, 91, 15], [9, 96, 13]],
    7: [[0, 69, 30], [1.9, 69.5, 31], [2.9, 71.5, 30], [4, 73, 29], [9, 86, 23]],
    8: [[0, 70, 45], [2.9, 71, 44], [6.5, 84, 37], [9, 89, 33]],
    9: [[0, 76.9, 40], [1.2, 76.9, 40], [2.9, 76, 38], [6.5, 86, 30], [9, 91, 25]],
    10: [[0, 70, 35], [1.9, 71, 35.5], [2.9, 71.3, 35], [6.5, 85, 28], [9, 91, 22]],
    11: [[0, 78, 40], [0.9, 78, 40], [2.9, 78.5, 39], [6.5, 87, 33], [9, 92, 28]],
    12: [[0, 68, 50], [2.9, 71, 49], [6.5, 87, 43], [9, 91, 39]],
    13: [[0, 69, 25.5], [2.9, 71, 25], [6.5, 89, 21], [9, 95, 17]],
  },
  away: {
    1: [[0, 97, 34], [1.5, 97, 33], [2.9, 98, 29], [6.4, 99.4, 10.8], [7.3, 101, 10.2], [9, 102, 10.5]],
    2: [[0, 88, 6], [1, 88, 6], [2.5, 87, 6.5], [6.4, 98.4, 7.2], [7.3, 100.3, 7.6], [9, 101, 7.5]],
    3: [[0, 88, 13], [1, 88, 13], [2.7, 84.5, 14], [6.6, 97, 13], [9, 99.5, 13]],
    4: [[0, 88, 56], [1, 88, 56], [2.7, 84, 54], [6.5, 91, 43], [9, 95, 37]],
    5: [[0, 88, 63], [1, 88, 63], [2.7, 88, 61], [6.5, 95, 49], [9, 98, 42]],
    6: [[0, 88, 48], [1, 88, 48], [2.7, 83, 45], [6.5, 91, 34], [9, 96, 27]],
    7: [[0, 88, 25], [1, 88, 25], [2.7, 82, 24.5], [6.5, 95, 17], [9, 99, 14.5]],
    8: [[0, 79.2, 40], [0.9, 79.2, 40], [2.9, 75.5, 35], [6.5, 84, 30], [9, 90, 24]],
    9: [[0, 80.3, 40.2], [0.9, 80.3, 40.2], [2.9, 78, 37.5], [6.5, 88, 29], [9, 94, 21]],
    10: [[0, 88, 36], [1, 88, 36], [2.7, 80.5, 34], [6.5, 91, 26], [9, 97, 19]],
    11: [[0, 88, 42], [1, 88, 42], [2.7, 82, 40], [6.5, 91, 30], [9, 97, 22]],
    12: [[0, 88, 19], [1, 88, 19], [2.7, 83, 19], [6.5, 96, 15], [9, 100, 13.5]],
    13: [[0, 88, 30.5], [0.8, 88, 30.5], [3.1, 73.8, 30.6], [4.2, 73.2, 31], [9, 86, 25]],
  },
  ball: [
    { t: 0, to: [76.9, 40, 0.1] }, { t: 0.8, hold: "H9" }, { t: 1.2, pass: true, peak: 0.4 },
    { t: 1.9, hold: "H7" }, { t: 2.9, pass: true, peak: 16 }, { t: 6.5, hold: "H5" },
    { t: 7.3, to: [101, 9, 0.1] },
  ],
  events: [
    { t: 0, type: "play-the-ball", player: "H11", text: "Last tackle, 22 m out" },
    { t: 1.9, type: "pass", player: "H7", text: "Halfback takes it at first receiver" },
    { t: 2.9, type: "kick", player: "H7", text: "Bomb, 3.6 seconds in the air" },
    { t: 6.5, type: "catch", player: "H5", text: "Wing wins the contest" },
    { t: 7.3, type: "try", player: "H5", text: "Try on the left" },
  ],
});

const fortyTwenty = build({
  id: "forty-twenty",
  title: "40/20 kick",
  description: "Kicked from inside the 40 m line, it bounces in play and crosses touch inside the other team's 20 m.",
  duration: 9,
  home: {
    1: [[0, 13, 34], [2.7, 17, 36], [9, 40, 46]],
    2: [[0, 18, 63], [2.7, 23, 63], [9, 66, 63]],
    3: [[0, 19, 56], [2.7, 23.5, 56], [9, 61, 58]],
    4: [[0, 19, 12], [2.7, 23, 13], [9, 45, 24]],
    5: [[0, 18, 5], [2.7, 22, 6], [9, 42, 15]],
    6: [[0, 20, 26], [2.7, 23, 27], [9, 47, 38]],
    7: [[0, 21, 32], [1.8, 22.2, 33], [2.7, 24, 34.5], [4, 25.5, 35.5], [9, 42, 44]],
    8: [[0, 20, 47], [2.7, 23.5, 47], [9, 50, 52]],
    9: [[0, 26.9, 40], [1.2, 26.9, 40], [2.7, 26.5, 41], [9, 50, 49]],
    10: [[0, 21, 38.5], [2.7, 23.7, 39], [9, 48, 47]],
    11: [[0, 20, 19], [2.7, 23, 20], [9, 46, 31]],
    12: [[0, 20, 52], [2.7, 23.8, 52], [9, 57, 55]],
    13: [[0, 28, 40], [0.9, 28, 40], [2.7, 28.3, 41], [9, 52, 51]],
  },
  away: {
    1: [[0, 72, 32], [1.5, 72, 33], [2.7, 72, 36], [7.4, 81, 63.5], [8.3, 84, 66.4], [9, 84.5, 66.6]],
    2: [[0, 40, 6], [1, 40, 6], [2.7, 39, 8], [9, 63, 28]],
    3: [[0, 38, 12], [1, 38, 12], [2.7, 34, 14], [9, 56, 32]],
    4: [[0, 38, 55], [1, 38, 55], [2.7, 35, 54], [9, 68, 60]],
    5: [[0, 42, 62], [1, 42, 62], [2.7, 45, 61], [7, 75, 62.5], [8.4, 82, 65], [9, 82.6, 65.2]],
    6: [[0, 38, 48], [1, 38, 48], [2.7, 33, 46.5], [9, 60, 56]],
    7: [[0, 38, 25], [1, 38, 25], [2.7, 32, 26], [9, 55, 42]],
    8: [[0, 29.2, 40], [0.9, 29.2, 40], [2.8, 26.7, 36.5], [9, 48, 47]],
    9: [[0, 30.3, 40.2], [0.9, 30.3, 40.2], [2.8, 28.8, 38], [9, 52, 49]],
    10: [[0, 38, 37], [1, 38, 37], [2.7, 31.5, 36], [9, 55, 48]],
    11: [[0, 38, 43], [1, 38, 43], [2.7, 32, 42], [9, 57, 52]],
    12: [[0, 38, 18.5], [1, 38, 18.5], [2.7, 33, 20], [9, 55, 37]],
    13: [[0, 38, 31], [0.8, 38, 31], [2.9, 26.2, 33.8], [4, 25.4, 34.4], [9, 46, 45]],
  },
  ball: [
    { t: 0, to: [26.9, 40, 0.1] }, { t: 0.8, hold: "H9" }, { t: 1.2, pass: true, peak: 0.4 },
    { t: 1.8, hold: "H7" }, { t: 2.7, to: [72, 59, 0.1], peak: 12.5 },
    { t: 5.9, to: [78.5, 63.6, 0.1], peak: 2 }, { t: 6.8, to: [84, 68, 0.1], peak: 0.9 },
    { t: 7.6, to: [86.8, 70.2, 0.1], peak: 0.3 }, { t: 8.5, to: [86.8, 70.2, 0.1] },
  ],
  events: [
    { t: 0, type: "play-the-ball", player: "H13", text: "Play-the-ball, 28 m from own line" },
    { t: 1.8, type: "pass", player: "H7", text: "Halfback takes it at first receiver" },
    { t: 2.7, type: "kick", player: "H7", text: "Kicks from 24 m, inside the 40" },
    { t: 5.9, type: "bounce", text: "Bounces in the field of play" },
    { t: 7.6, type: "touch", text: "Into touch 16 m out: a 40/20" },
  ],
});

const dir = new URL("./", import.meta.url);
const plays = [shift, bomb, fortyTwenty];
for (const play of plays) writeFileSync(new URL(`${play.id}.json`, dir), JSON.stringify(play) + "\n");
// The same plays as a script, so index.html also works when opened straight from disk.
writeFileSync(
  new URL("samples.js", dir),
  `// Generated by make-samples.mjs. Edit that file, not this one.\nwindow.NRL_SAMPLES = [\n${plays.map((p) => JSON.stringify(p)).join(",\n")}\n];\n`,
);
