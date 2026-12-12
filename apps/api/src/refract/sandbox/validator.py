"""Guarded SQL validation: a single read-only SELECT, allowlisted functions only."""

import sqlglot
from sqlglot import exp

# Only these scalar/aggregate/window functions may appear in a query. Everything that touches files, settings,
# the environment or extensions is simply absent, so a function we did not think of is refused by default.
ALLOWED_FUNCS = {
    # boolean / operators that sqlglot models as functions
    "and", "or", "not", "xor", "if", "case", "coalesce", "nullif", "ifnull", "greatest", "least",
    "cast", "try_cast", "between", "in", "like", "ilike", "is_null", "isnull",
    # aggregates
    "sum", "count", "avg", "mean", "min", "max", "median", "mode", "stddev", "stddev_pop", "stddev_samp",
    "variance", "var_pop", "var_samp", "count_if", "countif", "approx_count_distinct", "approx_distinct",
    "arg_min", "arg_max", "any_value", "first", "last", "bool_and", "bool_or", "quantile_cont",
    "quantile_disc", "quantile", "percentile_cont", "percentile_disc", "string_agg", "listagg",
    "corr", "covar_pop", "covar_samp", "product", "sumif", "avgif",
    # window
    "rank", "dense_rank", "row_number", "percent_rank", "cume_dist", "ntile", "lag", "lead",
    "first_value", "last_value", "nth_value",
    # math
    "abs", "round", "ceil", "ceiling", "floor", "sqrt", "pow", "power", "exp", "ln", "log", "log2", "log10",
    "sign", "mod", "trunc",
    # date and time
    "date_trunc", "timestamp_trunc", "datetrunc", "date_part", "extract", "year", "month", "day", "week",
    "quarter", "dayofweek", "dayofmonth", "dayofyear", "hour", "minute", "second", "strftime", "strptime",
    "date_diff", "datediff", "date_add", "date_sub", "datesub", "dateadd", "last_day", "make_date",
    "current_date", "current_timestamp", "now", "to_date", "to_timestamp", "epoch", "date", "timestamp",
    "ts_or_ds_to_date", "ts_or_ds_add", "ts_or_ds_diff", "time_str_to_time", "str_to_time",
    "time_to_str", "datestrtodate", "date_str_to_date", "cast_to_date", "monthname", "dayname", "interval",
    # strings
    "lower", "upper", "length", "len", "trim", "ltrim", "rtrim", "substr", "substring", "replace",
    "concat", "concat_ws", "left", "right", "split_part", "regexp_replace", "regexp_matches", "regexp_like",
    "regexp_extract", "starts_with", "ends_with", "contains", "strpos", "position", "instr", "reverse",
    "lpad", "rpad", "initcap", "format", "printf", "levenshtein", "md5", "hash", "try", "tostring",
    # misc
    "typeof", "round_even", "row", "struct_pack", "list_value", "unnest", "generate_series", "range",
}


class SQLValidationError(ValueError):
    pass


_QUERY_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)
_FORBIDDEN_NODES = (exp.Command, exp.Create, exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Alter, exp.Copy,
                    exp.Attach, exp.Detach, exp.Pragma, exp.Set, exp.Use, exp.Transaction, exp.Commit,
                    exp.Rollback, exp.Merge, exp.Describe, exp.Show, exp.LoadData)


def _root_query(tree: exp.Expression) -> bool:
    node = tree
    if isinstance(node, exp.Subquery):
        node = node.this
    return isinstance(node, _QUERY_ROOTS)


def validate_select(sql: str, allowed_tables: set[str]) -> str:
    """Return normalized SQL or raise SQLValidationError."""
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except sqlglot.errors.ParseError as e:
        raise SQLValidationError(f"parse error: {e}") from e
    except sqlglot.errors.TokenError as e:
        raise SQLValidationError(f"parse error: {e}") from e

    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise SQLValidationError("exactly one statement is allowed")
    tree = statements[0]

    # The statement itself must be a query (a WITH clause hangs off a Select in sqlglot, so the root is still one).
    if not _root_query(tree):
        raise SQLValidationError("only SELECT statements are allowed")
    # Reject DDL/DML/control statements anywhere in the tree (e.g. smuggled into a CTE or subquery).
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise SQLValidationError("statement type not allowed")
        if isinstance(node, exp.Into):
            raise SQLValidationError("SELECT INTO is not allowed")

    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise SQLValidationError("table functions are not allowed")
        name = table.name.lower()
        if table.db or table.catalog:
            raise SQLValidationError("qualified table names are not allowed")
        if name not in allowed_tables and name not in ctes:
            raise SQLValidationError(f"unknown table: {name}")
    # Table-valued functions in FROM (read_csv(...), glob(...), unnest on files, ...) are never needed.
    for node in tree.find_all(exp.Unnest, exp.Lateral, exp.Values):
        if isinstance(node, exp.Lateral):
            raise SQLValidationError("table functions are not allowed")

    for func in tree.find_all(exp.Func):
        fname = (func.name if isinstance(func, exp.Anonymous) else func.sql_name()).lower()
        if fname not in ALLOWED_FUNCS:
            raise SQLValidationError(f"function not allowed: {fname}")
    for node in tree.find_all(exp.Star):
        pass  # SELECT * is fine: the views are the only tables

    return tree.sql(dialect="duckdb")
