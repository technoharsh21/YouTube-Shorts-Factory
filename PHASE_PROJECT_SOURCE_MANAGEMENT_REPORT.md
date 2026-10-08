# Phase Project — Project & Source Management Report

Base commit: `3d87694` (branch `main`). This phase fixed cross-project source
import, replaced path-typing with a real file picker, and gave projects honest
lifecycle management (rename, search, sort, safe delete).

## 1. Problem

* Importing the same video into Project A then Project B failed with a raw 500
  — the duplicate check was global, not project-scoped.
* Import required typing an absolute filesystem path the browser cannot supply.
* Projects had no rename, no delete, no search/sort; cards displayed raw
  storage paths; the empty state was unhelpful.
* Nothing protected in-flight processing or YouTube publishing history from
  deletion.

## 2. Root cause

`SourceIngestor.import_source` called `SourceVideoRepository.find_by_sha256`
across **all** projects. Storage was already per-project
(`media_root/projects/{project_id}/source/{source_id}{ext}`), so the global
content-addressed check was the only thing making cross-project reuse fail.

## 3. Duplicate semantics (fixed)

* `find_in_project(sha256, project_id)` is now the gate in both import paths.
* Migration 12 adds a partial UNIQUE index
  `ix_source_videos_project_sha256 ON source_videos(project_id, sha256)
  WHERE sha256 IS NOT NULL AND status != 'failed'` — the rule is enforced at
  the DB level, not just in code.
