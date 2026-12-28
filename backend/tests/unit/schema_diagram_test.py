"""The diagram in docs/architecture/SCHEMA.md draws the database as ``sql/init.sql`` creates it.

Every table, with its columns in order, their types and which are keys, and a line for every foreign
key. A schema change without its diagram, or the other way round, fails here. The words on the lines
and the notes beside columns aren't checked. ``schema_migrations`` is the one table created elsewhere
(``scripts/migrate.py``).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PAGE = (ROOT / "docs/architecture/SCHEMA.md").read_text()
SQL = "\n".join((ROOT / name).read_text() for name in ("sql/init.sql", "scripts/migrate.py"))

# How the diagram writes a type; any other is written as it is in the SQL.
TYPES = {
    "integer": "int",
    "serial": "int",
    "smallint": "int",
    "bigserial": "bigint",
    "double precision": "double",
    "bool": "boolean",
}
# Lines for rows copied by a trigger, not a foreign key.
NOT_FOREIGN_KEYS = {("region_standings", "region_standings_archive")}
CONSTRAINTS = {"PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CONSTRAINT", "EXCLUDE"}

Table = dict[str, tuple[str, frozenset[str]]]


def _split(body: str) -> list[str]:
    """The items of a CREATE TABLE's body: split at commas outside brackets and quotes."""
    items, depth, quoted, start = [], 0, False, 0
    for i, char in enumerate(body):
        if char == "'":
            quoted = not quoted
        elif not quoted:
            depth += (char == "(") - (char == ")")
            if char == "," and depth == 0:
                items.append(body[start:i])
                start = i + 1
    return [" ".join(item.split()) for item in [*items, body[start:]] if item.strip()]


def _names(columns: str) -> list[str]:
    """The names in a constraint's list of columns."""
    return [name.strip() for name in columns.split(",")]


def _type(sql: str) -> str:
    """A column's type as the diagram writes it."""
    name = re.match(r"double precision|\w+", sql, re.I).group(0).lower()
    return TYPES.get(name, name)


def _sql_schema() -> tuple[dict[str, Table], set[tuple[str, str]]]:
    """Each table the SQL creates, and each (parent, child) pair a foreign key joins."""
    sql = re.sub(r"--[^\n]*", "", SQL)
    enums = {name.lower() for name in re.findall(r"CREATE TYPE (\w+) AS ENUM", sql)}
    tables: dict[str, Table] = {}
    parents: set[tuple[str, str]] = set()
    for table, body in re.findall(r"^CREATE TABLE IF NOT EXISTS (\w+) \(\n(.*?)^\)", sql, re.S | re.M):
        types: dict[str, str] = {}
        keys: dict[str, set[str]] = {}
        for item in _split(body):
            parents |= {(parent, table) for parent in re.findall(r"\bREFERENCES (\w+)", item)}
            if re.match(r"\w+", item).group(0).upper() in CONSTRAINTS:
                for kind, columns in re.findall(r"(PRIMARY|FOREIGN) KEY \(([^)]*)\)", item):
                    for column in _names(columns):
                        keys[column].add(f"{kind[0]}K")
                continue
            column, rest = item.split(maxsplit=1)
            types[column] = "text" if _type(rest) in enums else _type(rest)
            keys[column] = {key for key, words in (("PK", "PRIMARY KEY"), ("FK", "REFERENCES")) if words in rest}
        tables[table] = {column: (types[column], frozenset(keys[column])) for column in types}
    altered = r"ALTER TABLE (\w+)\s+ADD CONSTRAINT \w+\s+FOREIGN KEY \(([^)]*)\) REFERENCES (\w+)"
    for table, columns, parent in re.findall(altered, sql):
        parents.add((parent, table))
        for column in _names(columns):
            kind, held = tables[table][column]
            tables[table][column] = (kind, held | {"FK"})
    return tables, parents


def _diagram() -> tuple[dict[str, Table], set[tuple[str, str]]]:
    """Each table the diagram draws, and each (parent, child) pair it joins with a line."""
    diagram = re.search(r"```mermaid\nerDiagram\n(.*?)```", PAGE, re.S).group(1)
    tables = {}
    for table, body in re.findall(r"^    (\w+) \{\n(.*?)^    \}", diagram, re.S | re.M):
        columns = re.findall(r"^\s+(\w+) (\w+)([^\"\n]*)", body, re.M)
        tables[table] = {
            name: (TYPES.get(kind, kind), frozenset(re.findall(r"\w+", keys))) for kind, name, keys in columns
        }
    return tables, set(re.findall(r"^    (\w+) \S+--\S+ (\w+) :", diagram, re.M))


SQL_TABLES, SQL_PARENTS = _sql_schema()
DRAWN_TABLES, DRAWN_PARENTS = _diagram()


def test_the_diagram_has_every_table():
    """No table is missing from the diagram, and none is drawn that the SQL doesn't create."""
    assert set(DRAWN_TABLES) == set(SQL_TABLES)


@pytest.mark.parametrize("table", sorted(SQL_TABLES))
def test_the_diagram_has_the_tables_columns(table: str):
    """A table is drawn with its columns, in order, with their types and keys."""
    assert list(DRAWN_TABLES.get(table, {}).items()) == list(SQL_TABLES[table].items())


def test_the_diagram_has_a_line_for_every_foreign_key():
    """Two tables are joined when a foreign key joins them, and not otherwise."""
    assert DRAWN_PARENTS - NOT_FOREIGN_KEYS == SQL_PARENTS


@pytest.mark.parametrize("table", sorted(SQL_TABLES))
def test_the_page_describes_the_table(table: str):
    """Each table is described on the page as well as drawn."""
    assert f"`{table}`" in PAGE.split("## Diagram")[0]
