import { Body, Controller, HttpCode, HttpStatus, Param, Post, UseGuards } from '@nestjs/common';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { InferenceSignatureGuard } from '../common/hmac/inference-signature.guard';
import type {
  AckEnvelope,
  CompletedCallback,
  FailedCallback,
  ProgressCallback,
} from '../inference-client/generated/callbacks';
import { InternalCallbacksService } from './internal-callbacks.service';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/i;
const MAX_SEQUENCE = 2_147_483_647;

function assertCallbackIdentity(jobId: string, body: CompletedCallback | FailedCallback | ProgressCallback): void {
  if (
    !UUID.test(jobId) ||
    typeof body?.job_id !== 'string' ||
    body.job_id.toLowerCase() !== jobId.toLowerCase() ||
    !Number.isInteger(body.sequence) ||
    body.sequence < 1 ||
    body.sequence > MAX_SEQUENCE ||
    typeof body.sent_at !== 'string' ||
    !TIMESTAMP.test(body.sent_at) ||
    !Number.isFinite(Date.parse(body.sent_at))
  ) {
    throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid processing callback identity or sequence');
  }
}

@Controller('internal/v1/processing-jobs/:jobId')
@UseGuards(InferenceSignatureGuard)
export class InternalCallbacksController {
  constructor(private readonly callbacks: InternalCallbacksService) {}

  @Post('completed')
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

  @Post('failed')
  @HttpCode(HttpStatus.OK)
  failed(@Param('jobId') jobId: string, @Body() body: FailedCallback): Promise<AckEnvelope> {
    assertCallbackIdentity(jobId, body);
    if ((body.failed_stage !== 'probe' && body.failed_stage !== 'index') || typeof body.error !== 'string') {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid processing callback failure');
    }
    const { job_id, sequence, sent_at, failed_stage, error } = body;
    return this.callbacks.apply({ kind: 'failed', body: { job_id, sequence, sent_at, failed_stage, error } });
  }

  @Post('progress')
  @HttpCode(HttpStatus.OK)
  progress(@Param('jobId') jobId: string, @Body() body: ProgressCallback): Promise<AckEnvelope> {
    assertCallbackIdentity(jobId, body);
    if (body.stage !== 'probe' && body.stage !== 'index') {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid processing callback stage');
    }
    const { job_id, sequence, sent_at, stage } = body;
    return this.callbacks.apply({ kind: 'progress', body: { job_id, sequence, sent_at, stage } });
  }
}
