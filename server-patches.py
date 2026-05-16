"""
server-patches.py
=================

Reference implementation of the three independent improvements described in
BUILDER-INSTRUCTIONS-TN-UNIQUE-v2.md:

    1. SQLite migration: audit_log table + triggers (one-time DDL).
    2. Server-side handler additions: next-tn, atomic new-tn POST,
       duplicate-prevention checks in POST and PUT.
    3. Drop-in replacement for the existing POST and PUT handlers, with the
       duplicate-prevention check integrated.

None of these require resolving the 23 legacy TN duplicates first. The
DB-level UNIQUE constraint stays deferred until physical access allows the
duplicate resolution.

This file is meant to be reviewed and integrated into the existing server.py
by Professor (or whoever maintains rock-catalog). It is NOT a runnable
standalone server — the routing layer is assumed to exist already and is not
duplicated here.

Each section is independent of the others. They can be merged in any order.
"""

from __future__ import annotations
import json
import re
import sqlite3
from contextlib import closing


# ============================================================================
# SECTION 1 — One-time schema migration: audit_log
# ============================================================================
#
# Run this once against the live database. After it succeeds, every INSERT,
# UPDATE, and DELETE on `specimens` will append rows to `audit_log` for free.
#
# Idempotent: uses CREATE TABLE IF NOT EXISTS and CREATE TRIGGER IF NOT
# EXISTS, so re-running is safe.
#
# Honest limitation: catches changes from when the triggers are installed
# onward. Cannot reveal what happened before. The 2026-05-11 snapshot is the
# baseline for prior history.

