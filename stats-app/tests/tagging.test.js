// Run by test_tagged.py, or alone with: node --test tests/tagging.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const T = require("../nrlstats/static/tagging.js");

const doc = (...plays) => ({ right: { 1: "home" }, now: null, sync: null, plays });
const run = (result, more) => ({ kind: "run", half: 1, team: "home", tackle: 3, result, to: [60, 30], ...more });
const kick = (type, outcome, more) => ({ kind: "kick", half: 1, team: "home", tackle: 5, result: "Kick", to: [92, 5], kick: { type, outcome }, ...more });
const next = (play) => { const { phase, team, tackle, start, from } = T.after(play, doc(play)); return [phase, team, tackle, start, from]; };

test("a match starts with a kick-off, and the tackle count goes up", () => {
  assert.deepEqual([T.now(doc()).phase, T.now(doc()).team], ["kick-off", "home"]);
  assert.deepEqual(next(run("Tackle")), ["open", "home", 4, null, [60, 30]]);
  assert.deepEqual(next(run("Tackle", { restart: true })), ["open", "home", 1, "Set restart", [60, 30]]);
  assert.deepEqual(next(run("Tackle", { tackle: 6 })), ["open", "away", 1, "Handover", [60, 30]]);
  assert.equal(next(run("Tackle", { tackle: null }))[2], null);
});

test("who has the ball after an error, a penalty, a try and a kick", () => {
  assert.deepEqual(next(run("Error")).slice(0, 4), ["open", "away", 1, "Error"]);
  assert.deepEqual(next(run("Touch", { to: [95, 0] })), ["open", "away", 1, "Scrum", [90, 20]]);
  assert.deepEqual(next(run("Penalty", { penalty: { team: "away" } })).slice(0, 4), ["penalty", "home", 1, "Penalty"]);
  assert.deepEqual(next(run("Try")).slice(0, 2), ["conversion", "home"]);
  assert.deepEqual(next({ kind: "goal", half: 1, team: "home", goal: { type: "Conversion", outcome: "Missed" } }).slice(0, 2), ["kick-off", "away"]);
  assert.deepEqual(next(kick("Bomb", "Caught")).slice(0, 4), ["open", "away", 1, "Kick return"]);
  assert.deepEqual(next(kick("Bomb", "Regathered")).slice(0, 3), ["open", "home", 5]);
  assert.deepEqual(next(kick("Grubber", "Forced drop-out")), ["drop-out", "away", null, null, [100, 34]]);
  assert.deepEqual(next(kick("Bomb", "Dead")), ["open", "away", 0, "20 m tap", [80, 34]]);
});

test("ends change at half time, and the other team kicks off", () => {
  const match = doc({ kind: "restart", half: 1, team: "home", kick: { type: "Kick-off", outcome: "Caught" }, to: [90, 30] });
  const half = T.nextHalf(match);
  assert.deepEqual([half.half, half.team, half.phase], [2, "away", "kick-off"]);
  assert.deepEqual([T.right(match, 1), T.right(match, 2)], ["home", "away"]);
  assert.deepEqual(T.turn(match, 2, "home", [30, 10]), [70, 58]);
});

test("the clock follows the video, and waits at the end of a half", () => {
  const match = { ...doc(), sync: { half: 1, t: 100, clock: 60 } };
  assert.equal(T.clockAt(match, 1, 130), 90);
  assert.equal(T.clockAt(match, 1, 9000), 2399);
  assert.equal(T.clockAt(match, 2, 9000), 2400);
});

test("the score counts tries, goals and both kinds of field goal", () => {
  const goal = (type, outcome) => ({ kind: "goal", half: 1, team: "away", goal: { type, outcome } });
  assert.deepEqual(T.score(doc(run("Try"), goal("Conversion", "Goal"), goal("Penalty goal", "Missed"),
    kick("Field goal", "Goal", { from: [80, 30] }), kick("Field goal", "Goal", { from: [55, 30] }))), { home: 7, away: 2 });
});

test("places are told from the view of the team with the ball", () => {
  const plain = (...of) => T.place(doc(), 1, ...of).replaceAll("\u00a0", " ");
  assert.equal(plain("home", [30, 10]), "on their own 30 m line");
  assert.equal(plain("away", [30, 10]), "30 m out");
  assert.equal(plain("home", [50, 10]), "on halfway");
  assert.equal(plain("home", [103, 10]), "in-goal");
});

test("links to YouTube videos in every usual form", () => {
  for (const link of ["https://www.youtube.com/watch?v=abcdefghijk&t=3", "https://youtu.be/abcdefghijk?si=x", "https://www.youtube.com/live/abcdefghijk"]) {
    assert.equal(T.link(link), "abcdefghijk");
  }
  assert.ok(!T.link("https://example.com/page"));
});
