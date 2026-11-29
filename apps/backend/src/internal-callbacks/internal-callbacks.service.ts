import { Injectable, Optional } from '@nestjs/common';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import type {
  AckEnvelope,
  CompletedCallback,
  FailedCallback,
  ProgressCallback,
} from '../inference-client/generated/callbacks';
import { ProcessingCallbacks } from '../videos/processing-callbacks';
import { CallbackDatabase } from './callback-database';

type ProcessingUpdate =
  | { kind: 'completed'; body: CompletedCallback }
  | { kind: 'failed'; body: FailedCallback }
  | { kind: 'progress'; body: ProgressCallback };

@Injectable()
export class InternalCallbacksService {
  constructor(
    private readonly database: CallbackDatabase,
    @Optional() private readonly processing?: ProcessingCallbacks,
  ) {}

  async apply(update: ProcessingUpdate): Promise<AckEnvelope> {
    const processing = this.processing;
    if (!processing) {
      throw new ShawafException(ErrorCode.PIPELINE_UNAVAILABLE, 'Video processing service is unavailable');
    }

    return this.database.$transaction(async (tx) => {
      const receipt = await tx.callbackReceipt.createMany({
        data: {
          source: 'inference',
          resourceType: 'processing_job',
          resourceId: update.body.job_id.toLowerCase(),
          sequence: update.body.sequence,
        },
        skipDuplicates: true,
      });
      if (receipt.count === 0) {
        return { data: { accepted: true, duplicate: true } };
      }

      let applied: boolean;
      switch (update.kind) {
        case 'completed':
          applied = await processing.markCompleted(update.body, tx);
          break;
        case 'failed':
          applied = await processing.markFailed(update.body, tx);
          break;
        case 'progress':
          applied = await processing.applyProgress(update.body, tx);
          break;
      }
      if (!applied) {
        throw new ShawafException(ErrorCode.JOB_NOT_FOUND, 'Processing job was not found');
      }
      return { data: { accepted: true, duplicate: false } };
    });
  }
}