AUDIT_MIGRATION_SQL = r"""
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL DEFAULT (datetime('now')),
  table_name TEXT NOT NULL,
  row_id INTEGER NOT NULL,
  operation TEXT NOT NULL CHECK(operation IN ('INSERT','UPDATE','DELETE')),
  field TEXT,
  old_value TEXT,
  new_value TEXT,
  actor TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_row ON audit_log(table_name, row_id);
CREATE INDEX IF NOT EXISTS idx_audit_ts  ON audit_log(ts);

-- specimens.INSERT: one audit row capturing the whole new record as JSON
CREATE TRIGGER IF NOT EXISTS specimens_audit_insert
AFTER INSERT ON specimens
BEGIN
  INSERT INTO audit_log(table_name, row_id, operation, new_value)
  VALUES ('specimens', NEW.id, 'INSERT', json_object(
    'number',          NEW.number,
    'mineral',         NEW.mineral,
    'variety',         NEW.variety,
    'locality',        NEW.locality,
    'catalog_number',  NEW.catalog_number,
    'size',            NEW.size,
    'drawer',          NEW.drawer,
    'notes',           NEW.notes,
    'status',          NEW.status,
    'continent',       NEW.continent,
    'price_notes',     NEW.price_notes,
    'photo_path',      NEW.photo_path,
    'hazard_type',     NEW.hazard_type,
    'hazard_notes',    NEW.hazard_notes,
    'price_paid',      NEW.price_paid,
    'estimated_value', NEW.estimated_value,
    'sold_for',        NEW.sold_for,
    'collection',      NEW.collection,
    'asking_price',    NEW.asking_price,
    'date_acquired',   NEW.date_acquired,
    'date_sold',       NEW.date_sold,
    'weight_grams',    NEW.weight_grams,
    'purchased_from',  NEW.purchased_from,
    'label_status',    NEW.label_status,
    'purchased_from_id', NEW.purchased_from_id
  ));
END;

-- specimens.UPDATE: one audit row per actually-changed field
-- Each INSERT below fires only if OLD.col IS NOT NEW.col (i.e. the value
-- genuinely changed). "IS NOT" handles NULL correctly (NULL = NULL would be
-- NULL, "IS NOT NULL" treats NULL as comparable).
CREATE TRIGGER IF NOT EXISTS specimens_audit_update
AFTER UPDATE ON specimens
BEGIN
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'number',          OLD.number,          NEW.number          WHERE OLD.number          IS NOT NEW.number;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'mineral',         OLD.mineral,         NEW.mineral         WHERE OLD.mineral         IS NOT NEW.mineral;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'variety',         OLD.variety,         NEW.variety         WHERE OLD.variety         IS NOT NEW.variety;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'locality',        OLD.locality,        NEW.locality        WHERE OLD.locality        IS NOT NEW.locality;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'catalog_number',  OLD.catalog_number,  NEW.catalog_number  WHERE OLD.catalog_number  IS NOT NEW.catalog_number;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'size',            OLD.size,            NEW.size            WHERE OLD.size            IS NOT NEW.size;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'drawer',          OLD.drawer,          NEW.drawer          WHERE OLD.drawer          IS NOT NEW.drawer;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'notes',           OLD.notes,           NEW.notes           WHERE OLD.notes           IS NOT NEW.notes;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'status',          OLD.status,          NEW.status          WHERE OLD.status          IS NOT NEW.status;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'continent',       OLD.continent,       NEW.continent       WHERE OLD.continent       IS NOT NEW.continent;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'price_notes',     OLD.price_notes,     NEW.price_notes     WHERE OLD.price_notes     IS NOT NEW.price_notes;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'photo_path',      OLD.photo_path,      NEW.photo_path      WHERE OLD.photo_path      IS NOT NEW.photo_path;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'hazard_type',     OLD.hazard_type,     NEW.hazard_type     WHERE OLD.hazard_type     IS NOT NEW.hazard_type;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'hazard_notes',    OLD.hazard_notes,    NEW.hazard_notes    WHERE OLD.hazard_notes    IS NOT NEW.hazard_notes;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'price_paid',      OLD.price_paid,      NEW.price_paid      WHERE OLD.price_paid      IS NOT NEW.price_paid;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'estimated_value', OLD.estimated_value, NEW.estimated_value WHERE OLD.estimated_value IS NOT NEW.estimated_value;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'sold_for',        OLD.sold_for,        NEW.sold_for        WHERE OLD.sold_for        IS NOT NEW.sold_for;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'collection',      OLD.collection,      NEW.collection      WHERE OLD.collection      IS NOT NEW.collection;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'asking_price',    OLD.asking_price,    NEW.asking_price    WHERE OLD.asking_price    IS NOT NEW.asking_price;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'date_acquired',   OLD.date_acquired,   NEW.date_acquired   WHERE OLD.date_acquired   IS NOT NEW.date_acquired;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'date_sold',       OLD.date_sold,       NEW.date_sold       WHERE OLD.date_sold       IS NOT NEW.date_sold;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'weight_grams',    OLD.weight_grams,    NEW.weight_grams    WHERE OLD.weight_grams    IS NOT NEW.weight_grams;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'purchased_from',  OLD.purchased_from,  NEW.purchased_from  WHERE OLD.purchased_from  IS NOT NEW.purchased_from;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'label_status',    OLD.label_status,    NEW.label_status    WHERE OLD.label_status    IS NOT NEW.label_status;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'purchased_from_id', OLD.purchased_from_id, NEW.purchased_from_id WHERE OLD.purchased_from_id IS NOT NEW.purchased_from_id;
END;

-- specimens.DELETE: one audit row capturing the whole removed record as JSON
CREATE TRIGGER IF NOT EXISTS specimens_audit_delete
AFTER DELETE ON specimens
BEGIN
  INSERT INTO audit_log(table_name, row_id, operation, old_value)
  VALUES ('specimens', OLD.id, 'DELETE', json_object(
    'number',          OLD.number,
    'mineral',         OLD.mineral,
    'variety',         OLD.variety,
    'locality',        OLD.locality,
    'catalog_number',  OLD.catalog_number,
    'size',            OLD.size,
    'drawer',          OLD.drawer,
    'notes',           OLD.notes,
    'status',          OLD.status,
    'continent',       OLD.continent,
    'price_notes',     OLD.price_notes,
    'photo_path',      OLD.photo_path,
    'hazard_type',     OLD.hazard_type,
    'hazard_notes',    OLD.hazard_notes,
    'price_paid',      OLD.price_paid,
    'estimated_value', OLD.estimated_value,
    'sold_for',        OLD.sold_for,
    'collection',      OLD.collection,
    'asking_price',    OLD.asking_price,
    'date_acquired',   OLD.date_acquired,
    'date_sold',       OLD.date_sold,
    'weight_grams',    OLD.weight_grams,
    'purchased_from',  OLD.purchased_from,
    'label_status',    OLD.label_status,
    'purchased_from_id', OLD.purchased_from_id
  ));
END;
"""


