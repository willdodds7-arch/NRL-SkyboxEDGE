"""What is behind one finding: where on the field, which plays, who, and game by game."""

from . import explorer
from .actions import AREAS, SIDES
from .wording import AREAS as PLACES, amount, situation

EXAMPLES, NAMES = 5, 3
NOTABLE = 0.05  # a part of the field is worth a mention when its share is this far above usual


def look_behind(search, finding):
    here, rest = search.links(finding)
    found = {"games": game_by_game(search, finding), "plays": None}
    if here is None:
        return found
    filters, usual = search.filters.changed(**here), search.filters.changed(**rest)
    if _is_result(finding, filters.type):
        filters, usual = (explorer.replace(each, marked="yes") for each in (filters, usual))
    column = "other_player_id" if finding.dimension == "receiver" else "player_id"
    order, clearest = _clearest(finding, filters.type)
    examples = explorer.one_from_each_game(search.db, filters, order, clearest, EXAMPLES)
    found["plays"] = examples
    if examples:
        found.update(clearest=clearest, map=field_map(search.db, filters, usual), action=filters.action,
                     at=filters.at, people=[] if finding.player else explorer.people(search.db, filters, column, NAMES))
    return found


def _is_result(finding, kind):
    """Whether the finding is about how plays went, so that only those that went that way show it."""
    return kind not in ("ruck", "error", "penalty") and not (
        finding.average or finding.per or finding.is_share)


def _clearest(finding, kind):
    """The order that puts the best examples first, and whether it is by a measurement."""
    sql = finding.average.sql if finding.average else "a.seconds" if kind == "ruck" and not finding.is_share else ""
    if isinstance(sql, str) and sql:
        return f"{sql} {'DESC' if finding.gap > 0 else 'ASC'}", True
    return "p.number", False


def field_map(db, filters, usual):
    """The share of the plays in each part of the field, and where that is most above usual."""
    ours, theirs = (explorer.places(db, each) for each in (filters, usual))
    if not ours or not theirs:
        return None
    n, m = sum(ours.values()), sum(theirs.values())
    cells = [{"x": 20 * column, "lane": lane, "share": ours.get((side, area), 0) / n,
              "usual": theirs.get((side, area), 0) / m,
              "words": f"{situation('side', side)}, {PLACES[area]}"}
             for column, area in enumerate(AREAS) for lane, side in enumerate(SIDES)]
    most = max(cell["share"] for cell in cells)
    for cell in cells:
        cell["weight"] = cell["share"] / most
    top = max(cells, key=lambda cell: cell["share"] - cell["usual"])
    top["stands_out"] = top["share"] - top["usual"] >= NOTABLE
    return {"cells": cells, "top": top}


def game_by_game(search, finding):
    """The number in each game, in order, with the usual number to compare it with."""
    first, second = finding.groups
    groups = [(second, False), (first, True)] if finding.kind == "change" else [(first, True)]
    played = [(match_id, games[match_id], recent) for match_id in search.order
              for games, recent in groups if match_id in games]
    rates = [total / n for _, (total, n), _ in played]
    usual = finding.rates[1]
    high = max([*rates, usual]) or 1
    return {
        "bars": [{"round": search.rounds[match_id], "height": 100 * rate / high,
                  "value": amount(finding, search.filters.type, rate),
                  "recent": recent} for (match_id, _, recent), rate in zip(played, rates)],
        "line": 100 * usual / high, "usual": amount(finding, search.filters.type, usual),
        "beyond": sum((rate > usual) == (finding.gap > 0) and rate != usual
                      for rate, (_, _, recent) in zip(rates, played) if recent), "of": len(first),
    }
