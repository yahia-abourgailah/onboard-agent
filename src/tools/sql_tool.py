import logging

from langchain_core.tools import tool

from database.postgres import run_query

logger = logging.getLogger("onboard_agent.tools")


@tool
def query_sql_db(sql_query: str) -> str:
    """Run a read-only SQL query against the interns' mentors and
    departments/facilities per floor databases and return the results.

    Write the SQL yourself based on the schema below.

    Table: mentors_for_interns
    Columns:
        id            INTEGER, primary key
        name          TEXT
        position      TEXT
        department    TEXT

    Table: departments
    Columns:
        id            INTEGER, primary key
        name          TEXT
        description   TEXT
        head          TEXT

    Table: departments_per_floor
    Columns:
        id:                           INTEGER, primary key
        floor:                        TEXT ("B2", "B1", "Ground", "First", "Second", "Third", "Fourth", "Fifth", "Sixth" only)
        departments_and_facilities:   TEXT

    Only SELECT statements are allowed, and only one statement per call.
    Always use PostgreSQL syntax. String comparisons are case-sensitive, so
    prefer ILIKE over = when matching names.
    If the question cannot be answered from this schema, do not call this
    tool at all — answer honestly instead.

    Args:
        sql_query: A complete, valid PostgreSQL SELECT statement.
    """
    # Validation, the read-only transaction and the row cap all live in
    # database.postgres.run_query, so there is exactly one place enforcing what
    # model-authored SQL may do.
    return run_query(sql_query)
