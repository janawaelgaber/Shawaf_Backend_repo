import { Injectable } from '@nestjs/common';
import { Prisma } from '@prisma/client';
import {
  CompletedCallback,
  FailedCallback,
  ProgressCallback,
} from '../inference-client/generated/callbacks';
import { ProcessingCallbacks } from './processing-callbacks';

@Injectable()
export class VideoProcessingCallbacks extends ProcessingCallbacks {
  async markCompleted(
    callback: CompletedCallback,
    tx: Prisma.TransactionClient,
  ): Promise<boolean> {
    const upload = await tx.upload.findUnique({
      where: { jobId: callback.job_id.toLowerCase() },
      select: { videoId: true },
    });

    if (!upload) return false;

    const mediaInfo: Prisma.InputJsonObject = {
      duration_ms: callback.media_info.duration_ms,
      width: callback.media_info.width,
      height: callback.media_info.height,
      fps: callback.media_info.fps,
      codec: callback.media_info.codec,
    };

    const result = await tx.video.updateMany({
      where: { id: upload.videoId },
      data: {
        state: 'ready',
        mediaInfo,
        stage: null,
      },
    });

    return result.count === 1;
  }

  async markFailed(
    callback: FailedCallback,
    tx: Prisma.TransactionClient,
  ): Promise<boolean> {
    const upload = await tx.upload.findUnique({
      where: { jobId: callback.job_id.toLowerCase() },
      select: { videoId: true },
    });

    if (!upload) return false;

    const result = await tx.video.updateMany({
      where: { id: upload.videoId },
      data: {
        state: 'failed',
        mediaInfo: Prisma.DbNull,
        stage: callback.failed_stage,
      },
    });

    return result.count === 1;
  }

  async applyProgress(
    callback: ProgressCallback,
    tx: Prisma.TransactionClient,
  ): Promise<boolean> {
    const upload = await tx.upload.findUnique({
      where: { jobId: callback.job_id.toLowerCase() },
      select: { videoId: true },
    });

    if (!upload) return false;

    const result = await tx.video.updateMany({
      where: {
        id: upload.videoId,
        state: { in: ['pending_dispatch', 'queued', 'running'] },
        ...(callback.stage === 'probe' ? { OR: [{ stage: null }, { stage: 'probe' }] } : {}),
      },
      data: {
        state: 'running',
        stage: callback.stage,
      },
    });

    // A late progress callback is already superseded. Acknowledge it without
    // reverting a completed video or moving index back to probe.
    if (result.count === 1) return true;
    return Boolean(await tx.video.findUnique({ where: { id: upload.videoId }, select: { id: true } }));
  }
}
