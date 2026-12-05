import { Injectable, Optional } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import { LiveEventCallbacks } from '../alerts/live-event-callbacks';
import { ClipCallbacks, type ClipStatus } from '../clips/clip-callbacks';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import type {
  AckEnvelope,
  CompletedCallback,
  FailedCallback,
  ProgressCallback,
} from '../inference-client/generated/callbacks';
import type { LiveEventCallback } from '../inference-client/generated/live-event';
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
    @Optional() private readonly liveEvents?: LiveEventCallbacks,
    @Optional() private readonly clips?: ClipCallbacks,
  ) {}

  async apply(update: ProcessingUpdate): Promise<AckEnvelope> {
    const processing = this.processing;
    if (!processing) {
      throw new ShawafException(ErrorCode.PIPELINE_UNAVAILABLE, 'Video processing service is unavailable');
    }

    return this.database.$transaction((tx) => this.applyOnce(
      tx, 'processing_job', update.body.job_id.toLowerCase(), update.body.sequence, async () => {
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
      },
    ));
  }

  async applyLiveEvent(event: LiveEventCallback): Promise<AckEnvelope> {
    const liveEvents = this.liveEvents;
    if (!liveEvents) {
      throw new ShawafException(ErrorCode.PIPELINE_UNAVAILABLE, 'Live event service is unavailable');
    }

    return this.database.$transaction(async (tx) => {
      const camera = await tx.camera.findUnique({
        where: { id: event.camera_id },
        select: { organizationId: true },
      });
      if (!camera || camera.organizationId !== event.organization_id.toLowerCase()) {
        throw new ShawafException(ErrorCode.CAMERA_NOT_FOUND, 'Camera was not found in the event organization');
      }

      const organizationId = camera.organizationId;
      const resourceId = `${organizationId}:${event.external_event_id}`;
      return this.applyOnce(tx, 'live_event', resourceId, event.sequence, () =>
        liveEvents.recordLiveEvent({ ...event, organization_id: organizationId }, tx),
      );
    });
  }

  async applyClipStatus(status: ClipStatus): Promise<AckEnvelope> {
    const clips = this.clips;
    if (!clips) {
      throw new ShawafException(ErrorCode.PIPELINE_UNAVAILABLE, 'Clip status service is unavailable');
    }

    return this.database.$transaction((tx) => this.applyOnce(
      tx, 'clip_job', status.clip_job_id.toLowerCase(), status.sequence, () => clips.applyStatus(status, tx),
    ));
  }

  private async applyOnce(
    tx: Prisma.TransactionClient,
    resourceType: 'processing_job' | 'live_event' | 'clip_job',
    resourceId: string,
    sequence: number,
    apply: () => Promise<void>,
  ): Promise<AckEnvelope> {
    const receipt = await tx.callbackReceipt.createMany({
      data: { source: 'inference', resourceType, resourceId, sequence },
      skipDuplicates: true,
    });
    if (receipt.count === 0) {
      return { data: { accepted: true, duplicate: true } };
    }
    await apply();
    return { data: { accepted: true, duplicate: false } };
  }
}
