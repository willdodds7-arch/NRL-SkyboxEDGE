"""Packs the database's tables into small plain text for the preview, and unpacks them.

Most values repeat, so each distinct value is written once in a list, and each
column is a string with one character for each row, saying which value it has.
Columns with the same name share a list. A full season is about a quarter of the
size it would be as rows.
"""

from collections import Counter

# Characters that JSON or UTF-8 would write longer, or not at all, are skipped:
# control characters, the quote mark, the backslash, and surrogates.
SKIPPED = {0x22, 0x5C, *range(0x7F, 0xA0), *range(0xD800, 0xE000)}
CODES = [chr(code) for code in range(0x20, 0x20000) if code not in SKIPPED]


def pack(db):
    """Every table as {"values": {column: list}, "tables": {table: {column: codes}}}."""
    # In the order schema.sql makes them, so each table comes after those it refers to.
    names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]
    tables, counts = {}, {}
    for name in names:
        rows = db.execute(f"SELECT * FROM {name}")
        columns = [column[0] for column in rows.description]
        held = list(zip(*rows)) or [()] * len(columns)
        tables[name] = dict(zip(columns, held))
        for column, values in tables[name].items():
            counts.setdefault(column, Counter()).update(values)
    # The commonest values get the shortest characters.
    values = {column: [value for value, _ in counter.most_common()] for column, counter in counts.items()}
    codes = {column: dict(zip(listed, CODES, strict=False)) for column, listed in values.items()}
    for column, listed in values.items():
        if len(listed) > len(CODES):
            raise ValueError(f"{column} has too many different values to pack: {len(listed):,}")
    return {"values": values, "tables": {
        name: {column: "".join(map(codes[column].__getitem__, held)) for column, held in table.items()}
        for name, table in tables.items()}}


def unpack(db, packed):
    """Puts the rows into `db`, whose tables must exist and be empty."""
    values = {column: dict(zip(CODES, listed)) for column, listed in packed["values"].items()}
    for name, table in packed["tables"].items():
        columns = [map(values[column].__getitem__, codes) for column, codes in table.items()]
        db.executemany(f"INSERT INTO {name} ({', '.join(table)}) VALUES ({', '.join('?' * len(table))})", zip(*columns))
    db.execute("ANALYZE")  # tells SQLite how big each table is, which halves the time of the slower pages
