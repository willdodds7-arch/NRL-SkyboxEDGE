/* Practice mode without the drawing: runs a play from practice.py, moves the defender being
   controlled, and marks what they did. It touches nothing on the page, so tests can run it alone.

   Time is in seconds from the ball leaving dummy half, so it starts below zero. Places are in
   metres, with the attack going towards x = 100. The limits below are first guesses for coaches
   to correct, apart from TOP, which few players in the simulated matches pass. */
const Practice = (() => {
  "use strict";
  const TOP = 8.5;       // metres a second
  const PUSH = 6;        // metres a second gained each second
  const STEP = 0.05;     // seconds
  const TAKE_OVER = 1;   // seconds before the ball leaves when you get control. Until then you do what the real player did
  const REACH = 1.5;     // metres from the runner that counts as getting there
  const CATCH = 2;       // metres from where a kick lands
  const SIDEWAYS = 1;    // metres across the field that count as having chosen a way
  const AHEAD = 2;       // a play that ends within this many metres across needs no choice
  const BACK = 10;       // metres the defence must be from the ruck
  const CREPT = 0.5;     // metres of leeway on that
  const KEYS = {
    ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0],
    KeyW: [0, -1], KeyS: [0, 1], KeyA: [-1, 0], KeyD: [1, 0],
  };

  const apart = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
  const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

  /* A path is {from, every, spots}: its first moment, the seconds between places, and the places. */
  function along(path, time) {
    const place = clamp((time - path.from) / path.every, 0, path.spots.length - 1);
    const before = Math.floor(place), share = place - before;
    const a = path.spots[before], b = path.spots[Math.min(before + 1, path.spots.length - 1)];
    return a.map((value, n) => value + (b[n] - value) * share);
  }
  const recorded = (play, spots) => ({ from: -play.lead, every: 1 / play.hz, spots });
  const ends = (play) => (play.ball.length - 1) / play.hz - play.lead;
  const ballAt = (play, time) => along(recorded(play, play.ball), time);
  const holderAt = (play, time) => play.holder[clamp(Math.round((time + play.lead) * play.hz), 0, play.holder.length - 1)];

  /* Where everyone is at one moment, to draw. The defender being controlled comes from `run`. */
  function scene(play, time, run) {
    const side = (men) => Object.entries(men).map(([jersey, man]) => {
      const [x, y] = along(recorded(play, man.path), time);
      return { jersey: Number(jersey), name: man.name, x, y };
    });
    const defence = side(play.defence);
    if (run) {
      const [x, y] = along(run.path, time);
      Object.assign(defence.find((man) => man.jersey === run.jersey), { x, y, you: true });
    }
    const [x, y, height] = ballAt(play, time);
    return { attack: side(play.attack), defence, ball: { x, y, height }, holder: holderAt(play, time) };
  }

  /* Control. Each of these gives the way to go, and how hard, as two numbers no longer than 1 together. */
  function fromKeys(held, flipped) {
    let across = 0, down = 0;
    for (const key of held) {
      if (KEYS[key]) { across += KEYS[key][0]; down += KEYS[key][1]; }
    }
    across = Math.sign(across); down = Math.sign(down);
    const size = Math.hypot(across, down) || 1, way = flipped ? -1 : 1;
    return [across * way / size || 0, down * way / size || 0];
  }
  /* For a mouse or finger: run to that place and stop there. */
  function towards(run, spot) {
    const far = apart(run.at, spot);
    if (far < 0.2) return [0, 0];
    const hard = Math.min(1, Math.sqrt(2 * PUSH * far) / TOP);
    return [(spot[0] - run.at[0]) / far * hard, (spot[1] - run.at[1]) / far * hard];
  }

  function start(play, jersey) {
    const real = recorded(play, play.defence[jersey].path);
    const from = Math.max(-play.lead, -TAKE_OVER);
    const at = along(real, from), just = along(real, from - 0.2);
    const speed = from > -play.lead ? [(at[0] - just[0]) / 0.2, (at[1] - just[1]) / 0.2] : [0, 0];
    return { play, jersey, time: from, at, speed, path: { from, every: STEP, spots: [at] }, spare: 0, done: false };
  }

  /* Move on by `elapsed` seconds, in steps of one size so that a slow screen does not change the result. */
  function advance(run, steer, elapsed) {
    run.spare += elapsed;
    while (run.spare >= STEP - 1e-9 && !run.done) {
      run.spare -= STEP;
      const change = [steer[0] * TOP - run.speed[0], steer[1] * TOP - run.speed[1]];
      const share = Math.min(1, PUSH * STEP / (Math.hypot(...change) || 1));
      run.speed = [run.speed[0] + change[0] * share, run.speed[1] + change[1] * share];
      run.at = [clamp(run.at[0] + run.speed[0] * STEP, -10, 110), clamp(run.at[1] + run.speed[1] * STEP, 0, 68)];
      run.path.spots.push(run.at);
      run.time = run.path.from + (run.path.spots.length - 1) * STEP;
      run.done = run.time >= ends(run.play) || arrived(run.play, run.path, run.time);
    }
    return run;
  }

  /* On a kick, whoever starts nearer to where it lands than to the kicker has to get back for it. */
  function chases(play, spot) {
    return Boolean(play.kick) && apart(spot, play.kick.slice(2)) < apart(spot, ballAt(play, play.kick[0]));
  }
  /* The player to stop, and when they have the ball: whoever kicks it, or else the last to carry it. */
  function target(play) {
    const time = (n) => n / play.hz - play.lead;
    let last = play.kick ? Math.min(play.holder.length - 1, Math.floor((play.kick[0] + play.lead) * play.hz)) : play.holder.length - 1;
    while (last > 0 && play.holder[last] <= 0) last -= 1;
    let first = last;
    while (first > 0 && play.holder[first - 1] === play.holder[last]) first -= 1;
    return { jersey: play.holder[last], from: Math.max(0, time(first)), until: time(last) };
  }
  /* When dummy half picked the ball up, which is when the defence may come forward. */
  function picked(play) {
    let n = Math.round(play.lead * play.hz);
    if (play.holder[n] <= 0) n -= 1;
    const dummy = play.holder[n];
    if (!(dummy > 0)) return 0;
    while (n > 0 && play.holder[n - 1] === dummy) n -= 1;
    return Math.min(0, n / play.hz - play.lead);
  }
  function arrived(play, path, time) {
    if (time < 0) return false;
    const here = along(path, time);
    if (chases(play, along(path, 0))) {
      return time >= play.kick[1] && apart(here, play.kick.slice(2)) <= CATCH;
    }
    const { from, until } = target(play);
    return time >= from && time <= until && apart(here, ballAt(play, time)) <= REACH;
  }

  /* Where this defender was needed: where the kick landed, or the first place they could have met the
     player to stop. */
  function needed(play, path) {
    const from = along(path, 0);
    if (chases(play, from)) return play.kick.slice(2);
    const { from: gets, until } = target(play);
    for (let time = gets; time <= until; time += STEP) {
      const run = Math.max(0, time - TOP / PUSH) * TOP + Math.min(time, TOP / PUSH) ** 2 * PUSH / 2;
      const ball = ballAt(play, time);
      if (apart(from, ball) <= run + REACH) return ball.slice(0, 2);
    }
    return ballAt(play, until).slice(0, 2);
  }

  /* What a defender did. The same marks are used for the person practising and the real player. */
  function mark(play, path) {
    const begin = Math.max(-play.lead, -TAKE_OVER), finish = Math.min(ends(play), path.from + (path.spots.length - 1) * path.every);
    const from = along(path, begin), ruck = ballAt(play, 0), spot = needed(play, path);
    const across = spot[1] - from[1], kick = chases(play, along(path, 0)), stop = target(play), allowed = Math.max(begin, picked(play));
    const marks = {
      needed: spot, kick,
      choice: Math.abs(across) <= AHEAD ? "ahead" : "still", // or "right" or "wrong", once they have gone one way
      moved: null, // when they had gone that way
      onside: along(path, allowed)[0] >= Math.min(ruck[0] + BACK, 100, from[0]) - CREPT,
      pressed: [], // the jerseys of players they reached who then passed
      got: null, closest: null,
    };
    const steps = Math.floor((finish - begin) / STEP + 1e-6);
    for (let n = 0; n <= steps; n += 1) {
      const time = begin + n * STEP, here = along(path, time), ball = ballAt(play, time);
      const gone = here[1] - from[1];
      if (marks.choice === "still" && Math.abs(gone) >= SIDEWAYS) {
        marks.choice = Math.sign(gone) === Math.sign(across) ? "right" : "wrong";
        marks.moved = time;
      }
      if (time < 0) continue;
      if (kick) {
        if (time <= play.kick[1] + STEP) marks.closest = apart(here, spot);
      } else if (time >= stop.from && time <= stop.until) {
        marks.closest = Math.min(marks.closest ?? Infinity, apart(here, ball));
      } else if (time < stop.from && holderAt(play, time) > 0 && holderAt(play, time) !== play.holder[Math.round(play.lead * play.hz)]
          && apart(here, ball) <= REACH && !marks.pressed.includes(holderAt(play, time))) {
        marks.pressed.push(holderAt(play, time)); // reaching dummy half before the ball goes is no feat, so that is left out
      }
      if (arrived(play, path, time)) {
        marks.got = { time, gained: ball[0] - ruck[0], jersey: kick ? null : stop.jersey };
        break;
      }
    }
    return marks;
  }

  /* The person's marks beside the real defender's, whose own movement is only known if it was recorded. */
  function result(run) {
    const { play } = run;
    return {
      you: mark(play, run.path),
      real: play.recorded ? mark(play, recorded(play, play.defence[run.jersey].path)) : null,
      gained: ballAt(play, ends(play))[0] - ballAt(play, 0)[0],
    };
  }

  return { KEYS, TOP, STEP, TAKE_OVER, REACH, CATCH, along, ends, scene, fromKeys, towards, start, advance, mark, result };
})();
if (typeof module !== "undefined") module.exports = Practice;
