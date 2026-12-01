"""SCRUM-138 analytics schema

Revision ID: 66deccef9278
Revises: 
Create Date: 2026-11-21 02:28:27.697293

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '66deccef9278'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('clip_jobs',
    sa.Column('clip_job_id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('result_id', sa.UUID(), nullable=False),
    sa.Column('video_id', sa.UUID(), nullable=False),
    sa.Column('media_ref', sa.Text(), nullable=False),
    sa.Column('playback_start_ms', sa.Integer(), nullable=False),
    sa.Column('playback_end_ms', sa.Integer(), nullable=False),
    sa.Column('encoding_profile', sa.Text(), nullable=False),
    sa.Column('state', sa.Text(), nullable=False),
    sa.Column('clip_ref', sa.Text(), nullable=True),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("(state = 'ready' AND clip_ref IS NOT NULL) OR (state <> 'ready' AND clip_ref IS NULL)", name='clip_jobs_ref_when_ready'),
    sa.CheckConstraint("encoding_profile = 'h264_720p'", name='clip_jobs_profile'),
    sa.CheckConstraint("state IN ('queued', 'running', 'ready', 'failed')", name='clip_jobs_state'),
    sa.CheckConstraint('playback_end_ms - playback_start_ms <= 120000', name='clip_jobs_max_window'),
    sa.CheckConstraint('playback_end_ms >= playback_start_ms', name='clip_jobs_end_after_start'),
    sa.CheckConstraint('playback_start_ms >= 0', name='clip_jobs_start_nonnegative'),
    sa.PrimaryKeyConstraint('clip_job_id'),
    schema='analytics'
    )
    op.create_table('jobs',
    sa.Column('job_id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('video_id', sa.UUID(), nullable=False),
    sa.Column('camera_id', sa.UUID(), nullable=False),
    sa.Column('media_ref', sa.Text(), nullable=False),
    sa.Column('content_type', sa.Text(), nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('recorded_start_utc', sa.DateTime(timezone=True), nullable=True),
    sa.Column('pipeline_version', sa.Text(), nullable=False),
    sa.Column('attempt', sa.Integer(), nullable=False),
    sa.Column('requested_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('job_id'),
    schema='analytics'
    )
    op.create_table('live_cameras',
    sa.Column('camera_id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('config_version', sa.Integer(), nullable=False),
    sa.Column('monitoring', sa.Text(), nullable=False),
    sa.Column('mode', sa.Text(), nullable=False),
    sa.Column('rtsp_url', sa.Text(), nullable=True),
    sa.Column('rules', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('worker_id', sa.Text(), nullable=True),
    sa.CheckConstraint("mode IN ('rtsp_pull', 'push')", name='live_cameras_mode'),
    sa.CheckConstraint("monitoring IN ('on', 'off')", name='live_cameras_monitoring'),
    sa.PrimaryKeyConstraint('camera_id'),
    schema='analytics'
    )
    op.create_table('outbox_callbacks',
    sa.Column('outbox_id', sa.UUID(), nullable=False),
    sa.Column('target_path', sa.Text(), nullable=False),
    sa.Column('body', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('sequence', sa.Integer(), nullable=False),
    sa.Column('state', sa.Text(), nullable=False),
    sa.CheckConstraint("state IN ('pending', 'delivered', 'failed')", name='outbox_callbacks_state'),
    sa.PrimaryKeyConstraint('outbox_id'),
    schema='analytics'
    )
    op.create_table('search_calls',
    sa.Column('search_id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('include_tentative', sa.Boolean(), nullable=False),
    sa.Column('request_limit', sa.Integer(), nullable=False),
    sa.Column('hit_count', sa.Integer(), nullable=False),
    sa.Column('called_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('hit_count >= 0', name='search_calls_hit_count_nonnegative'),
    sa.PrimaryKeyConstraint('search_id'),
    schema='analytics'
    )
    op.create_table('runs',
    sa.Column('processing_run_id', sa.UUID(), nullable=False),
    sa.Column('job_id', sa.UUID(), nullable=False),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('processing_run_id'),
    sa.UniqueConstraint('job_id'),
    schema='analytics'
    )


def downgrade() -> None:
    op.drop_table('runs', schema='analytics')
    op.drop_table('search_calls', schema='analytics')
    op.drop_table('outbox_callbacks', schema='analytics')
    op.drop_table('live_cameras', schema='analytics')
    op.drop_table('jobs', schema='analytics')
    op.drop_table('clip_jobs', schema='analytics')