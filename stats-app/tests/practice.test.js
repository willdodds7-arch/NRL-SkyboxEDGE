// Run by test_practice.py, or alone with: node --test tests/practice.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const Practice = require("../nrlstats/static/practice.js");

const HZ = 5, LEAD = 2, FRAMES = 31; // the ball leaves at frame 10, and the play ends 4 seconds later
const still = (x, y) => Array(FRAMES).fill([x, y]);
const man = (path) => ({ name: "Someone", position: null, path });

// Dummy half (9) passes to the halfback (7) after half a second, who passes wide to the centre (4) at 1.5 seconds.
function shift() {
  const ball = [], holder = [];
  for (let n = 0; n < FRAMES; n += 1) {
    const time = n / HZ - LEAD;
    if (time < -1) { ball.push([40, 34, 0]); holder.push(0); }
    else if (time <= 0) { ball.push([40, 34, 0]); holder.push(9); }
    else if (time < 0.5) { ball.push([38, 30, 1]); holder.push(0); }
    else if (time <= 1.5) { ball.push([38, 26, 1]); holder.push(7); }
    else if (time < 2.1) { ball.push([38, 18, 1]); holder.push(0); }
    else { ball.push([38 + (time - 2.1) * 6, 10, 1]); holder.push(4); }
  }
  return {
    hz: HZ, lead: LEAD, recorded: true, ball, holder, kick: null,
    attack: { 4: man(still(38, 10)), 7: man(still(38, 26)), 9: man(still(40, 34)) },
    defence: { 3: man(still(50, 11)), 6: man(still(50, 26)), 13: man(still(50, 40)) },
  };
}
function kick() {
  const play = shift();
  play.holder = play.holder.map((jersey) => (jersey === 4 ? 0 : jersey));
  play.kick = [1.5, 3.5, 80, 20];
  play.defence[1] = man(still(75, 34));
  return play;
}
function defend(play, jersey, steer, every = 0.05) {
  const run = Practice.start(play, jersey);
  while (!run.done) Practice.advance(run, steer(run), every);
  return run;
}

test("someone who stands still is beaten", () => {
  const { you, real, gained } = Practice.result(defend(shift(), 13, () => [0, 0]));
  assert.equal(you.choice, "still");
  assert.equal(you.moved, null);
  assert.equal(you.got, null);
  assert.ok(you.closest > 25);
  assert.deepEqual(real, you); // the real one stood still too
  assert.ok(Math.abs(gained - 9.4) < 0.1);
});

test("sliding with the ball is the right way, and gets there", () => {
  const run = defend(shift(), 6, (now) => Practice.towards(now, [41, 10]));
  const { you } = Practice.result(run);
  assert.equal(you.choice, "right");
  assert.ok(you.moved < 0, "they went before the ball left, as someone who read the play would");
  assert.equal(you.got.jersey, 4);
  assert.ok(you.got.gained < 5);
  assert.ok(run.time < Practice.ends(shift()), "the run stops once they get there");
});

test("going away from the ball is the wrong way", () => {
  assert.equal(Practice.result(defend(shift(), 6, () => [0, 1])).you.choice, "wrong");
});

test("a play that comes straight at you needs no choice", () => {
  assert.equal(Practice.result(defend(shift(), 3, () => [0, 0])).you.choice, "ahead");
  const { you } = Practice.result(defend(shift(), 3, (run) => Practice.towards(run, [39, 10])));
  assert.equal(you.choice, "ahead");
  assert.equal(you.got.jersey, 4);
});

test("rushing someone who then passes is noted, and the play goes on", () => {
  const { you } = Practice.result(defend(shift(), 6, (run) => Practice.towards(run, [38, 26])));
  assert.deepEqual(you.pressed, [7]);
  assert.equal(you.got, null);
});

