import type { Prisma } from '@prisma/client';
import type { LiveEventCallback } from '../inference-client/generated/live-event';

/** SCRUM-90 binds the alert service to this token and uses the supplied transaction. */
export abstract class LiveEventCallbacks {
  abstract recordLiveEvent(event: LiveEventCallback, tx: Prisma.TransactionClient): Promise<void>;
}
