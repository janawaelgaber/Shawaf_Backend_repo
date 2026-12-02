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

## Status

Done: SCRUM-20, SCRUM-131, SCRUM-137, SCRUM-138, SCRUM-139, and the label registry for SCRUM-51 to SCRUM-55.
Waiting on `ai/packages/vendor/` from the AI team: SCRUM-140 and the certification checks (SCRUM-39, SCRUM-47 to SCRUM-55).
