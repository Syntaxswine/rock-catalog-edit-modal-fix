# Builder Instructions: TN Numbering Hardening (v2)

Revision of the original BUILDER-INSTRUCTIONS-TN-UNIQUE.md after live
diagnostic findings against the running catalog and physical-access constraints
that defer the DB-level schema migration.

## Problem statement

The `specimens.number` field (which holds `TN###` values when assigned, and
non-TN values for graduated/legacy records) has no constraint preventing
duplicate TN values from being recorded. Today, 2026-05-15, two specimens were
created with `TN511`: id 1347 (Petrified Wood) and id 1357 (Sphalerite). The
latter has since been manually renamed to `TN515`, so the immediate incident is
resolved — but the underlying schema gap that allowed it remains, and the
problem will recur until something prevents it at insert time.

Additionally, a 2026-05-11 audit found **23 pre-existing TN duplicates** in the
range TN396–TN419 (the Thompsonite flat). These cannot be resolved by software
alone — the resolution requires either physical re-stickering or a schema
move to compound (number, collection) uniqueness, both of which depend on
physical access to the rocks that is currently not available.

## What changed since v1 of these instructions

| topic | v1 | v2 |
|---|---|---|
| When to add DB-level `UNIQUE` | "now, with a CREATE-NEW-TABLE migration" | Deferred. Cannot run until legacy duplicates are resolved (physical access blocked). |
| How to prevent new duplicates | Implied by the migration | API-layer pre-insert check — independent of legacy data |
| `max-number` query | Suggested but not specified | Specified with the correct GLOB + numeric-cast pattern (see §4) |
| Race condition between two clients | Not mentioned | Addressed: server-side atomic allocation inside a transaction |
| Audit log | Not mentioned | Recommended, independent foundation for future history/recovery |
| Missing schema columns (`est_low`, `est_high`) | Not mentioned | Flagged — verify before any migration |

## Architecture context

The TN namespace is the **temporary** identifier scheme. Long-term, TNs
graduate into the non-TN permanent catalog-number range. There is also an
in-between zone of physically existing rocks (not yet in the database)
between the highest non-TN number and the lowest TN number. The boss has noted
they cannot currently access those rocks to enter them.

For the purposes of TN allocation, only the TN-prefixed range matters. The
non-TN range and the in-between zone are independent and not affected by the
queries below.

## 1. API-layer duplicate prevention (build first)

Before considering any schema change, harden `server.py` to refuse new
duplicates regardless of what's in the legacy data:

```python
# In the POST /api/specimens handler, before INSERT:
if data.get("number"):
    cur = conn.execute(
        "SELECT id FROM specimens WHERE number = ? LIMIT 1",
        (data["number"],)
    )
    existing = cur.fetchone()
    if existing:
        return {
            "error": "Duplicate number",
            "detail": f"number={data['number']} is already on specimen id {existing[0]}",
            "existing_id": existing[0]
        }, 409
```

Same check in the PUT handler when `number` is being changed: forbid a PUT
that would set `number` to a value already held by *some other* record. (The
check should exclude the record being edited, to allow no-op or unrelated
edits.)

This is the smallest change that solves the recurring incident. It does not
require touching legacy data and is reversible.

## 2. Audit log (build alongside)

Independent of the uniqueness work, install SQLite triggers that record every
state-changing operation to a separate `audit_log` table. This catches *every*
write — API, direct sqlite3 use, future migration scripts — and gives
field-level point-in-time recovery.

### Schema

```sql
CREATE TABLE audit_log (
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
CREATE INDEX idx_audit_row ON audit_log(table_name, row_id);
CREATE INDEX idx_audit_ts  ON audit_log(ts);
```

### Triggers (specimens table — replicate the pattern for `specimens_photos` and `people`)

```sql
CREATE TRIGGER specimens_audit_insert AFTER INSERT ON specimens
BEGIN
  INSERT INTO audit_log(table_name, row_id, operation, new_value)
  VALUES ('specimens', NEW.id, 'INSERT', json_object(
    'number', NEW.number, 'mineral', NEW.mineral, 'variety', NEW.variety,
    'locality', NEW.locality, 'catalog_number', NEW.catalog_number,
    'size', NEW.size, 'drawer', NEW.drawer, 'notes', NEW.notes,
    'status', NEW.status, 'collection', NEW.collection
    -- add the rest of the columns as needed
  ));
END;

CREATE TRIGGER specimens_audit_update AFTER UPDATE ON specimens
BEGIN
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'number',  OLD.number,  NEW.number   WHERE OLD.number  IS NOT NEW.number;
  INSERT INTO audit_log(table_name, row_id, operation, field, old_value, new_value)
  SELECT 'specimens', NEW.id, 'UPDATE', 'mineral', OLD.mineral, NEW.mineral  WHERE OLD.mineral IS NOT NEW.mineral;
  -- repeat for every column you want audited
END;

CREATE TRIGGER specimens_audit_delete AFTER DELETE ON specimens
BEGIN
  INSERT INTO audit_log(table_name, row_id, operation, old_value)
  VALUES ('specimens', OLD.id, 'DELETE', json_object(
    'number', OLD.number, 'mineral', OLD.mineral
    -- etc.
  ));
END;
```

### Honest limitation to call out

The audit log catches changes from when the triggers are installed onward. It
cannot reveal what happened before. The 19 erased records and the silent
collection flips from the field-erase bug are not recoverable from a future
audit log — only from the 2026-05-11 snapshot. The snapshot + the
forward-looking audit log together are the full history.