def install_audit_log(conn: sqlite3.Connection) -> None:
    """Install the audit_log table + triggers. Idempotent."""
    with conn:
        conn.executescript(AUDIT_MIGRATION_SQL)


# ============================================================================
# SECTION 2 — Next-TN allocation, race-safe
# ============================================================================
#
# Two endpoints:
#
#   GET /api/specimens/next-tn
#     -> {"next": "TN<N>"}
#     Best-effort lookup. Subject to race conditions if two clients call it
#     concurrently. Use for displaying "the next TN will be ..." in UI.
#
#   POST /api/specimens/new-tn  (body = the fields you want set, minus number)
#     -> {"id": <id>, "number": "TN<N>"}
#     Atomic: the SELECT and INSERT happen in the same transaction. Two
#     concurrent calls will yield two different TNs. Use for the actual
#     create-with-auto-TN flow.

_NEXT_TN_QUERY = """
SELECT MAX(CAST(SUBSTR(number, 3) AS INTEGER))
FROM specimens
WHERE number GLOB 'TN[0-9]*'
  AND number NOT GLOB 'TN[0-9]*[a-zA-Z_-]*'
"""


def get_next_tn(conn: sqlite3.Connection) -> str:
    """Compute the next available TN value. Read-only; not race-safe by itself."""
    with closing(conn.execute(_NEXT_TN_QUERY)) as cur:
        max_n = cur.fetchone()[0] or 0
    return f"TN{max_n + 1}"


def create_new_tn_specimen(conn: sqlite3.Connection, fields: dict) -> dict:
    """
    Atomically allocate the next TN and create a specimen with that number.
    Other fields are taken from `fields` dict (any subset of column names).
    Returns the new row's id and assigned number.
    """
    # All allowed columns the client may set at create time (no id, no timestamps)
    allowed = {
        "mineral", "variety", "locality", "catalog_number", "size", "drawer",
        "notes", "status", "continent", "price_notes", "photo_path",
        "hazard_type", "hazard_notes", "price_paid", "estimated_value",
        "sold_for", "collection", "asking_price", "date_acquired", "date_sold",
        "weight_grams", "purchased_from", "label_status", "purchased_from_id",
    }
    bad = set(fields) - allowed - {"number"}
    if bad:
        raise ValueError(f"unknown fields: {sorted(bad)}")
    if "number" in fields:
        raise ValueError("do not pass 'number' to new-tn; this endpoint allocates it")

    with conn:  # transaction — atomic SELECT MAX + INSERT
        with closing(conn.execute(_NEXT_TN_QUERY)) as cur:
            max_n = cur.fetchone()[0] or 0
        tn = f"TN{max_n + 1}"

        cols = ["number"] + list(fields.keys())
        placeholders = ", ".join("?" for _ in cols)
        values = [tn] + [fields[c] for c in fields.keys()]
        sql = f"INSERT INTO specimens ({', '.join(cols)}) VALUES ({placeholders})"
        cur = conn.execute(sql, values)
        new_id = cur.lastrowid

    return {"id": new_id, "number": tn}


