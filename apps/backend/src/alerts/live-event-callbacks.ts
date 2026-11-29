import type { Prisma } from '@prisma/client';
import type { LiveEventCallback } from '../inference-client/generated/live-event';

/** Persists a verified live event in the same transaction as its callback receipt. */
export abstract class LiveEventCallbacks {
  abstract recordLiveEvent(event: LiveEventCallback, tx: Prisma.TransactionClient): Promise<void>;
}
