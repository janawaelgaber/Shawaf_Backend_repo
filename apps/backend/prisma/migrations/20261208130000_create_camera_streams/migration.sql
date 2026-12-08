-- SCRUM-119: camera stream and detection rules, one row per camera.
CREATE TABLE "app"."camera_streams" (
    "camera_id" UUID NOT NULL,
    "mode" TEXT NOT NULL,
    "rtsp_url" TEXT,
    "config_version" INTEGER NOT NULL DEFAULT 1,
    "monitoring" TEXT NOT NULL DEFAULT 'off',
    "rules" JSONB NOT NULL DEFAULT '[]',

    CONSTRAINT "camera_streams_pkey" PRIMARY KEY ("camera_id"),
    CONSTRAINT "camera_streams_mode_check" CHECK ("mode" IN ('rtsp_pull', 'push')),
    CONSTRAINT "camera_streams_monitoring_check" CHECK ("monitoring" IN ('on', 'off')),
    CONSTRAINT "camera_streams_camera_id_fkey"
        FOREIGN KEY ("camera_id") REFERENCES "app"."cameras"("id")
        ON DELETE RESTRICT ON UPDATE CASCADE
);