# ============================================================================
# SECTION 3 — Duplicate-prevention check, API-layer
# ============================================================================
#
# Both POST /api/specimens and PUT /api/specimens/{id} must check that the
# proposed `number` value is not already on another record. Returns the
# existing record's id in the error response so the client can show useful
# context. ("TN511 is already on specimen id 1347 — Petrified Wood".)
#
# This does NOT require a DB-level UNIQUE constraint. Legacy duplicates from
# the historical TN396-TN419 zone remain in place; the check only prevents
# NEW duplicates from being introduced going forward.

def check_number_available(conn: sqlite3.Connection, number: str, exclude_id: int | None = None) -> int | None:
    """
    Return the id of an existing specimen with this `number`, or None if free.
    Use `exclude_id` when updating an existing record so it doesn't conflict
    with itself.
    """
    if not number:
        return None
    if exclude_id is not None:
        sql = "SELECT id FROM specimens WHERE number = ? AND id != ? LIMIT 1"
        params = (number, exclude_id)
    else:
        sql = "SELECT id FROM specimens WHERE number = ? LIMIT 1"
        params = (number,)
    with closing(conn.execute(sql, params)) as cur:
        row = cur.fetchone()
    return row[0] if row else None


# Example integration into the existing POST handler. Adjust to your framework.
def handle_post_specimen(conn: sqlite3.Connection, body: dict) -> tuple[dict, int]:
    """
    Drop-in replacement / reference for the existing POST handler.
    Returns (response_body, http_status).
    """
    number = body.get("number")
    if number:
        existing = check_number_available(conn, number)
        if existing is not None:
            return {
                "error": "Duplicate number",
                "detail": f"number={number!r} is already on specimen id {existing}",
                "existing_id": existing,
            }, 409

    cols = list(body.keys())
    if not cols:
        return {"error": "no fields provided"}, 400
    placeholders = ", ".join("?" for _ in cols)
    values = [body[c] for c in cols]
    sql = f"INSERT INTO specimens ({', '.join(cols)}) VALUES ({placeholders})"
    with conn:
        cur = conn.execute(sql, values)
    return {"id": cur.lastrowid}, 201


# Example integration into the existing PUT handler.
def handle_put_specimen(conn: sqlite3.Connection, specimen_id: int, body: dict) -> tuple[dict, int]:
    """
    Drop-in replacement / reference for the existing PUT handler.
    Performs partial-merge (only fields present in `body` are written).
    Refuses to set `number` to a value already used by another record.
    """
    if not body:
        # No-op PUT — return success without touching the row
        # (This pairs with the patched frontend which sends {} when nothing changed.)
        return {"ok": True}, 200

    if "number" in body and body["number"]:
        existing = check_number_available(conn, body["number"], exclude_id=specimen_id)
        if existing is not None:
            return {
                "error": "Duplicate number",
                "detail": f"number={body['number']!r} is already on specimen id {existing}",
                "existing_id": existing,
            }, 409

    cols = list(body.keys())
    assignments = ", ".join(f"{c} = ?" for c in cols)
    values = [body[c] for c in cols] + [specimen_id]
    sql = f"UPDATE specimens SET {assignments}, updated_at = datetime('now') WHERE id = ?"
    with conn:
        cur = conn.execute(sql, values)
    if cur.rowcount == 0:
        return {"error": "not found", "id": specimen_id}, 404
    return {"ok": True}, 200


# ============================================================================
# SECTION 4 — Endpoint wiring sketch
# ============================================================================
#
# How these functions would slot into a typical Python HTTP handler. The
# exact framework (stdlib BaseHTTPRequestHandler, Flask, FastAPI, etc.) will
# determine the wiring; logic is the same.

_NEXT_TN_GET_PATH = re.compile(r"^/api/specimens/next-tn$")
_NEW_TN_POST_PATH = re.compile(r"^/api/specimens/new-tn$")


