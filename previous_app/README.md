# Previous App — frozen reference copy

This folder is a **byte-identical snapshot of the application before the PRD
(`PRD_WIRING_PLAN.md`) was implemented**. It is kept so that every phase of the
redesign can be compared against — and rolled back to — the exact behaviour
that was live at that moment.

| | |
|---|---|
| **Snapshot of commit** | `d8ec5de` (main) |
| **Snapshot taken on branch** | `arena/204c5352-hdc-main` @ `cfd8e82` |
| **Contents** | `hdc/`, `templates/`, `static/`, `scripts/`, `tests/`, `ops/`, entry-point files |
| **Status** | Read-only reference. **Not** part of the running app. |

## Why it is a full copy and not a git tag

A git tag records history; it does not let you *run* the old app side by side
with the new one. This copy can be started independently, with its own
database, so behaviour can be compared directly:

```bash
cd previous_app
HDC_DB_PATH=/tmp/prev.db HDC_INSTANCE_DIR=/tmp/prev-inst \
HDC_SECRET_KEY=prev HDC_BOOTSTRAP_ADMIN_PASSWORD='Admin@1234' \
python -m flask --app wsgi run --port 5055
```

## It is deliberately excluded from the build and test machinery

If the copies were left inside the normal globs, CI would compile them twice,
discover their tests twice, scan their templates twice, and — worst — the
`previous_app/templates` children would collide with the real ones. So:

* `.gitignore` ignores `previous_app/**/__pycache__/` and `*.pyc`
* `ci.yml` compile step does **not** include `previous_app`
* `unittest discover -s tests` only ever looks at the real `tests/`
* `scripts/check_layers.py`, `reorganize_frontend.py` and
  `check_feature_contract.py` all scan `hdc/`, `templates/hdc/` and
  `static/hdc/` explicitly, never the repo root

The result: adding this snapshot cannot change a single CI result. It is
inert reference material.

## Guaranteed fidelity

The snapshot was verified with `diff -rq` against the working tree at
`cfd8e82`: `hdc/`, `templates/`, `static/`, `scripts/` and `tests/` are all
**identical**. It was also booted and logged into from its own folder with its
own database, confirming it is a runnable application rather than a pile of
files.

## Relationship to the "never lose a feature" guarantee

Two independent safety nets now exist:

1. **`scripts/check_feature_contract.py`** — mechanical, runs in CI, fails the
   build if any route, model, template or asset disappears from the *live*
   app.
2. **This folder** — the human-readable, runnable ground truth, for comparing
   actual behaviour (a screen's buttons, a calculation, a report) when a
   contract check cannot see the difference.

See [`../IMPLEMENTATION_REPORT.md`](../IMPLEMENTATION_REPORT.md) for what
changed in each phase and how it was verified against this snapshot.
