CREATE TABLE "app"."search_queries" (
    "search_id" UUID NOT NULL,
    "organization_id" UUID NOT NULL,
    "query_text" TEXT NOT NULL,
    "created_at" TIMESTAMPTZ(6) NOT NULL,

    CONSTRAINT "search_queries_pkey" PRIMARY KEY ("search_id"),
    CONSTRAINT "search_queries_organization_id_fkey" FOREIGN KEY ("organization_id") REFERENCES "app"."organizations"("id") ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE TABLE "app"."search_results" (
    "result_id" UUID NOT NULL,
    "search_id" UUID NOT NULL,
    "video_id" UUID NOT NULL,
    "match_start_ms" INTEGER NOT NULL,
    "match_end_ms" INTEGER NOT NULL,
    "playback_start_ms" INTEGER NOT NULL,
    "playback_end_ms" INTEGER NOT NULL,
    "rank" INTEGER NOT NULL,

    CONSTRAINT "search_results_pkey" PRIMARY KEY ("result_id"),
    CONSTRAINT "search_results_search_id_fkey" FOREIGN KEY ("search_id") REFERENCES "app"."search_queries"("search_id") ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT "search_results_video_id_fkey" FOREIGN KEY ("video_id") REFERENCES "app"."videos"("id") ON DELETE RESTRICT ON UPDATE CASCADE
);