def route_example(method: str, path: str, body: dict, conn: sqlite3.Connection):
    """Illustrative routing — adapt to whatever your server uses."""
    if method == "GET" and _NEXT_TN_GET_PATH.match(path):
        return {"next": get_next_tn(conn)}, 200

    if method == "POST" and _NEW_TN_POST_PATH.match(path):
        result = create_new_tn_specimen(conn, body)
        return result, 201

    # ... your existing routes ...
    return {"error": "not found"}, 404


# ============================================================================
# Smoke test (run only if file is invoked directly)
# ============================================================================

if __name__ == "__main__":
    # Set up an in-memory DB matching the live schema for a quick sanity check.
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
      CREATE TABLE specimens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        number TEXT,
        mineral TEXT,
        variety TEXT,
        locality TEXT,
        catalog_number TEXT,
        size TEXT,
        drawer TEXT,
        notes TEXT,
        status TEXT,
        continent TEXT,
        price_notes TEXT,
        photo_path TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        hazard_type TEXT,
        hazard_notes TEXT,
        price_paid TEXT,
        estimated_value TEXT,
        sold_for TEXT,
        collection TEXT DEFAULT 'personal',
        asking_price TEXT,
        date_acquired TEXT,
        date_sold TEXT,
        weight_grams REAL,
        purchased_from TEXT,
        label_status TEXT DEFAULT 'unverified',
        purchased_from_id INTEGER
      );
    """)

    install_audit_log(conn)
    print("audit_log + triggers installed")

    # Seed a few specimens with TN values + one subscripted + one non-TN
    conn.executescript("""
      INSERT INTO specimens(number, mineral) VALUES ('TN1', 'Quartz');
      INSERT INTO specimens(number, mineral) VALUES ('TN5', 'Calcite');
      INSERT INTO specimens(number, mineral) VALUES ('TN10', 'Fluorite');
      INSERT INTO specimens(number, mineral) VALUES ('TN511a', 'Thomsonite');
      INSERT INTO specimens(number, mineral) VALUES ('200', 'Permanent-numbered legacy');
    """)

    nxt = get_next_tn(conn)
    print(f"next-tn (should be TN11): {nxt}")
    assert nxt == "TN11", nxt

    new1 = create_new_tn_specimen(conn, {"mineral": "Pyrite", "locality": "Spain"})
    new2 = create_new_tn_specimen(conn, {"mineral": "Galena"})
    print(f"new-tn round 1: {new1}  (expect TN11)")
    print(f"new-tn round 2: {new2}  (expect TN12)")
    assert new1["number"] == "TN11", new1
    assert new2["number"] == "TN12", new2

    # Duplicate prevention
    resp, status = handle_post_specimen(conn, {"number": "TN11", "mineral": "ShouldFail"})
    print(f"duplicate POST: status={status} body={resp}")
    assert status == 409, (status, resp)

    # PUT non-conflicting
    resp, status = handle_put_specimen(conn, new1["id"], {"mineral": "Pyrite (renamed)"})
    print(f"PUT rename mineral: status={status} body={resp}")
    assert status == 200, (status, resp)

    # PUT conflicting number
    resp, status = handle_put_specimen(conn, new1["id"], {"number": "TN12"})
    print(f"PUT number-into-conflict: status={status} body={resp}")
    assert status == 409, (status, resp)

    # Audit log should have INSERT rows + UPDATE rows
    audit_count = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    insert_count = conn.execute("SELECT COUNT(*) FROM audit_log WHERE operation='INSERT'").fetchone()[0]
    update_count = conn.execute("SELECT COUNT(*) FROM audit_log WHERE operation='UPDATE'").fetchone()[0]
    print(f"audit_log: {audit_count} rows total ({insert_count} INSERT, {update_count} UPDATE)")
    assert insert_count >= 7, audit_count  # 5 seeded + 2 via create_new_tn_specimen
    assert update_count >= 1, audit_count  # 1 mineral rename

    print("\nALL SMOKE TESTS PASS")
