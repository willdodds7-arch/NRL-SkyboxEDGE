// The rules behind the tagging page: what happens after each play, the match clock, the score and
// the words for a play. Nothing here touches the page, so tests/tagging.test.js can run it alone.
// Places are [x, y] in metres as the video shows the field, and tagged.py turns them round later.

(function (global) {
  "use strict";
  const HALF = 2400; // seconds
  const other = (side) => (side === "home" ? "away" : "home");
  const between = (value, low, high) => Math.min(Math.max(value, low), high);

  // The side attacking to the right. Teams change ends at half time.
  function right(doc, half) {
    const first = doc.right["1"] || "home";
    return doc.right[half] || (half === 2 ? other(first) : first);
  }
  // Turns a place to or from the view of a team attacking to the right. It works both ways.
  function turn(doc, half, side, [x, y]) {
    return right(doc, half) === side ? [x, y] : [100 - x, 68 - y];
  }

  // Where play starts again after a stoppage: not in-goal, on the line or hard against touch.
  const inside = (spot, line, touch) => spot && [between(spot[0], line, 100 - line), between(spot[1], touch, 68 - touch)];

  // What the tagger should expect after this play. Anything here can be corrected on the page.
  function after(play, doc) {
    const { half, team, to } = play;
    const them = other(team);
    const open = (side, tackle, start, from) => ({ phase: "open", half, team: side, tackle, start, from });
    const kickOff = (side) => ({ phase: "kick-off", half, team: side, tackle: null, start: null, from: [50, 34] });
    const tap20 = (side) => open(side, 0, "20 m tap", turn(doc, half, side, [20, 34]));

    if (play.kind === "goal") {
      if (play.goal.outcome === "Goal" || play.goal.type === "Conversion") return kickOff(them);
      return tap20(them);
    }
    if (play.kind === "restart") {
      const { type, outcome } = play.kick;
      if (type === "Touch finder" && (outcome === "Touch" || !outcome)) return open(team, 1, "Penalty", inside(to, 10, 10));
      const start = type === "Touch finder" ? "Kick return" : type;
      if (outcome === "Regathered") return open(team, 1, start, inside(to, 1, 1));
      if (outcome === "Knocked on by them") return open(team, 1, "Error", inside(to, 10, 10));
      if (outcome === "Touch" || outcome === "Dead") {
        return open(them, 1, "Penalty", type === "Kick-off" ? [50, 34] : turn(doc, half, them, [90, 34]));
      }
      return open(them, 1, start, inside(to, 1, 1));
    }
    if (play.kind === "kick") {
      const { type, outcome } = play.kick;
      if (type === "Field goal") return outcome === "Goal" ? kickOff(them) : tap20(them);
      switch (outcome) {
        case "Try": return { phase: "conversion", half, team, tackle: null, start: null, from: to };
        case "Regathered": return open(team, play.tackle, null, inside(to, 1, 1));
        case "Forced drop-out": return { phase: "drop-out", half, team: them, tackle: null, start: null, from: turn(doc, half, them, [0, 34]) };
        case "Knocked on by them": return open(team, 1, "Error", inside(to, 10, 10));
        case "40/20": return open(team, 1, "40/20", inside(to, 10, 20));
        case "Touch": return open(them, 1, "Scrum", inside(to, 10, 20));
        case "Dead": return tap20(them);
        default: return open(them, 1, "Kick return", inside(to, 1, 1));
      }
    }
    switch (play.result) {
      case "Try": return { phase: "conversion", half, team, tackle: null, start: null, from: to };
      case "Error": return open(them, 1, "Error", inside(to, 10, 10));
      case "Touch": return open(them, 1, "Scrum", inside(to, 10, 20));
      case "Penalty": return { ...open(other(play.penalty.team), 1, "Penalty", inside(to, 1, 1)), phase: "penalty" };
      default:
        if (play.restart) return open(team, 1, "Set restart", inside(to, 1, 1));
        if (play.tackle === 6) return open(them, 1, "Handover", inside(to, 1, 1));
        return open(team, play.tackle === null ? null : play.tackle + 1, null, inside(to, 1, 1));
    }
  }

  // What is happening now: what the tagger said, or else what follows from the last play.
  function now(doc) {
    if (doc.now) return doc.now;
    const last = doc.plays[doc.plays.length - 1];
    return last ? after(last, doc) : { phase: "kick-off", half: 1, team: "home", tackle: null, start: null, from: [50, 34] };
  }

  // The other half's kick-off goes to the team that did not start the match.
  function nextHalf(doc) {
    const { half } = now(doc);
    const first = doc.plays.find((play) => play.half === 1 && play.kind === "restart");
    const team = first ? (half % 2 ? other(first.team) : first.team) : "home";
    return { phase: "kick-off", half: half + 1, team, tackle: null, start: null, from: [50, 34] };
  }

  // Match seconds at a moment of the video. `sync` is the last time that both were known. A half
  // of video runs longer than 40 minutes, because of time off, so the clock waits at the end.
  function clockAt(doc, half, seconds) {
    const start = (half - 1) * HALF;
    const { sync } = doc;
    if (!sync || sync.half !== half) return start;
    return Math.round(between(sync.clock + seconds - sync.t, start, start + HALF - 1));
  }

  function score(doc) {
    const points = { home: 0, away: 0 };
    for (const play of doc.plays) {
      if (play.result === "Try") points[play.team] += 4;
      const shot = play.kind === "goal" ? play.goal : play.kick && play.kick.type === "Field goal" ? play.kick : null;
      if (!shot || shot.outcome !== "Goal") continue;
      if (shot.type !== "Field goal") points[play.team] += 2;
      else {
        const from = shot.from || play.from;
        points[play.team] += from && turn(doc, play.half, play.team, from)[0] < 60 ? 2 : 1;
      }
    }
    return points;
  }

  // "on their own 30 m line", from the view of the team with the ball.
  function place(doc, half, side, spot) {
    if (!spot) return "";
    const x = Math.round(turn(doc, half, side, spot)[0]);
    if (x < 0 || x > 100) return x < 0 ? "in their own in-goal" : "in-goal";
    if (x === 50) return "on halfway";
    return x < 50 ? `on their own ${x}\u00a0m line` : `${100 - x}\u00a0m out`;
  }

  // One line for the list of plays. `who` gives a player's name from a side and a number.
  function words(play, doc, who) {
    const person = (side, jersey) => (jersey ? who(side, jersey) : "");
    const at = place(doc, play.half, play.team, play.to);
    const join = (...parts) => parts.filter(Boolean).join(" ");
    let text;
    if (play.kind === "goal") text = join(play.goal.type, play.goal.outcome === "Goal" ? "kicked" : "missed", play.goal.by && `by ${person(play.team, play.goal.by)}`);
    else if (play.kick) {
      const { type, by, outcome } = play.kick;
      text = join(type, by && `by ${person(play.team, by)}`, at && type !== "Field goal" && `landing ${at}`) + (outcome ? `, ${outcome[0].toLowerCase()}${outcome.slice(1)}` : "");
    } else {
      const man = person(play.team, play.runner);
      text = {
        Tackle: join(man, man ? "tackled" : "Tackled", at),
        Try: man ? `Try to ${man}` : "Try",
        Error: join((play.error && play.error.type) || "Error", play.error && play.error.by && `by ${person(play.team, play.error.by)}`),
        Touch: join(man, man ? "went into touch" : "Into touch"),
        Penalty: play.penalty ? join("Penalty against", who(play.penalty.team, play.penalty.by || null), play.penalty.type && `for ${play.penalty.type.toLowerCase()}`) : "Penalty",
      }[play.result];
      if (play.broke) text += ", line break";
      if (play.restart) text += ", six again";
    }
    const passes = (play.passes || []).length;
    return passes ? `${text}, after ${passes} ${passes === 1 ? "pass" : "passes"}` : text;
  }

  const link = (address) => {
    const found = /(?:youtu\.be\/|[?&]v=|\/(?:embed|live|shorts)\/)([\w-]{11})(?![\w-])/.exec(address);
    return found ? found[1] : null;
  };

  const Tagging = { HALF, other, right, turn, after, now, nextHalf, clockAt, score, place, words, link };
  if (typeof module !== "undefined") module.exports = Tagging;
  else global.Tagging = Tagging;
})(typeof window === "undefined" ? globalThis : window);
