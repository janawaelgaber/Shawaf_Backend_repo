CREATE TABLE "app"."alerts" (
    "alert_id" UUID NOT NULL,
    "camera_id" UUID NOT NULL,
    "organization_id" UUID NOT NULL,
    "label" TEXT NOT NULL,
    "external_event_id" TEXT NOT NULL,
    "opened_at" TIMESTAMPTZ(6) NOT NULL,
    "status" TEXT NOT NULL,

    CONSTRAINT "alerts_pkey" PRIMARY KEY ("alert_id"),
    CONSTRAINT "alerts_camera_id_fkey" FOREIGN KEY ("camera_id") REFERENCES "app"."cameras"("id") ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT "alerts_organization_id_fkey" FOREIGN KEY ("organization_id") REFERENCES "app"."organizations"("id") ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE UNIQUE INDEX "alerts_organization_id_external_event_id_key"
ON "app"."alerts"("organization_id", "external_event_id");
