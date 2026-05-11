# Deploy this patch on your catalog server

This patch replaces a single file — the catalog's `index.html` — with the
fixed version included in this repo. No database migration, no server-process
changes (unless your catalog caches HTML in memory). Reversible by restoring
the backup.

## Step 1: Locate `index.html` on your server

The catalog app is rooted somewhere under your installation path. Common
locations:

- The application root directly (e.g. `~/<app-dir>/index.html`)
- A `static/` or `public/` subdirectory
- A `templates/` directory if the app uses Jinja2 or a similar templating
  layer

```bash
# From the catalog host, find the served index.html:
find <catalog-root> -name 'index.html' -not -path '*/node_modules/*' -not -path '*/.git/*'
```

Pick the one your catalog actually serves. If you're not sure, hit
`http://<your-catalog-host>:<port>/` and view the page source — match it
against the candidates `find` returned.

## Step 2: Back up the existing file

Don't skip this. The patch is a starting point, not a final spec — if you
have local customizations, the patch will overwrite them.

```bash
# Adjust the path to match Step 1's result:
cp <full-path>/index.html <full-path>/index.html.bak-$(date +%Y%m%d)
```

## Step 3: Transfer the patched file

From this repo, copy `index.html` to the server. Pick whichever method fits
your environment:

```bash
# SCP from your workstation to the host:
scp index.html <user>@<your-catalog-host>:<full-path>/index.html

# Or pull on the host directly:
curl -L https://raw.githubusercontent.com/Syntaxswine/rock-catalog-edit-modal-fix/main/index.html \
  -o <full-path>/index.html
```

## Step 4: Diff against the backup to confirm the change set is what you expect

```bash
diff <full-path>/index.html.bak-* <full-path>/index.html
```

You should see changes inside the `<script>` block — specifically in:

- `openEdit`, `openAdd`, `closeModal`
- `saveSpecimen`
- `openPersonEdit`, `openPersonAdd`, `closePersonModal`, `savePerson`
- `mapCollection` (one line: adds the `inventory→INV` case)
- A new `editOriginal` / `editOriginalPerson` variable declaration near the top of the script

If you see changes anywhere outside the `<script>` block, or extensive
changes you don't recognize, **stop**. Your `index.html` had drifted from
the version this patch is based on. Restore the backup, file an issue, and
let's prepare a patch for your specific version.

## Step 5: Reload the catalog

Most simple Python web frameworks serve `index.html` fresh from disk on each
request. A browser refresh (Ctrl+Shift+R or Cmd+Shift+R for a hard reload
that bypasses the browser cache) is enough.

If your catalog uses a server that caches HTML (Jinja2 with caching, FastAPI
`StaticFiles` with caching, etc.) you may need to restart the catalog
process. Use whichever way you normally restart it (systemd, docker
restart, etc.).

## Step 6: Verify the fix

In a desktop browser with DevTools open, run the verification script from
the [README](README.md#reproduce-on-your-server-optional-before-applying)
against a record you're willing to have its `updated_at` timestamp touched.

Expected result after the patch:

```json
{
  "bug_present": false,
  "fields_mutated_by_no_op_save": {}
}
```

## Step 7: Audit historical damage (separate from the deploy)

The patch prevents future corruption but does not repair past damage. Two
audit angles, low-cost against your database:

- **Silent collection flips:** records currently in `collection = 'COL'`
  whose `updated_at` is meaningfully later than `created_at` are candidates
  for having been silently flipped from `personal` or `inventory`. Compare
  against any pre-bug backup you have.
- **Empty-string overwrites:** records where multiple fields are `""`
  instead of `NULL` (e.g. `status = ''`, `continent = ''`) and whose
  `updated_at > created_at` are candidates for empty-string-overwrite
  damage. Compare against backup to recover real values.

## Rollback

If anything looks wrong, restore the backup:

```bash
cp <full-path>/index.html.bak-* <full-path>/index.html
```

Database state is unaffected by this patch — only the frontend JS changed.
A rollback is just file replacement.

## Reporting issues

If the patch doesn't apply cleanly to your version, or the verification
shows unexpected behavior, file an issue with:

- A description of your catalog's framework (Flask, FastAPI, etc.)
- The output of `diff` between your `index.html` and this repo's
- Any custom modifications you'd previously made to `saveSpecimen` or
  `openEdit`
