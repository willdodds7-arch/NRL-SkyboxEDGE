// Run from this folder: node --test
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import "./replay-core.js";
import "./editor-core.js";

const { validate, sampleAt, holderAt, ballAt } = globalThis.NRLReplay;
const E = globalThis.NRLEditor;
const load = (n) => JSON.parse(readFileSync(new URL(`samples/${n}.json`, import.meta.url), "utf8"));
const track = (play, id) => play.players.find((p) => p.id === id).track;
const near = (a, b, tolerance = 0.05) => a.forEach((v, i) => assert.ok(Math.abs(v - b[i]) <= tolerance, `${a} is not ${b}`));

test("a new play is valid, has 13 a side and starts with the hooker", () => {
  const play = E.newPlay("p1", "Test");
  assert.deepEqual(validate(play), []);
  assert.equal(play.players.filter((p) => p.team === "home").length, 13);
  assert.equal(holderAt(play, 0), "H9");
});

test("a run follows the drawn line at the chosen speed and stretches the play", () => {
  const before = E.newPlay("p1", "Test");
  const play = E.drawRun(before, "H1", 1, [[57, 34], [57, 54]], 5);
  near(sampleAt(track(play, "H1"), 1), [37, 34]);
  near(sampleAt(track(play, "H1"), 5), [57, 34]);
  near(sampleAt(track(play, "H1"), 9), [57, 54]);
  assert.equal(play.duration, 9.5);
  assert.deepEqual(validate(play), []);
  assert.equal(track(before, "H1").length, 1, "the old play must not change, or undo breaks");
});

test("redrawing a run replaces only what comes after that moment", () => {
  let play = E.drawRun(E.newPlay("p1", "Test"), "H1", 0, [[57, 34]], 5);
  play = E.drawRun(play, "H1", 2, [[47, 44]], 5);
  near(sampleAt(track(play, "H1"), 1), [42, 34]);
  near(sampleAt(track(play, "H1"), 4), [47, 44]);
});

test("the ball follows a carrier whose run is drawn afterwards", () => {
  let { play } = E.giveBall(E.newPlay("p1", "Test"), 0.5, "H7");
  play = E.drawRun(play, "H7", 0, [[43, 54]], 5);
  const caught = play.possession.at(-1)[0];
  near(ballAt(play, caught).slice(0, 2), sampleAt(track(play, "H7"), caught));
  near(ballAt(play, 1.8).slice(0, 2), sampleAt(track(play, "H7"), 1.8));
  assert.deepEqual(validate(play), []);
});

test("passes report going forward, for both attacking directions", () => {
  const play = E.newPlay("p1", "Test");
  assert.equal(E.giveBall(play, 0, "H7").forward, false);
  assert.equal(E.giveBall(play, 0, "H13").forward, true);
  const away = E.giveBall(play, 0, "A8").play;
  assert.equal(E.giveBall(away, 3, "A1").forward, false);
  assert.equal(E.giveBall(away, 3, "A9").forward, true);
  assert.equal(E.giveBall(play, 0, "H9"), null);
});

test("a kick lands where it was aimed and can be caught in the air", () => {
  const kicked = E.kick(E.newPlay("p1", "Test"), 1, [90, 10]);
  near(ballAt(kicked, kicked.duration), [90, 10, 0]);
  assert.ok(ballAt(kicked, 2.5)[2] > 5);
  assert.equal(E.kick(kicked, 2, [10, 10]), null);
  const { play } = E.giveBall(kicked, 3, "A1");
  assert.equal(holderAt(play, 3), "A1");
  near(ballAt(play, 3).slice(0, 2), sampleAt(track(play, "A1"), 3));
  assert.deepEqual(validate(play), []);
});

test("changing the ball drops later ball actions and events", () => {
  let play = E.giveBall(E.newPlay("p1", "Test"), 1, "H7").play;
  play = E.giveBall(play, 3, "H1").play;
  play = E.giveBall(play, 2, "H6").play;
  assert.equal(holderAt(play, 99), "H6");
  assert.deepEqual(play.events.map((e) => e.t), [1, 2]);
});

test("moving a start moves the whole run", () => {
  const play = E.place(E.drawRun(E.newPlay("p1", "Test"), "H1", 0, [[47, 34]], 5), "H1", [40, 40]);
  near(sampleAt(track(play, "H1"), 0), [40, 40]);
  near(sampleAt(track(play, "H1"), 2), [50, 40]);
  assert.deepEqual(track(E.removeRun(play, "H1"), "H1"), [[0, 40, 40]]);
});

for (const name of ["right-edge-shift", "last-tackle-bomb", "forty-twenty"]) {
  test(`rebuilding the ball leaves ${name} as it was`, () => {
    const play = load(name);
    const again = E.rebuildBall(play);
    for (let t = 0; t <= play.duration; t += 0.1) near(ballAt(again, t), ballAt(play, t), 0.15);
    assert.deepEqual(validate(again), []);
  });
}

test("a copy keeps the sample label but not the scouting links", () => {
  const copy = E.copyPlay({ ...load("forty-twenty"), taggedPlays: ["x"] }, "p2", "Mine");
  assert.equal(copy.sample, true);
  assert.equal(copy.taggedPlays, undefined);
  assert.match(copy.source, /40\/20/);
});

test("a play with no ball track can still be edited", () => {
  const { ball, ...play } = load("last-tackle-bomb");
  const next = E.drawRun(play, "H1", 1, [[80, 20]], 6);
  assert.deepEqual(validate(next), []);
});
