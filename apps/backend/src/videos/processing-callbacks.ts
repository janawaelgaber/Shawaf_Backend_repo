import type { Prisma } from '@prisma/client';
import type {
  CompletedCallback,
  FailedCallback,
  ProgressCallback,
} from '../inference-client/generated/callbacks';

/**
 * SCRUM-36 binds its ProcessingService to this token in VideosModule.
 * Use the supplied transaction for the video write. Return false if the job is unknown.
 */
export abstract class ProcessingCallbacks {
  abstract markCompleted(callback: CompletedCallback, tx: Prisma.TransactionClient): Promise<boolean>;
  abstract markFailed(callback: FailedCallback, tx: Prisma.TransactionClient): Promise<boolean>;
  abstract applyProgress(callback: ProgressCallback, tx: Prisma.TransactionClient): Promise<boolean>;
}
