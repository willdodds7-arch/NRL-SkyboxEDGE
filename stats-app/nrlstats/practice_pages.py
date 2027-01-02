"""The practice pages: defend ten of an opponent's plays, or any one play."""

import re

from flask import abort, g, render_template, request, url_for

from . import antistrat_pages, explorer, practice
from .looks import CALLS


def ten_page(filters, us, them, shared):
    """Ten plays, one at a time. `done` in the address has two letters for each play so far:
    whether the person got there, then whether the real defender did, as y, n or - for not known."""
    turn = antistrat_pages.read_turn()
    asked, solid = antistrat_pages.dealt(filters, them, turn, " practice")
    done = [mark for mark in request.args.get("done", "").split(".") if re.fullmatch("[yn-]{2}", mark)][:len(asked)]
    chosen = asked[len(done)] if len(done) < len(asked) else None
    link = antistrat_pages.antistrat_link
    # The page's script puts its two letters on the end of this.
    onward = link("practice", filters, us, them, game=turn, done=".".join([*done, ""]))
    return render_template(
        "practice.html", us=g.teams[us], them=g.teams[them], number=len(done) + 1, total=len(asked), onward=onward,
        got=sum(mark[0] == "y" for mark in done), tried=sum(mark[0] != "-" for mark in done),
        real_got=sum(mark[1] == "y" for mark in done), real_known=sum(mark[1] != "-" for mark in done),
        again=link("practice", filters, us, them, game=turn + 1), **(about(chosen.play_id) if chosen else {"play": None}),
        shown=antistrat_pages.showing_on(chosen, solid, g.teams[them]["name"]) if chosen else [], ten=True, **shared)


def one_page(play_id):
    found = about(play_id)
    if not found["play"]:
        abort(404)
    more = url_for("practice", them=found["team"]["team_id"], us=found["opponent"]["team_id"], season=found["row"]["season"])
    return render_template("practice.html", ten=False, more=more, **found)


def about(play_id):
    """A play ready to run, with the words the page puts around it."""
    row, play = explorer.play(g.db, play_id), practice.scenario(g.db, play_id)
    if not row or not play:
        return {"play": None}
    other = row["away_team_id"] if row["team_id"] == row["home_team_id"] else row["home_team_id"]
    look = g.db.execute("SELECT call, kick_kind FROM looks WHERE play_id = ?", [play_id]).fetchone()
    return {"play": play, "row": row, "team": g.teams[row["team_id"]], "opponent": g.teams[other],
            "call": (look["kick_kind"] or CALLS[look["call"]]).lower() if look else None}
