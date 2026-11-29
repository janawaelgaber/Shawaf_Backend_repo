import { Body, Controller, HttpCode, HttpStatus, Param, Post, UseGuards } from '@nestjs/common';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { InferenceSignatureGuard } from '../common/hmac/inference-signature.guard';
import type {
  AckEnvelope,
  ClipStatusCallback,
  CompletedCallback,
  FailedCallback,
  ProgressCallback,
} from '../inference-client/generated/callbacks';
import type { LiveEventCallback, LiveEventLabelName } from '../inference-client/generated/live-event';
import { InternalCallbacksService } from './internal-callbacks.service';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/i;
const MAX_SEQUENCE = 2_147_483_647;
const LIVE_EVENT_LABELS = new Set<LiveEventLabelName>(['fight', 'fall', 'running', 'crowd_formation', 'fire']);

function isCallbackSequence(sequence: number): boolean {
  return Number.isInteger(sequence) && sequence >= 1 && sequence <= MAX_SEQUENCE;
}

function isCallbackTimestamp(timestamp: string): boolean {
  return typeof timestamp === 'string' && TIMESTAMP.test(timestamp) && Number.isFinite(Date.parse(timestamp));
}

function assertCallbackIdentity(jobId: string, body: CompletedCallback | FailedCallback | ProgressCallback): void {
  if (
    !UUID.test(jobId) ||
    typeof body?.job_id !== 'string' ||
    body.job_id.toLowerCase() !== jobId.toLowerCase() ||
    !isCallbackSequence(body.sequence) ||
    !isCallbackTimestamp(body.sent_at)
  ) {
    throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid processing callback identity or sequence');
  }
}

@Controller('internal/v1')
@UseGuards(InferenceSignatureGuard)
export class InternalCallbacksController {
  constructor(private readonly callbacks: InternalCallbacksService) {}

  @Post('processing-jobs/:jobId/completed')
  @HttpCode(HttpStatus.OK)
  completed(@Param('jobId') jobId: string, @Body() body: CompletedCallback): Promise<AckEnvelope> {
    assertCallbackIdentity(jobId, body);
    const media = body.media_info;
    if (
      !Number.isSafeInteger(media?.duration_ms) ||
      !Number.isSafeInteger(media.width) ||
      !Number.isSafeInteger(media.height) ||
      !Number.isFinite(media.fps) ||
      typeof media.codec !== 'string'
    ) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid processing callback media_info');
    }
    // Forward only the probe fields defined by the contract.
    const { duration_ms, width, height, fps, codec } = media;
    return this.callbacks.apply({
      kind: 'completed',
      body: {
        job_id: body.job_id,
        sequence: body.sequence,
        sent_at: body.sent_at,
        media_info: { duration_ms, width, height, fps, codec },
      },
    });
  }

  @Post('processing-jobs/:jobId/failed')
  @HttpCode(HttpStatus.OK)
  failed(@Param('jobId') jobId: string, @Body() body: FailedCallback): Promise<AckEnvelope> {
    assertCallbackIdentity(jobId, body);
    if ((body.failed_stage !== 'probe' && body.failed_stage !== 'index') || typeof body.error !== 'string') {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid processing callback failure');
    }
    const { job_id, sequence, sent_at, failed_stage, error } = body;
    return this.callbacks.apply({ kind: 'failed', body: { job_id, sequence, sent_at, failed_stage, error } });
  }

  @Post('processing-jobs/:jobId/progress')
  @HttpCode(HttpStatus.OK)
  progress(@Param('jobId') jobId: string, @Body() body: ProgressCallback): Promise<AckEnvelope> {
    assertCallbackIdentity(jobId, body);
    if (body.stage !== 'probe' && body.stage !== 'index') {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid processing callback stage');
    }
    const { job_id, sequence, sent_at, stage } = body;
    return this.callbacks.apply({ kind: 'progress', body: { job_id, sequence, sent_at, stage } });
  }

  @Post('live-events')
  @HttpCode(HttpStatus.OK)
  liveEvent(@Body() body: LiveEventCallback): Promise<AckEnvelope> {
    if (
      typeof body?.camera_id !== 'string' || !UUID.test(body.camera_id) ||
      typeof body.organization_id !== 'string' || !UUID.test(body.organization_id) ||
      !LIVE_EVENT_LABELS.has(body.label) ||
      !Number.isFinite(body.score) ||
      typeof body.external_event_id !== 'string' || !body.external_event_id.trim() ||
      !isCallbackSequence(body.sequence) ||
      !isCallbackTimestamp(body.sent_at)
    ) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid live event callback');
    }

    const { camera_id, organization_id, label, score, external_event_id, sequence, sent_at } = body;
    return this.callbacks.applyLiveEvent({
      camera_id, organization_id, label, score, external_event_id, sequence, sent_at,
    });
  }

  @Post('clip-jobs/:clipJobId/status')
  @HttpCode(HttpStatus.OK)
  clipStatus(@Param('clipJobId') clipJobId: string, @Body() body: ClipStatusCallback): Promise<AckEnvelope> {
    if (
      !UUID.test(clipJobId) ||
      typeof body?.clip_job_id !== 'string' ||
      body.clip_job_id.toLowerCase() !== clipJobId.toLowerCase() ||
      !isCallbackSequence(body.sequence)
    ) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid clip callback identity or sequence');
    }

    const { clip_job_id, sequence, state, clip_ref } = body;
    if (state === 'ready' && typeof clip_ref === 'string' && clip_ref.trim()) {
      return this.callbacks.applyClipStatus({ clip_job_id, sequence, state, clip_ref });
    }
    if (state === 'failed' && clip_ref === null) {
      return this.callbacks.applyClipStatus({ clip_job_id, sequence, state, clip_ref });
    }
    throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid clip callback state or clip_ref');
  }
}
