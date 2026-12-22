"""SCRUM-138: the one Alembic revision for schema analytics.

The tests marked `db` run deployment/postgres/init.sql and `alembic upgrade head`
on a throwaway Postgres. They are skipped unless TEST_DATABASE_URL is set.
"""

import uuid

import pytest

from conftest import AI_DIR

VERSIONS_DIR = AI_DIR / "persistence" / "alembic" / "versions"

EXPECTED_COLUMNS = {
    "jobs": {
        "job_id": ("uuid", "NO"),
        "organization_id": ("uuid", "NO"),
        "video_id": ("uuid", "NO"),
        "camera_id": ("uuid", "NO"),
        "media_ref": ("text", "NO"),
        "content_type": ("text", "NO"),
        "size_bytes": ("bigint", "NO"),
        "recorded_start_utc": ("timestamp with time zone", "YES"),
        "pipeline_version": ("text", "NO"),
        "attempt": ("integer", "NO"),
        "requested_at": ("timestamp with time zone", "NO"),
    },
    "runs": {
        "processing_run_id": ("uuid", "NO"),
        "job_id": ("uuid", "NO"),
        "accepted_at": ("timestamp with time zone", "NO"),
    },
    "search_calls": {
        "search_id": ("uuid", "NO"),
        "organization_id": ("uuid", "NO"),
        "include_tentative": ("boolean", "NO"),
        "request_limit": ("integer", "NO"),
        "hit_count": ("integer", "NO"),
        "called_at": ("timestamp with time zone", "NO"),
    },
    "clip_jobs": {
        "clip_job_id": ("uuid", "NO"),
        "organization_id": ("uuid", "NO"),
        "result_id": ("uuid", "NO"),
        "video_id": ("uuid", "NO"),
        "media_ref": ("text", "NO"),
        "playback_start_ms": ("integer", "NO"),
        "playback_end_ms": ("integer", "NO"),
        "encoding_profile": ("text", "NO"),
        "state": ("text", "NO"),
        "clip_ref": ("text", "YES"),
        "accepted_at": ("timestamp with time zone", "NO"),
    },
    "outbox_callbacks": {
        "outbox_id": ("uuid", "NO"),
        "target_path": ("text", "NO"),
        "body": ("jsonb", "NO"),
        "sequence": ("integer", "NO"),
        "state": ("text", "NO"),
    },
    "live_cameras": {
        "camera_id": ("uuid", "NO"),
        "organization_id": ("uuid", "NO"),
        "config_version": ("integer", "NO"),
        "monitoring": ("text", "NO"),
        "mode": ("text", "NO"),
        "rtsp_url": ("text", "YES"),
        "rules": ("jsonb", "NO"),
        "worker_id": ("text", "YES"),
    },
}

EXPECTED_CHECKS = {
    "clip_jobs": {
        "clip_jobs_start_nonnegative",
        "clip_jobs_end_after_start",
        "clip_jobs_max_window",
        "clip_jobs_profile",
        "clip_jobs_state",
        "clip_jobs_ref_when_ready",
    },
    "live_cameras": {"live_cameras_monitoring", "live_cameras_mode"},
    "outbox_callbacks": {"outbox_callbacks_state"},
    "search_calls": {"search_calls_hit_count_nonnegative"},
    "jobs": set(),
    "runs": set(),
}


# ---- no database needed -----------------------------------------------------------


def test_there_is_exactly_one_alembic_revision():
    revisions = sorted(path.name for path in VERSIONS_DIR.glob("*.py"))
    assert revisions == ["66deccef9278_scrum_138_analytics_schema.py"]


def test_models_declare_the_same_columns_as_the_ticket():
    from ai.persistence.models import Base

    for table, columns in EXPECTED_COLUMNS.items():
        model = Base.metadata.tables[f"analytics.{table}"]
        assert set(model.columns.keys()) == set(columns), table
        for name, (_, nullable) in columns.items():
            assert model.columns[name].nullable is (nullable == "YES"), f"{table}.{name}"
        assert not model.foreign_keys, table


def test_no_embedding_tracklet_window_or_qdrant_table():
    from ai.persistence.models import Base

    for name in Base.metadata.tables:
        for forbidden in ("embedding", "tracklet", "window", "qdrant"):
            assert forbidden not in name


# ---- against a real Postgres (TEST_DATABASE_URL) ------------------------------------------


@pytest.fixture
def admin(migrated_db):
    import psycopg

    dsn = migrated_db.admin.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as conn:
        yield conn


def connect_as(urls, role):
    import psycopg

    url = getattr(urls, role).set(drivername="postgresql")
    return psycopg.connect(url.render_as_string(hide_password=False), autocommit=True)


@pytest.mark.db
def test_upgrade_creates_exactly_the_six_tables(admin):
    rows = admin.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'analytics' AND table_name <> 'alembic_version'"
    ).fetchall()
    assert {row[0] for row in rows} == set(EXPECTED_COLUMNS)


@pytest.mark.db
@pytest.mark.parametrize("table", sorted(EXPECTED_COLUMNS))
def test_table_has_exactly_the_ticket_columns(admin, table):
    rows = admin.execute(
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'analytics' AND table_name = %s",
        (table,),
    ).fetchall()
    assert {name: (data_type, nullable) for name, data_type, nullable in rows} == EXPECTED_COLUMNS[table]


