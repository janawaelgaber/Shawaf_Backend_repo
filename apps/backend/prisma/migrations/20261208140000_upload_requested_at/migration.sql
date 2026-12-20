-- Preserve the original job timestamp across retries of the same seal.
ALTER TABLE "app"."uploads" ADD COLUMN "requested_at" TIMESTAMPTZ(6);
