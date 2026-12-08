-- SCRUM-82: NestJS copy of clip_ref, one clip job per search result.
CREATE TABLE "app"."clip_jobs" (
    "clip_job_id" UUID NOT NULL,
    "result_id" UUID NOT NULL,
    "organization_id" UUID NOT NULL,
    "state" TEXT NOT NULL,
    "clip_ref" TEXT,
    "created_at" TIMESTAMPTZ(6) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ(6) NOT NULL,

    CONSTRAINT "clip_jobs_pkey" PRIMARY KEY ("clip_job_id"),
    CONSTRAINT "clip_jobs_result_id_key" UNIQUE ("result_id"),
    CONSTRAINT "clip_jobs_result_id_fkey"
        FOREIGN KEY ("result_id") REFERENCES "app"."search_results"("result_id")
        ON DELETE RESTRICT ON UPDATE CASCADE
);