@pytest.mark.db
@pytest.mark.parametrize("table", sorted(EXPECTED_CHECKS))
def test_table_has_the_ticket_check_constraints(admin, table):
    rows = admin.execute(
        "SELECT conname FROM pg_constraint "
        "WHERE contype = 'c' AND conrelid = %s::regclass",
        (f"analytics.{table}",),
    ).fetchall()
    assert {row[0] for row in rows} == EXPECTED_CHECKS[table]


@pytest.mark.db
def test_no_foreign_keys_in_analytics(admin):
    count = admin.execute(
        "SELECT count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
        "WHERE n.nspname = 'analytics' AND c.contype = 'f'"
    ).fetchone()[0]
    assert count == 0


@pytest.mark.db
def test_runs_allows_one_row_per_job_and_search_calls_and_clip_jobs_have_only_the_primary_key(admin):
    def indexes(table):
        rows = admin.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'analytics' AND tablename = %s", (table,)
        ).fetchall()
        return {row[0] for row in rows}

    assert indexes("search_calls") == {"search_calls_pkey"}
    assert indexes("clip_jobs") == {"clip_jobs_pkey"}
    assert len(indexes("runs")) == 2  # primary key and UNIQUE (job_id)


@pytest.mark.db
@pytest.mark.parametrize(
    "sql",
    [
        # clip_ref must be set when ready, and null otherwise
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 0, 1000, 'h264_720p', 'ready', NULL, now())",
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 0, 1000, 'h264_720p', 'queued', 'clips/x.mp4', now())",
        # window over 120000 ms, end before start, negative start, other profile, unknown state
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 0, 120001, 'h264_720p', 'queued', NULL, now())",
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 5000, 1000, 'h264_720p', 'queued', NULL, now())",
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', -1, 1000, 'h264_720p', 'queued', NULL, now())",
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 0, 1000, 'h265_1080p', 'queued', NULL, now())",
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 0, 1000, 'h264_720p', 'done', NULL, now())",
        # outbox state, live camera monitoring and mode, negative hit_count
        "INSERT INTO analytics.outbox_callbacks VALUES (gen_random_uuid(), '/x', '{}', 1, 'dead')",
        "INSERT INTO analytics.live_cameras VALUES (gen_random_uuid(), gen_random_uuid(), 1, 'maybe', "
        "'push', NULL, '[]', NULL)",
        "INSERT INTO analytics.live_cameras VALUES (gen_random_uuid(), gen_random_uuid(), 1, 'on', "
        "'webrtc', NULL, '[]', NULL)",
        "INSERT INTO analytics.search_calls VALUES (gen_random_uuid(), gen_random_uuid(), true, 10, -1, now())",
    ],
    ids=[
        "ready without clip_ref",
        "queued with clip_ref",
        "window over 120000",
        "end before start",
        "negative start",
        "other encoding profile",
        "unknown clip state",
        "unknown outbox state",
        "unknown monitoring",
        "unknown mode",
        "negative hit_count",
    ],
)
def test_check_constraints_reject_bad_rows(admin, sql):
    import psycopg

    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(sql)


@pytest.mark.db
def test_valid_rows_are_accepted(admin):
    admin.execute(
        "INSERT INTO analytics.clip_jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 0, 120000, 'h264_720p', 'ready', 'clips/x.mp4', now())"
    )
    admin.execute(
        "INSERT INTO analytics.jobs VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 'm', 'video/mp4', 10, NULL, 'v1', 1, now())"
    )


@pytest.mark.db
def test_runs_rejects_a_second_row_for_the_same_job(admin):
    import psycopg

    job_id = uuid.uuid4()
    admin.execute("INSERT INTO analytics.runs VALUES (gen_random_uuid(), %s, now())", (job_id,))
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin.execute("INSERT INTO analytics.runs VALUES (gen_random_uuid(), %s, now())", (job_id,))


@pytest.mark.db
@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO analytics.search_calls VALUES (gen_random_uuid(), gen_random_uuid(), true, 10, 0, now())",
        "CREATE TABLE analytics.intruder (id int)",
        "SELECT * FROM analytics.search_calls",
    ],
    ids=["insert", "create table", "select"],
)
def test_shawaf_app_cannot_use_schema_analytics(migrated_db, sql):
    import psycopg

    with connect_as(migrated_db, "app") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql)


@pytest.mark.db
def test_shawaf_ai_cannot_create_a_table_in_schema_app(migrated_db):
    import psycopg

    with connect_as(migrated_db, "ai") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE app.intruder (id int)")


@pytest.mark.db
def test_shawaf_ai_cannot_insert_into_an_app_table(migrated_db, admin):
    import psycopg

    admin.execute("CREATE TABLE app.users_probe (id int)")
    admin.execute("ALTER TABLE app.users_probe OWNER TO shawaf_app")
    try:
        with connect_as(migrated_db, "ai") as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("INSERT INTO app.users_probe VALUES (1)")
    finally:
        admin.execute("DROP TABLE app.users_probe")
