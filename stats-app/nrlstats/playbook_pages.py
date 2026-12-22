"""The playbook pages: plays the club has saved, with its own players, notes and folders."""

from urllib.parse import urlsplit

from flask import abort, current_app, g, redirect, render_template, request, url_for

from . import queries
from .playbook import LIMITS, Playbook, copy_of, suggested_parts, with_parts
from .search_pages import window


def add_to(app, path):
    book = Playbook(path)

    @app.before_request
    def only_from_this_site():
        """Stops another site's page from changing the playbook through the visitor's browser."""
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                abort(403)

    def playbook():
        if request.method == "POST":
            copy = copy_of(g.db, request.form.getlist("play")) or abort(400)
            number = book.add(copy, request.form.get("title", ""), request.form.get("folder") or copy["team"])
            return redirect(url_for("saved_play", number=number), 303)
        items = book.all()
        folders = {}
        for item in items:
            folders.setdefault(item["folder"], []).append(item)
        chosen = request.args.get("folder")
        chosen = chosen if chosen in folders else None
        return render_template("playbook.html", folders=folders, chosen=chosen, total=len(items))

    def saved_play(number):
        item = book.get(number) or abort(404)
        if request.method == "POST":
            form = request.form
            parts = {person["player_id"]: form.get(f"part-{person['player_id']}", "") for person in item["copy"]["people"]}
            book.change(number, form.get("title", ""), form.get("folder", ""), form.get("notes", ""), parts)
            return redirect(url_for("saved_play", number=number), 303)
        fill = request.args.get("fill")
        fill = fill if fill in g.teams else None
        parts = suggested_parts(g.db, item["copy"], fill) if fill else item["parts"]
        steps = with_parts({**item, "parts": parts})
        return render_template(
            "saved_play.html", item=item, copy=item["copy"], steps=steps, parts=parts, fill=fill, limits=LIMITS,
            window=drawing_window(steps), folders=sorted({other["folder"] for other in book.all()}),
            in_data=queries.match_of_play(g.db, item["copy"]["steps"][0]["play_id"]) is not None)

    def remove(number):
        book.remove(number)
        return redirect(url_for("playbook"), 303)

    app.add_url_rule("/playbook", "playbook", playbook, methods=["GET", "POST"])
    app.add_url_rule("/playbook/<int:number>", "saved_play", saved_play, methods=["GET", "POST"])
    app.add_url_rule("/playbook/<int:number>/remove", "remove_saved", remove, methods=["POST"])
    app.jinja_env.globals["drawing_window"] = drawing_window
    app.jinja_env.globals["playbook_forgets"] = lambda: current_app.config.get("PLAYBOOK_FORGETS", False)


def drawing_window(steps):
    """The part of the field that holds everything in these steps."""
    spots = [spot for step in steps for thing in step["actions"]
             for spot in ((thing["x"], thing["y"]), (thing["end_x"], thing["end_y"])) if None not in spot]
    return window(spots or [(50, 34)])