* Same file → two projects: **both succeed** (independent copies; deleting one
  project can never touch another's bytes).
* Same file → same project: 409 with
  `This video is already imported in this project as '<filename>'.`
* `find_by_sha256` remains for informational cross-project lookups only.

## 4. Upload pipeline (`POST /sources/upload`)

Multipart (`python-multipart` added) → `SourceIngestor.import_upload`:

1. Filename sanitised to a basename (`Path(name).name`, printable-only,
   500-char cap). Client path components are discarded; traversal is impossible.
2. Extension allow-list gate (`allowed_source_extensions`).
3. Streamed to `projects/{id}/tmp/{source_id}.uploading` in 64 KiB chunks —
   bytes are never fully in memory; SHA-256 computed incrementally;
   `max_source_upload_bytes` enforced mid-stream (default 20 GiB, 0 = off).
4. `fsync`, then project-scoped duplicate check; on duplicate the tmp file and
   the pre-registered row are cleaned up (no leftovers).
5. `os.replace` tmp → final immutable path, metadata + artifact row persisted.
6. Errors map by kind: 404 not found / 415 unsupported / 409 duplicate /
   400 oversize — never a raw 500 for a known cause.

`GET /health` exposes `max_upload_bytes` so the UI can validate before sending.

## 5. Project lifecycle API

| Endpoint | Behaviour |
| --- | --- |
| `PATCH /projects/{id}` | Rename; 404 unknown, 400 blank, 422 length (1–200) |
| `DELETE /projects/{id}` | 204 on success; guarded (below); 404 unknown/invalid id |
| `GET /projects/summary?q=&sort=` | Cards payload: real counts + search + sort |

`sort`: `updated` (default) | `created` | `name`; `q`: case-insensitive
substring on project name (`LIKE … COLLATE NOCASE`), DB-backed.

## 6. Delete safety (ordered guards)

1. Project exists → else 404.
2. `JobQueue.has_active_jobs` (PENDING/RUNNING/RETRYING) → 409
   "This project has active processing. Cancel active jobs before deleting."
3. Scheduled YouTube Shorts (`youtube_schedule` in scheduled/processing/
   retry_wait/awaiting_publish) → 409 (protects the publish queue).
4. Published uploads (`youtube_upload.status='uploaded'`) → 409 — publishing
   history is refused, not destroyed (documented refusal, §37 of the spec).
5. Storage path derived **server-side** from the project id via
   `StorageLayout.project_paths` → `validate_id` regex rejects traversal;
   `target.is_relative_to(storage_root)` re-checked before any removal
   (500 integrity error otherwise). Then `shutil.rmtree` of that directory and
   `ProjectRepository.delete` (DB cascade removes children).
   No client-supplied path is ever deleted; no `rm -rf` of anything user-given.

## 7. Frontend — projects page

* Search box (300 ms debounce) + sort select; default "Recently updated".
* Cards show real server counts only: sources, shorts, completed, awaiting
  review, scheduled, published. Zero-fabrication.
* Storage paths / UUIDs removed from the UI.
* Inline rename (Enter saves, Escape cancels).
* Delete opens a native `<dialog>` (focus-trapped, Esc/backdrop close) that
  lists exactly what is destroyed and says it cannot be undone; server 409
  messages surface inside the dialog ("active processing…").
* Empty states: "Create your first project" vs. "No projects match your
  search" (with Clear-search action).

## 8. Frontend — source import

* Filesystem-path text input deleted.
* Dropzone: whole area clickable, `role="button"`, `tabIndex=0`,
  Enter/Space open the native picker; hidden `<input type="file" accept=…>`;
  drag & drop selects a file; chosen name + size shown, Clear available.
* Upload uses `uploadWithProgress` (XHR — fetch cannot report upload progress)
  → real bytes/percentage bar during upload; after the last byte the UI says
  honestly "server is hashing and verifying…" (a stage, never a fake %).
* Error mapping: 409 → server's "already imported in this project" sentence;
  415 → "not a supported video format…"; oversize → limit in human units;
  network down → "cannot reach the server"; 5xx → honest generic retry advice.

## 9. Data model / migration

Schema v11 → **v12** (one migration, ordered list in `db/database.py`): the
project-scoped partial UNIQUE index above. No destructive changes.

## 10. Config

New setting `max_source_upload_bytes` (env `SSF_MAX_SOURCE_UPLOAD_BYTES`,
default 20 GiB, 0 disables). Dependency `python-multipart>=0.0.9` added.

## 11. Backend tests (`tests/test_project_management.py`, 26 tests)

Cross-project reuse (the critical acceptance case), same-project duplicate +
message, delete-A-keeps-B-bytes, storage isolation, upload success/dup/cross-
project/415/404/oversize-no-leftovers/traversal-filename sanitisation + path
confinement, rename (200/400/422/404), search, sort, real counts, delete (204/
404), active-jobs guard (and cancel-then-delete), scheduled guard, published
guard, plain-shorts do not block, cascade of rows + files, malformed project
id rejected by `validate_id`, health exposes upload limit.

## 12. Test results

* Backend: **1071 passed, 5 skipped, 0 failed** (full suite).
* Ruff: clean. mypy `--strict` src: clean (133 files).
* Frontend: `tsc --noEmit` clean; `next build` succeeds.
* Existing assertions updated where wording intentionally changed
  (duplicate message, schema version 12).

## 13. Manual smoke tests (real Chromium + API + web app) — 13/13 passed

Create A & B · upload into A via native picker · **same file into B succeeds** ·
duplicate in A shows friendly message · rename · search filters · **delete
refused while a job is active** (cancel → allowed) · delete A via confirmation
dialog · **B's source still listed and its file intact after A deleted** ·
drag & drop selects file · drag-dropped duplicate rejected · **keyboard (Tab +
Enter) opens the picker** · unsupported file → friendly format error.

## 14. Regression fixed along the way

`uv run` (for ruff/mypy) refreshed the venv to Starlette 1.x, whose
`CORSMiddleware` actively rejects private-network preflights
("Disallowed CORS private-network"). `create_app` now passes
`allow_private_network=True` when the installed Starlette supports it and
keeps the custom PNA echo middleware for older pins — works on both.

## 15. Security review notes

* Storage directories are always derived from the server-generated project id;
  ids are regex-validated before path building; resolved targets are checked
  against the storage root; symlinks cannot escape (resolve + `is_relative_to`).
* Upload filenames are metadata only; stored names are `{source_id}{ext}`.
* Deleting project A removes only `projects/A/…`; per-project immutable copies
  make cross-project damage structurally impossible.
* Client never supplies or sees storage paths in the UI.

## 16. Explicit non-goals respected

AI Director, YouTube OAuth/upload/scheduling/publishing internals untouched;
no new AI features; no full redesign (existing tokens/components extended:
`.dropzone`, `.toolbar-row`, `dialog.confirm-dialog`); no fake progress or
counts; no global duplicate-check weakening.

## 17. Source deletion (secondary)

Not implemented as a standalone feature — deleting an individual source risks
breaking shorts/candidates/jobs via FK RESTRICT; project-level delete covers
the lifecycle need safely.

## 18. Files changed

Backend: `db/database.py`, `db/repos.py`, `media/ingest.py`, `jobs/queue.py`,
`config.py`, `api/schemas.py`, `api/routes.py`, `api/main.py`,
`pyproject.toml`, tests (`test_project_management.py` new;
`test_api_phase2.py`, `test_phase5_db_v5.py`, `test_phase9_db_v7.py` updated).
Frontend: `apps/web/src/lib/api.ts`, `app/projects/page.tsx`,
`app/projects/[id]/client.tsx`, `app/globals.css`.

## 19. Known limitations

* Upload progress reflects bytes to the server; hashing/verification afterwards
  is a stage message, not a percentage (deliberate honesty).
* `GET /projects/summary` limits to 200 projects (fine for local-first scale).
* Oversize detection is streaming-side; a client could still open a huge upload
  and get cut off at the limit (aborted cleanly, nothing persisted).

## 20. How to verify

```
cd backend && .venv/bin/python -m pytest -q
uv run --with ruff --with mypy sh -c "ruff check src tests && mypy src"
cd ../apps/web && npx tsc --noEmit && npm run build
# smoke: start API + web, create two projects, upload the same file to both,
# re-upload inside one project, rename, search, delete with an active job.
```

## 21. Commit

`Phase Project: improve project and source management` — this commit (HEAD on
`main` after base `3d87694`); working tree clean, no AI attribution trailers.
