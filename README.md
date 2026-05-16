# Rock Catalog — Edit-Modal Bugfix

A focused frontend patch for an openclaw-style single-page mineral specimen catalog.
Fixes a silent data-mutation bug in the edit modal that overwrites unrelated
fields whenever a specimen is saved.

If you run a related catalog and recognize the symptoms below, this is for you.

## Symptoms

When a user opens a specimen's edit modal and clicks **Save** — *even without modifying any field* — the catalog server silently mutates the record:

- Fields that were `NULL` in the database get overwritten to `""` (empty string).
- Records in the `personal` or `inventory` collection get silently flipped to `COL`.
- The flip happens because the `Collection` dropdown only contains the three short codes (`COL`/`SHP`/`INV`), so opening a record with a non-matching collection value populates the dropdown with the wrong selection, and saving writes that wrong value back.

Specifically affected fields under a no-op save include `collection`, `status`, `continent`, `price_notes`, `photo_path`, `hazard_type`, `hazard_notes`, `price_paid`, `sold_for`, `asking_price`, `date_acquired`, `date_sold`, `purchased_from`, `purchased_from_id`.

## Root cause

The bug is in the frontend's `saveSpecimen()` function (and the analogous `savePerson()`). The original code reads every form field and sends all of them in the PUT body, regardless of whether the user changed anything. The HTTP API faithfully writes whatever it receives, so empty/default form values overwrite the real DB values.

It is **not** an API bug — the API performs a correct partial merge when given a partial body. The fix is entirely client-side.

## What the patch does

Six functions are modified in the embedded `<script>` block. All other HTML, CSS, and JS are byte-identical to the unpatched version.

| function | change |
|---|---|
| `openEdit(id)` | Stores the loaded record in `editOriginal` so save can diff against it. Also changes `d[f] \|\| ''` to `d[f]==null?'':d[f]` to preserve the null-vs-empty distinction. |
| `openAdd()` | Sets `editOriginal = null` (no baseline for new records — they still send all fields, which is correct for create). |
| `closeModal()` | Clears `editOriginal`. |
| `saveSpecimen()` | EDIT path now builds a diff against `editOriginal` and PUTs only fields the user changed. ADD path unchanged. Includes special handling for the `collection` field's display-mapping (so saving without changing the dropdown does not flip `personal`→`COL`). |
| `openPersonEdit(id)`, `openPersonAdd()`, `closePersonModal()`, `savePerson()` | Same pattern applied to the people modal. |
| `mapCollection(c)` | Added an `inventory→INV` mapping case (the original fell through to the default `c\|\|'COL'`, which meant `inventory` records displayed as the literal string `inventory` — not a valid dropdown option). |

Net change: ~60 lines edited inside the `<script>` block of a single HTML file.

## Verification

The patch was verified live against a running catalog instance on 2026-05-11 by injecting the patched functions into the browser via DevTools and replaying the same no-op-save operation that previously caused corruption.

**Before patch (no-op save on a `personal`-collection record):**
- PUT body: 25 fields, including `"collection": "COL"` and 13 `""` overwrites of NULL columns
- Record's `collection` silently flipped from `personal` → `COL`

**After patch (same no-op save on same record):**
- PUT body: `{}`
- Record unchanged. (Only `updated_at` advanced, because the server touches it on every PUT.)

You can perform the same verification on your own catalog before applying — see "Reproduce on your server" below.

## Reproduce on your server (optional, before applying)

Open your catalog in a desktop browser, open DevTools (F12), and paste this into the console:

```js
(async () => {
  // Pick any non-COL record — replace 225 with an id from your catalog
  const TARGET_ID = 225;
  const before = await (await fetch('/api/specimens/' + TARGET_ID)).json();
  await window.openEdit(TARGET_ID);
  await new Promise(r => setTimeout(r, 400));
  await window.saveSpecimen();
  await new Promise(r => setTimeout(r, 300));
  const after = await (await fetch('/api/specimens/' + TARGET_ID)).json();
  const diff = {};
  for (const k of Object.keys(before)) {
    if (before[k] !== after[k] && k !== 'updated_at') diff[k] = { before: before[k], after: after[k] };
  }
  return { bug_present: Object.keys(diff).length > 0, fields_mutated_by_no_op_save: diff };
})().then(r => console.log(JSON.stringify(r, null, 2)));
```

If `bug_present: true` and you see fields like `collection: { before: "personal", after: "COL" }` in the output, the bug applies to your catalog. **Then immediately restore the record using the snapshot or backup before deploying** — the verification itself mutated one record.

## Deploy

See [DEPLOY.md](DEPLOY.md) for step-by-step instructions. Summary:

1. Back up your existing `index.html`.
2. Replace it with the `index.html` from this repo.
3. Refresh / restart the catalog process if it caches HTML.
4. Re-run the reproduction script above — `bug_present` should now be `false` and `fields_mutated_by_no_op_save` should be `{}`.

## What this patch does NOT do

- **It does not retroactively repair records corrupted by the bug.** Any records previously edited will still have their `NULL` columns set to `""` and possibly have their `collection` field flipped. Recovery requires a backup or snapshot from before the corruption.
- **It does not change the display behavior of `mapCollection`.** `personal` records still display as `COL` in the table view. The fix is just that no-op saves no longer write the displayed value back. Whether `personal` and `COL` should be merged at the schema level is a separate design decision.
- **It is scoped narrowly to the edit-modal bug.** Other catalog quirks (TN-number collisions, vocabulary inconsistencies, etc.) are out of scope of *this* file but are addressed by the companion files below.

## Companion follow-on work

After the edit-modal fix landed, additional hardening was specified for the same catalog. These files are bundled here for the same recipient(s):

- [**BUILDER-INSTRUCTIONS-TN-UNIQUE-v2.md**](BUILDER-INSTRUCTIONS-TN-UNIQUE-v2.md) — Specification for three independent improvements: an `audit_log` table with INSERT/UPDATE/DELETE triggers, an atomic `next-tn` allocation endpoint, and API-layer duplicate prevention. None of these require resolving any legacy duplicate TN values first; the DB-level `UNIQUE` constraint stays deferred until physical access allows the underlying renumbering work.
- [**server-patches.py**](server-patches.py) — Reference Python implementation of everything in the v2 spec, organized into four sections (audit log DDL, next-TN allocation, duplicate-prevention handlers, routing sketch). Has an embedded smoke-test suite — run `python server-patches.py` and it spins up an in-memory SQLite, exercises every code path, and asserts the expected behavior. All seven assertions pass on 2026-05-16. Meant to be reviewed and integrated into the existing `server.py` by the catalog's maintainer rather than dropped in wholesale.

The edit-modal fix is the immediate, applied-and-verified deliverable. The TN-unique work is the natural follow-up — still independent of any physical-access-blocked work, still no schema breaking change, and adds the audit-trail foundation that makes future recovery cheaper.

## License

MIT. See [LICENSE](LICENSE).

## Provenance

This patch was developed on 2026-05-11 by Claude (Anthropic, agent context) working with a catalog instance whose data has been preserved separately as a local-only snapshot. The patch contains no specimen data; only the frontend logic of the catalog UI is included here, and only in a form derived from the catalog's own publicly-served `index.html`.
