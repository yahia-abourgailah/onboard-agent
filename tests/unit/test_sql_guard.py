"""Tests for the SQL tool's statement guard.

The model writes this SQL itself, so `_reject` is a hostile-input boundary.
The read-only transaction in run_query is the real enforcement, but these pin
the cheap checks that run before a connection is ever taken from the pool.
"""

import pytest

from database.postgres import _reject


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM departments",
        "  select name from mentors_for_interns  ",
        "SELECT * FROM departments;",
        "WITH d AS (SELECT * FROM departments) SELECT * FROM d",
    ],
)
def test_allows_read_only_statements(query: str) -> None:
    assert _reject(query) is None


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM departments",
        "UPDATE departments SET head = 'x'",
        "INSERT INTO departments VALUES (1)",
        "DROP TABLE departments",
        "TRUNCATE departments",
    ],
)
def test_rejects_writes(query: str) -> None:
    assert _reject(query) == "Error: only SELECT statements are allowed. No query was run."


@pytest.mark.parametrize(
    "query",
    [
        "SELECT 1; DROP TABLE departments",
        "SELECT 1;DELETE FROM departments",
        "SELECT 1 ; UPDATE departments SET head = 'x' ;",
    ],
)
def test_rejects_stacked_statements(query: str) -> None:
    """psycopg executes multiple statements in a single execute() call, unlike
    sqlite3 — so a trailing statement after a legal SELECT would otherwise run.
    """
    assert _reject(query) == "Error: only a single statement may be run. No query was run."


def test_rejects_empty_query() -> None:
    assert _reject("   ") == "Error: an empty query was provided. No query was run."


def test_one_trailing_semicolon_is_not_a_second_statement() -> None:
    """The common, legitimate case must not be mistaken for statement stacking."""
    assert _reject("SELECT * FROM departments;   ") is None
