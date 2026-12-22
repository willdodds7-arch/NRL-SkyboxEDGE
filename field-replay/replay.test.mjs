// Run from this folder: node --test
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import "./replay-core.js";

const { validate, sampleAt, holderAt, ballAt } = globalThis.NRLReplay;
const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const names = ["right-edge-shift", "last-tackle-bomb", "forty-twenty"];
const plays = names.map((n) => JSON.parse(read(`samples/${n}.json`)));

test("sampleAt interpolates and holds the ends", () => {
  const track = [[0, 0, 10], [2, 10, 20]];
  assert.deepEqual(sampleAt(track, 1), [5, 15]);
  assert.deepEqual(sampleAt(track, -1), [0, 10]);
  assert.deepEqual(sampleAt(track, 9), [10, 20]);
});

test("the ball follows the carrier when there is no ball track", () => {
  const { ball, ...play } = structuredClone(plays[0]);
  assert.deepEqual(validate(play), []);
  assert.deepEqual(ballAt(play, 2).slice(0, 2), sampleAt(play.players.find((p) => p.id === "H8").track, 2));
  assert.equal(ballAt(play, 0), null);
});

test("validate names what is wrong", () => {
  assert.equal(validate(null).length, 1);
  assert.ok(validate({}).length > 5);
  const bad = structuredClone(plays[0]);
  bad.players[0].track[3][0] = 0;
  bad.possession[1][1] = "nobody";
  assert.match(validate(bad).join(" "), /Player H1 times must increase.*Possession/);
});

test("taggedPlays links a replay to scouting plays", () => {
  assert.deepEqual(validate({ ...plays[0], taggedPlays: ["a", "b"] }), []);
  assert.match(validate({ ...plays[0], taggedPlays: "a" }).join(" "), /taggedPlays/);
});

test("samples.js matches the JSON files", () => {
  const body = read("samples/samples.js").replace(/^[\s\S]*?window\.NRL_SAMPLES = /, "").replace(/;\s*$/, "");
  assert.deepEqual(JSON.parse(body), plays);
});

for (const play of plays) {
  test(`${play.id} is a believable, labelled sample`, () => {
    assert.deepEqual(validate(play), []);
    assert.equal(play.sample, true);
    const { length, width, inGoal } = play.field;
    for (const side of ["home", "away"]) assert.equal(play.players.filter((p) => p.team === side).length, 13);
    for (const p of play.players) {
      p.track.forEach(([t, x, y], i) => {
        assert.ok(x >= -inGoal && x <= length + inGoal && y >= 0 && y <= width, `${p.id} leaves the field at ${t}`);
        if (!i) return;
        const [t0, x0, y0] = p.track[i - 1];
        const speed = Math.hypot(x - x0, y - y0) / (t - t0);
        assert.ok(speed < 10, `${p.id} runs ${speed.toFixed(1)} m/s at ${t}`);
      });
    }
  });

  test(`${play.id} follows the laws it shows`, () => {
    const x = (id, t) => sampleAt(play.players.find((p) => p.id === id).track, t)[0];
    // Home attacks towards larger x, so a pass may not gain x. Kicks may.
    const kicks = play.events.filter((e) => e.type === "kick").map((e) => e.t);
    play.possession.forEach(([t, who], i) => {
      const before = play.possession[i - 1];
      const next = play.possession[i + 1];
      if (who !== null || !before?.[1] || !next?.[1] || kicks.includes(t)) return;
      assert.ok(x(next[1], next[0]) <= x(before[1], t) + 0.05, `forward pass at ${t}`);
    });
    for (const t of kicks) {
      const chaser = play.possession.find(([at, who]) => at > t && who);
      if (chaser) assert.ok(x(chaser[1], t) <= x(holderAt(play, t - 0.01), t), "chaser is offside");
    }
    // At each play-the-ball only the two markers may be inside 10 metres.
    for (const e of play.events.filter((v) => v.type === "play-the-ball")) {
      const close = play.players.filter((p) => p.team === "away" && x(p.id, e.t) < x(e.player, e.t) + 9.9);
      assert.ok(close.length <= 2, `${close.map((p) => p.id)} inside the 10 at ${e.t}`);
    }
  });
}
