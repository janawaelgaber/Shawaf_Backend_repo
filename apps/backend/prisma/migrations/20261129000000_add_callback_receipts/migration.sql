CREATE TABLE "app"."callback_receipts" (
    "source" TEXT NOT NULL,
    "resource_type" TEXT NOT NULL,
    "resource_id" TEXT NOT NULL,
    "sequence" INTEGER NOT NULL,

    CONSTRAINT "callback_receipts_pkey" PRIMARY KEY ("source", "resource_type", "resource_id", "sequence")
);
