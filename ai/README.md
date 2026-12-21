# ai

FastAPI on port 8000, prefix `/internal/v1`.

| Path | Owner |
|---|---|
| `api/`, `workers/`, `pipeline/runner.py`, `media/`, `live/` | Omar |
| `contracts/`, `registry/`, `packages/`, `persistence/`, `pipeline/validation.py`, `api/routes/search.py` | Ola |

`persistence/models.py` is schema `analytics`. SCRUM-138 is the only revision. Create it with:

```bash
alembic -c ai/persistence/alembic.ini revision --autogenerate -m "SCRUM-138 analytics schema"
```

Omar does not add a revision. `workers/celery_app.py` declares `pipeline.gpu`, `pipeline.cpu`, `media.clips`, and `callbacks`. The live worker is not one of those queues.

`pyproject.toml` lives in this folder (SCRUM-45, SCRUM-130). It points setuptools and pytest one level up (`where = [".."]`, `pythonpath = [".."]`) so the `ai` package is found from inside `ai/`. Python 3.11 or newer.

Run these from this folder with a virtual environment active:

```bash
pip install -e ".[dev]"
pytest
uvicorn ai.api.main:app --port 8000
```

Expected: `5 passed`, then `Uvicorn running on http://127.0.0.1:8000`. Open `http://127.0.0.1:8000/docs` to see the routes. `/` returns 404 because no route is defined there.

Alembic commands use a path from the repository root:

```bash
alembic -c ai/persistence/alembic.ini upgrade head
```

CI runs the same `pip install` and `pytest` with `working-directory: ai` in `.github/workflows/backend.yml`.

## Real AI packages (SCRUM-140)

The AI team's code is vendored unchanged in `packages/vendor/` (`events`, `nlp`, `detection`, `tracking`). `packages/index.py`, `search.py` and `events.py` are the only switch to it, and `packages/tracks.py` runs detection, tracking and ReID inside `index_video`. Differences from the contract: [`contracts/ai-integration-mismatches.md`](contracts/ai-integration-mismatches.md).

Real mode needs the `models` extra (Python 3.12, CPU torch shown) and the weights, which are never committed:

```bash
pip install --extra-index-url https://download.pytorch.org/whl/cpu -e ".[dev,models]"
cd .. && python -m ai.packages.tools.download_weights          # needs read access to SHAWAFF/shawaf-backend
python -m ai.packages.tools.download_weights --verify          # SHA-256 of every installed file
PACKAGE_MODE=real python -m ai.contracts.check_retrieval
python -m ai.contracts.check_index_models CLIP --out-dir ai/contracts/cert                          # SCRUM-39, 47-50
PACKAGE_MODE=real python -m ai.contracts.check_events CLIP --expect fight --out ai/contracts/cert/scrum-51-fight.json
```

`check_events` passes when the expected label is at or above its registry `min_score`, as the live worker applies it. The saved detections stay raw. `--max-side 640` shrinks large clips (4K) as they are read, and `--crop X,Y,W,H` removes black bars first. The run block records both. `--diagnose` also records what the action model and the fire model each said, because the package returns at most one detection per window.

`ai/packages/tools/weights.lock.json` pins every file and its hash at one Hugging Face revision. `--from-local DIR` installs from files already on disk, after the same hash check.

At load time, the events and NLP packages are checked through their manifests. Detection and tracking have no manifest, so `ai/packages/tracks.artifacts.json` pins every one of their files, code and weights, by SHA-256. `tracks.py` checks it before each index call, and any difference fails the index with `PIPELINE_UNAVAILABLE`. When the AI team hands over new detection or tracking files, regenerate that list with both weights installed:

```bash
python -m ai.packages.tools.make_tracks_inventory           # rewrite tracks.artifacts.json (refuses if a weight is missing or not the locked one)
python -m ai.packages.tools.make_tracks_inventory --check   # compare only, change nothing; exit 1 on any difference
```

`ai/tests/test_scrum_140_connect.py` fails until the list, the files and `weights.lock.json` agree.

## Status

Done: SCRUM-20, SCRUM-131, SCRUM-137, SCRUM-138, SCRUM-139, and SCRUM-140 (the AI team's packages are connected with `PACKAGE_MODE=real`).

Certification, real mode on CPU, outputs in [`contracts/cert/`](contracts/cert/):

The events package in use is **2.0.0** (`315349b`). 2.1.0 (`a45fe32`) was tried and reverted, because its fire priority breaks SCRUM-51 (item 29). Its results are kept as the record (`*-v2.1*.json`). `ai/packages/events.py` accepts both package answers, so moving to a fixed 2.1.x is a file swap (vendor files and manifest).

- Passed on 2.0.0: SCRUM-39, SCRUM-47, SCRUM-48, SCRUM-49, SCRUM-50, SCRUM-51 (confirmed again after the revert: `scrum-51-fight-v2.0-recheck.json`), SCRUM-52 (frames 30–89, which contain the fall: `scrum-52-fall-30-89.json`; the first cert, `scrum-52-fall.json`, uses frames 64–123, which start after the fall, when she is already on the floor), SCRUM-54 (on the second fire clip; the first clip failed, see item 24).
- Not passed: SCRUM-55. Two running clips, four windows: no `running` detection, and one window returns a false `fire` above threshold, on both 2.0.0 and 2.1.0 (item 25).
- On 2.1.0, SCRUM-51 fails: the fight clip returns `fire` (item 29). Fix needed from the AI team before upgrading.
- Deferred to Phase 2 (no model): SCRUM-53. `crowd_formation` stays registered but unsupported (item 1).
- Phase 2, not started: SCRUM-101.

Item numbers refer to [`contracts/ai-integration-mismatches.md`](contracts/ai-integration-mismatches.md).