## 3. The next-TN endpoint (build alongside)

`GET /api/specimens/next-tn` returning `{"next": "TN<N>"}`.

### The right query — don't take a shortcut

The naïve "latest by id" approach is wrong:

```sql
-- WRONG: returns the most-recently-created record's number, not the highest TN
SELECT number FROM specimens ORDER BY id DESC LIMIT 1;
```

This fails in three independent ways:
1. The latest record might have no TN (only non-TN fields were changed, or it's a non-TN record).
2. The latest record's TN might have been renamed (e.g. TN515 → TN-Thom-a or graduated to a permanent number).
3. Records can be imported out of TN order (e.g. id 1400 might hold TN200 from a backfill).

### Correct query

```sql
SELECT MAX(CAST(SUBSTR(number, 3) AS INTEGER)) AS max_tn
FROM specimens
WHERE number GLOB 'TN[0-9]*'
  AND number NOT GLOB 'TN[0-9]*[a-zA-Z_-]*';
```

Three deliberate choices:
- `GLOB 'TN[0-9]*'` matches `TN511` but not `TN-Thom-a`, `TN-foo`, or non-TN prefixes.
- `NOT GLOB 'TN[0-9]*[a-zA-Z_-]*'` excludes subscripted records (`TN511a`, `TN396-01`, etc.) — those belong to a lot, not to the trunk TN sequence.
- `CAST(SUBSTR(number, 3) AS INTEGER)` parses the numeric tail so that `TN9 < TN10 < TN511 < TN3000`. String comparison would order them lexically and put `TN9 > TN10`.

### Server handler with atomic allocation

```python
def get_next_tn(conn):
    cur = conn.execute("""
        SELECT MAX(CAST(SUBSTR(number, 3) AS INTEGER))
        FROM specimens
        WHERE number GLOB 'TN[0-9]*'
          AND number NOT GLOB 'TN[0-9]*[a-zA-Z_-]*'
    """)
    max_n = cur.fetchone()[0] or 0
    return f"TN{max_n + 1}"
```

### Race condition warning

Two clients calling `/api/specimens/next-tn` simultaneously both see the same
"next" value. Both POST a record with `TN<next>`. Without uniqueness
enforcement, both succeed and you have a new duplicate; with the API-layer
check from §1, one succeeds (201) and one fails (409). Recoverable, but ugly
under load (or when iPhone + PC sessions overlap).

The clean answer is **server-side atomic allocation**: have the client say "I
want a new TN-numbered record," and the server picks the TN inside the same
transaction as the INSERT. No client-side guessing.

```python
def create_new_tn_specimen(conn, fields):
    with conn:  # transaction — SELECT and INSERT atomic together
        cur = conn.execute("""
            SELECT MAX(CAST(SUBSTR(number, 3) AS INTEGER))
            FROM specimens
            WHERE number GLOB 'TN[0-9]*'
              AND number NOT GLOB 'TN[0-9]*[a-zA-Z_-]*'
        """)
        next_n = (cur.fetchone()[0] or 0) + 1
        tn = f"TN{next_n}"
        fields["number"] = tn
        cur = conn.execute(
            "INSERT INTO specimens(number, mineral, locality, size, collection) "
            "VALUES (?, ?, ?, ?, ?)",
            (tn, fields.get("mineral"), fields.get("locality"),
             fields.get("size"), fields.get("collection", "personal"))
        )
        return {"id": cur.lastrowid, "number": tn}
```

This pattern can serve a `POST /api/specimens/new-tn` endpoint that allocates
and inserts in one atomic step. Clients that need only the next value can
still call `GET /api/specimens/next-tn` (which is best-effort), but the
authoritative allocation path is the atomic POST.

## 4. The DB-level UNIQUE migration (deferred)

When physical access is restored and the legacy TN duplicates are resolved:

### Verify the actual schema first

The v1 spec listed 28 columns. The live API returns 30 fields per specimen
including `est_low` and `est_high`. Before running any `CREATE TABLE
specimens_new` migration, confirm whether `est_low`/`est_high` are:

- (a) Computed at the API layer from parsing `estimated_value` — in which case the v1 schema is complete, or
- (b) Real columns on `specimens` — in which case v1's migration would silently drop them and 723 records would lose data.

Run `SELECT sql FROM sqlite_master WHERE type='table' AND name='specimens';`
on the host to be sure.

### When the time comes

1. Verify all `number` duplicates are resolved (the v1 query stands).
2. Run the `CREATE TABLE specimens_new (...UNIQUE on number...)` migration.
3. Verify row counts match before dropping the old table.
4. Recreate indexes from `sqlite_master`.
5. Remove the API-layer duplicate check from §1 (or leave it — defense in depth doesn't hurt).

If physical re-stickering of the Thompsonite flat hasn't happened yet, an
alternative is a `UNIQUE (number, collection)` compound constraint. That
allows TN396 to exist in both `inventory` and `personal` while still
preventing same-collection duplicates. It's a schema-level workaround that
doesn't require physical work — but it lies about reality (the physical
stickers really do collide), so use only if the rocks themselves will never
be re-stickered.

## Files referenced

- `rock-catalog/server.py` — API server (~1200 lines)
- `rock-catalog/rock-catalog.db` — SQLite database

## Files NOT to touch yet

- The legacy duplicate records (ids 1200–1247 for TN396–TN419) — leave them
  exactly as-is until physical access allows resolution.
