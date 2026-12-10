"""Guarded SQL validation: a single read-only SELECT, allowlisted functions only."""

import sqlglot
from sqlglot import exp

DENIED_FUNCS = {
    "read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto",
    "read_text", "read_blob", "glob", "parquet_scan", "csv_scan", "sniff_csv",
    "query", "query_table", "duckdb_settings", "getenv", "current_setting",
    "httpfs", "iceberg_scan", "delta_scan", "sqlite_scan", "postgres_scan",
}


class SQLValidationError(ValueError):
    pass


def validate_select(sql: str, allowed_tables: set[str]) -> str:
    """Return normalized SQL or raise SQLValidationError."""
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except sqlglot.errors.ParseError as e:
        raise SQLValidationError(f"parse error: {e}") from e

    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise SQLValidationError("exactly one statement is allowed")
    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.Union, exp.With)) and not tree.find(exp.Select):
        raise SQLValidationError("only SELECT statements are allowed")
    if isinstance(tree, (exp.Command, exp.Create, exp.Insert, exp.Update, exp.Delete,
                         exp.Drop, exp.Alter, exp.Copy, exp.Attach, exp.Pragma, exp.Set)):
        raise SQLValidationError("statement type not allowed")

    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if isinstance(table.this, exp.Func) or not isinstance(table.this, exp.Identifier):
            raise SQLValidationError("table functions are not allowed")
        name = table.name.lower()
        if table.db or table.catalog:
            raise SQLValidationError("qualified table names are not allowed")
        if name not in allowed_tables and name not in ctes:
            raise SQLValidationError(f"unknown table: {name}")

    for func in tree.find_all(exp.Func):
        fname = (func.sql_name() if not isinstance(func, exp.Anonymous) else func.name).lower()
        if fname in DENIED_FUNCS:
            raise SQLValidationError(f"function not allowed: {fname}")
    for anon in tree.find_all(exp.Anonymous):
        if anon.name.lower() in DENIED_FUNCS:
            raise SQLValidationError(f"function not allowed: {anon.name}")

    return tree.sql(dialect="duckdb")
