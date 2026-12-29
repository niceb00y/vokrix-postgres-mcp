#!/usr/bin/env python3
"""SQL tools for this account's own Postgres: execute_sql and search_objects."""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from decimal import Decimal

import psycopg2
import psycopg2.extras

MAX_ROWS = int(os.environ.get("POSTGRES_MCP_MAX_ROWS", "200"))
STATEMENT_TIMEOUT_MS = int(os.environ.get("POSTGRES_MCP_TIMEOUT_MS", "30000"))
OBJECT_TYPES = ("table", "view", "column", "function", "procedure", "index", "schema")


def _default(o):
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, (bytes, bytearray, memoryview)):
        return bytes(o).decode("utf-8", "replace")
    return str(o)


def _ok(payload):
    text = payload if isinstance(payload, str) else json.dumps(payload, default=_default, indent=1)
    return {"content": [{"type": "text", "text": text}]}


def _err(msg):
    return {"content": [{"type": "text", "text": str(msg)}], "isError": True}


def connect():
    conn = psycopg2.connect(
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        user=os.environ.get("POSTGRES_USER", "postgres"),
        password=os.environ.get("POSTGRES_PASSWORD", ""),
        dbname=os.environ.get("POSTGRES_DB", "vokrix"),
        connect_timeout=5,
    )
    conn.autocommit = True
    return conn


def _query(sql, params=(), limit=100):
    conn = connect()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SET statement_timeout = %s", (STATEMENT_TIMEOUT_MS,))
        cur.execute(sql, params)
        if not cur.description:
            return [], [], cur.rowcount
        cols = [d.name for d in cur.description]
        rows = [dict(r) for r in cur.fetchmany(limit)]
        cur.close()
        return cols, rows, None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def execute_sql(args):
    sql = str(args.get("sql") or "").strip()
    if not sql:
        return _err("sql is required - one statement, e.g. \"select * from bookings limit 20\".")
    try:
        limit = max(1, min(int(args.get("max_rows") or MAX_ROWS), 1000))
    except Exception:
        limit = MAX_ROWS
    conn = None
    try:
        conn = connect()
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SET statement_timeout = %s", (STATEMENT_TIMEOUT_MS,))
        cur.execute(sql)
        if cur.description:
            cols = [d.name for d in cur.description]
            rows = [dict(r) for r in cur.fetchmany(limit)]
            more = cur.fetchone() is not None
            out = {"columns": cols, "row_count": len(rows),
                   "rows": rows, "truncated": more}
            if more:
                out["note"] = "only the first %d rows came back - narrow the query or raise max_rows" % limit
        else:
            out = {"rowcount": cur.rowcount, "note": "statement executed"}
        cur.close()
        return _ok(out)
    except Exception as e:
        msg = getattr(e, "pgerror", None) or str(e)
        code = getattr(e, "pgcode", None)
        return _err(msg.strip() + (" (SQLSTATE %s)" % code if code else ""))
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _pattern(raw):
    p = str(raw or "%").strip() or "%"
    if "%" not in p and "_" not in p:
        p = "%" + p + "%"
    return p


def search_objects(args):
    otype = str(args.get("object_type") or "").strip().lower()
    if otype not in OBJECT_TYPES:
        return _err("object_type is required: one of " + ", ".join(OBJECT_TYPES))
    pat = _pattern(args.get("pattern"))
    table = str(args.get("table") or "").strip()
    try:
        limit = max(1, min(int(args.get("limit") or 100), 500))
    except Exception:
        limit = 100

    if otype == "schema":
        sql = ("select nspname as name from pg_namespace "
               "where nspname not like 'pg\\_%%' and nspname <> 'information_schema' "
               "and nspname ilike %s order by 1 limit %s")
        params = (pat, limit)
    elif otype in ("table", "view"):
        sql = ("select table_schema as schema, table_name as name "
               "from information_schema.tables "
               "where table_schema not in ('pg_catalog', 'information_schema') "
               "and table_type = %s and table_name ilike %s order by 1, 2 limit %s")
        params = ("BASE TABLE" if otype == "table" else "VIEW", pat, limit)
    elif otype == "column":
        if table:
            sql = ("select table_schema as schema, table_name as table, column_name as column, "
                   "data_type as type, is_nullable as nullable, column_default as default_value "
                   "from information_schema.columns where table_name = %s "
                   "order by 1, 2, ordinal_position limit %s")
            params = (table, limit)
        else:
            sql = ("select table_schema as schema, table_name as table, column_name as column, "
                   "data_type as type, is_nullable as nullable, column_default as default_value "
                   "from information_schema.columns "
                   "where table_schema not in ('pg_catalog', 'information_schema') "
                   "and (column_name ilike %s or table_name ilike %s) "
                   "order by 1, 2, ordinal_position limit %s")
            params = (pat, pat, limit)
    elif otype == "index":
        if table:
            sql = ("select tablename as table, indexname as name, indexdef as definition "
                   "from pg_indexes where tablename = %s order by 1, 2 limit %s")
            params = (table, limit)
        else:
            sql = ("select tablename as table, indexname as name, indexdef as definition "
                   "from pg_indexes where indexname ilike %s order by 1, 2 limit %s")
            params = (pat, limit)
    else:
        kind = "f" if otype == "function" else "p"
        sql = ("select n.nspname as schema, p.proname as name, "
               "pg_get_function_identity_arguments(p.oid) as args, "
               "pg_get_function_result(p.oid) as returns "
               "from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
               "where n.nspname not in ('pg_catalog', 'information_schema') "
               "and p.prokind = %s and p.proname ilike %s order by 1, 2 limit %s")
        params = (kind, pat, limit)

    try:
        _cols, rows, _ = _query(sql, params, limit)
        return _ok({"object_type": otype, "count": len(rows), "objects": rows})
    except Exception as e:
        msg = getattr(e, "pgerror", None) or str(e)
        return _err(msg.strip())


def tool_names():
    return ("execute_sql", "search_objects")


def tool_schemas():
    return [
        {"name": "execute_sql",
         "description": ("Run one SQL statement against this account's own Postgres database "
                         "(database 'vokrix'). Use it to create tables, insert, update and select. "
                         "A select comes back as columns plus rows - the first 200 by default, "
                         "max_rows up to 1000. Statements have a 30 second timeout."),
         "inputSchema": {"type": "object", "properties": {
             "sql": {"type": "string", "description": "One SQL statement"},
             "max_rows": {"type": "integer", "description": "How many rows to return, default 200, max 1000"}},
             "required": ["sql"]}},
        {"name": "search_objects",
         "description": ("Search the database catalog: tables, views, columns, functions, "
                         "procedures, indexes or schemas by name. Call it before writing SQL so "
                         "the table and column names are the real ones."),
         "inputSchema": {"type": "object", "properties": {
             "object_type": {"type": "string",
                             "description": "table | view | column | function | procedure | index | schema"},
             "pattern": {"type": "string", "description": "Name pattern, e.g. booking or price. Default %"},
             "table": {"type": "string", "description": "Restrict columns or indexes to one table"},
             "limit": {"type": "integer", "description": "Max results, default 100, max 500"}},
             "required": ["object_type"]}},
    ]


def call_tool(name, args):
    if name == "execute_sql":
        return execute_sql(args or {})
    if name == "search_objects":
        return search_objects(args or {})
    return _err("Unknown tool: %s" % name)