test("coming forward before dummy half has the ball is offside", () => {
  const rush = (from) => defend(shift(), 6, (run) => (run.time >= from ? [-1, 0] : [0, 0]));
  assert.equal(Practice.result(rush(-0.9)).you.onside, true); // dummy half picked it up at -1
  const late = shift();
  late.holder = late.holder.map((jersey, n) => (n < 10 ? 0 : jersey)); // now only when it leaves
  const early = defend(late, 6, () => [-1, 0]);
  assert.equal(Practice.result(early).you.onside, false);
});

test("on a kick, those behind have to get to where it lands, and those in front to the kicker", () => {
  const back = Practice.result(defend(kick(), 1, (run) => Practice.towards(run, [80, 20]))).you;
  assert.equal(back.kick, true);
  assert.ok(back.got.time >= 3.5);
  assert.equal(back.got.jersey, null);
  const front = Practice.result(defend(kick(), 6, (run) => Practice.towards(run, [38, 26]))).you;
  assert.equal(front.kick, false);
  assert.equal(front.got.jersey, 7);
  assert.equal(Practice.result(defend(kick(), 1, () => [0, 0])).you.got, null);
});

test("nobody runs faster than the limit, turns at once or leaves the field", () => {
  const run = defend(shift(), 13, (now) => (now.time < 1 ? [0, 1] : [0, -1]));
  const { spots } = run.path;
  for (let n = 1; n < spots.length; n += 1) {
    assert.ok(Math.hypot(spots[n][0] - spots[n - 1][0], spots[n][1] - spots[n - 1][1]) <= Practice.TOP * Practice.STEP + 1e-9);
  }
  assert.ok(Math.max(...spots.map((spot) => spot[1])) > 45, "they keep going a little after being told to turn");
  assert.ok(defend(shift(), 13, () => [0, 1]).at[1] <= 68);
});

test("a slow screen gives the same run as a fast one", () => {
  const paths = [0.016, 0.05, 0.13].map((every) => defend(shift(), 6, () => [0.6, -0.6], every).path.spots);
  assert.deepEqual(paths[0], paths[1]);
  assert.deepEqual(paths[1], paths[2]);
});

test("you do what the real player did until you get control", () => {
  const play = shift();
  play.defence[6].path = play.defence[6].path.map((spot, n) => [50 + Math.min(n, 5) * 0.6, 26]);
  const run = Practice.start(play, 6);
  assert.equal(run.time, -Practice.TAKE_OVER);
  assert.deepEqual(run.at, [53, 26]);
  assert.ok(Math.abs(run.speed[0] - 3) < 1e-6);
});

test("keys steer, and turn around with the field", () => {
  assert.deepEqual(Practice.fromKeys(new Set(["ArrowLeft"])), [-1, 0]);
  assert.deepEqual(Practice.fromKeys(new Set(["ArrowLeft"]), true), [1, 0]);
  assert.deepEqual(Practice.fromKeys(new Set(["KeyA", "ArrowRight"])), [0, 0]);
  assert.ok(Math.abs(Math.hypot(...Practice.fromKeys(new Set(["KeyW", "KeyD"]))) - 1) < 1e-9);
  assert.deepEqual(Practice.fromKeys(new Set(["Tab"])), [0, 0]);
});

test("a pointer brings them to a place and stops them there", () => {
  const run = defend(shift(), 13, (now) => Practice.towards(now, [52, 44]));
  assert.ok(Math.hypot(run.at[0] - 52, run.at[1] - 44) < 0.4);
  assert.ok(Math.hypot(...run.speed) < 1);
});

test("a scene has everyone in it, with you where you ran", () => {
  const run = defend(shift(), 6, () => [0, 1]);
  const scene = Practice.scene(shift(), 0, run);
  assert.equal(scene.attack.length, 3);
  const [you] = scene.defence.filter((player) => player.you);
  assert.equal(you.jersey, 6);
  assert.ok(you.y > 26);
  assert.equal(scene.holder, 9);
});
