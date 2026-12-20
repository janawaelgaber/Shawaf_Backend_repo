CREATE TABLE "app"."uploads" (
    "id" UUID NOT NULL,
    "organization_id" UUID NOT NULL,
    "camera_id" UUID NOT NULL,
    "video_id" UUID NOT NULL,
    "expected_size_bytes" BIGINT NOT NULL,
    "status" TEXT NOT NULL DEFAULT 'uploaded',
    "seal_idempotency_key" TEXT,
    "job_id" UUID,
    "created_at" TIMESTAMPTZ(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "uploads_pkey" PRIMARY KEY ("id"),
    CONSTRAINT "uploads_video_id_key" UNIQUE ("video_id"),
    CONSTRAINT "uploads_job_id_key" UNIQUE ("job_id"),
    CONSTRAINT "uploads_organization_id_fkey"
        FOREIGN KEY ("organization_id") REFERENCES "app"."organizations"("id")
        ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT "uploads_camera_id_fkey"
        FOREIGN KEY ("camera_id") REFERENCES "app"."cameras"("id")
        ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT "uploads_video_id_fkey"
        FOREIGN KEY ("video_id") REFERENCES "app"."videos"("id")
        ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE INDEX "uploads_organization_id_camera_id_idx"
    ON "app"."uploads"("organization_id", "camera_id");
