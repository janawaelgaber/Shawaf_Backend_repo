import type { Prisma } from '@prisma/client';
import type { ClipStatusCallback } from '../inference-client/generated/callbacks';

export type ClipStatus = Pick<ClipStatusCallback, 'clip_job_id' | 'sequence'> & (
  | { state: 'ready'; clip_ref: string }
  | { state: 'failed'; clip_ref: null }
);

/** SCRUM-82 binds the clip service to this token and uses the supplied transaction. */
export abstract class ClipCallbacks {
  abstract applyStatus(status: ClipStatus, tx: Prisma.TransactionClient): Promise<void>;
}
