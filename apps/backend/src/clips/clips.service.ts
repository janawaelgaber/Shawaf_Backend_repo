import type { Role } from '../auth/auth.types';
import { enforcePermission } from '../common/auth/permissions.guard';
import { Injectable } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import { randomUUID } from 'node:crypto';
import type { CameraScope } from '../common/auth/camera-scope';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { InferenceClient } from '../inference-client/inference.client';
import { CallbackDatabase } from '../internal-callbacks/callback-database';
import { StorageService } from '../storage/storage.service';
import { ClipCallbacks, type ClipStatus } from './clip-callbacks';

const CLIP_URL_EXPIRY_SECONDS = 900;

export type ClipResponse =
  | { status: 200; body: { data: { url: string; expires_at: string } } }
  | { status: 202; body: { data: { clip_job_id: string; state: 'queued' } } };

interface ClipJobRow {
  clipJobId: string;
  state: string;
  clipRef: string | null;
}

/**
 * SCRUM-82. Requests the clip for a saved search moment and returns a signed URL.
 * NestJS never cuts the file (Omar, SCRUM-136) and never applies a playback pad:
 * playback_start_ms and playback_end_ms are copied from the SCRUM-69 result as stored.
 */
@Injectable()
export class ClipsService extends ClipCallbacks {
  constructor(
    private readonly database: CallbackDatabase,
    private readonly inference: InferenceClient,
    private readonly storage: StorageService,
  ) {
    super();
  }

  async requestClip(scope: CameraScope, resultId: string, role: Role, requestId?: string): Promise<ClipResponse> {
    const id = resultId.toLowerCase();
    const result = await this.database.searchResult.findFirst({
      where: { resultId: id, search: { organizationId: scope.organization_id } },
      select: {
        resultId: true,
        videoId: true,
        playbackStartMs: true,
        playbackEndMs: true,
        video: { select: { cameraId: true, mediaRef: true } },
      },
    });

    // Another organization, or a camera outside the caller's scope: 404, and inference is never called.
    if (
      !result ||
      !scope.camera_ids.some((cameraId) => cameraId.toLowerCase() === result.video.cameraId.toLowerCase())
    ) {
      throw new ShawafException(ErrorCode.RESULT_NOT_FOUND, 'Search result was not found');
    }

    enforcePermission(role, 'videos.play');

    await this.database.clipJob.createMany({
      data: {
        clipJobId: randomUUID(),
        resultId: result.resultId,
        organizationId: scope.organization_id,
        state: 'pending_dispatch',
      },
      skipDuplicates: true,
    });
    let clip = await this.findClip(result.resultId);

    if (clip.state === 'ready' && clip.clipRef) {
      return this.signed(clip.clipRef);
    }
    if (clip.state === 'queued') {
      return queued(clip.clipJobId);
    }
    if (clip.state === 'failed') {
      // A failed cut is retried under a new clip_job_id so its callbacks are not deduplicated away.
      await this.database.clipJob.updateMany({
        where: { clipJobId: clip.clipJobId, state: 'failed' },
        data: { clipJobId: randomUUID(), state: 'pending_dispatch', clipRef: null },
      });
      clip = await this.findClip(result.resultId);
      if (clip.state !== 'pending_dispatch') {
        return clip.state === 'ready' && clip.clipRef ? this.signed(clip.clipRef) : queued(clip.clipJobId);
      }
    }

    const receipt = await this.inference.submitClipJob({
      clip_job_id: clip.clipJobId,
      organization_id: scope.organization_id,
      result_id: result.resultId,
      video_id: result.videoId,
      media_ref: result.video.mediaRef,
      playback_start_ms: result.playbackStartMs,
      playback_end_ms: result.playbackEndMs,
      encoding_profile: 'h264_720p',
    }, requestId);

    if (receipt.state === 'ready') {
      await this.database.clipJob.updateMany({
        where: { clipJobId: clip.clipJobId, state: { in: ['pending_dispatch', 'queued'] } },
        data: { state: 'ready', clipRef: receipt.clip_ref },
      });
      return this.signed(receipt.clip_ref);
    }

    await this.database.clipJob.updateMany({
      where: { clipJobId: clip.clipJobId, state: 'pending_dispatch' },
      data: { state: 'queued' },
    });
    return queued(clip.clipJobId);
  }

  /** SCRUM-117 clip status callback, applied inside the receipt transaction. */
  async applyStatus(status: ClipStatus, tx: Prisma.TransactionClient): Promise<void> {
    const clipJobId = status.clip_job_id.toLowerCase();
    const clip = await tx.clipJob.findUnique({ where: { clipJobId }, select: { state: true } });
    if (!clip) {
      throw new ShawafException(ErrorCode.JOB_NOT_FOUND, 'Clip job was not found');
    }

    if (status.state === 'ready') {
      await tx.clipJob.update({ where: { clipJobId }, data: { state: 'ready', clipRef: status.clip_ref } });
    } else if (clip.state !== 'ready') {
      // A late failure never discards a clip that is already stored.
      await tx.clipJob.update({ where: { clipJobId }, data: { state: 'failed', clipRef: null } });
    }
  }

  private async findClip(resultId: string): Promise<ClipJobRow> {
    const clip = await this.database.clipJob.findUnique({
      where: { resultId },
      select: { clipJobId: true, state: true, clipRef: true },
    });
    if (!clip) {
      throw new ShawafException(ErrorCode.RESULT_NOT_FOUND, 'Search result was not found');
    }
    return clip;
  }

  private async signed(clipRef: string): Promise<ClipResponse> {
    const expiresAt = new Date(Date.now() + CLIP_URL_EXPIRY_SECONDS * 1000).toISOString();
    const url = process.env.STORAGE_DRIVER === 'minio'
      ? await this.storage.signedGetUrl(clipRef, CLIP_URL_EXPIRY_SECONDS)
      : `${(process.env.PUBLIC_API_BASE_URL ?? 'http://localhost:4000').replace(/\/+$/, '')}/api/v1/fixtures/sample.mp4`;
    return { status: 200, body: { data: { url, expires_at: expiresAt } } };
  }
}

function queued(clipJobId: string): ClipResponse {
  return { status: 202, body: { data: { clip_job_id: clipJobId, state: 'queued' } } };
}
