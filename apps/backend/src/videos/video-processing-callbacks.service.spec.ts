import { Prisma } from '@prisma/client';
import { describe, expect, it, vi } from 'vitest';
import type {
  CompletedCallback,
  FailedCallback,
  ProgressCallback,
} from '../inference-client/generated/callbacks';
import { VideoProcessingCallbacks } from './video-processing-callbacks.service';

describe('VideoProcessingCallbacks', () => {
  function setup(videoId: string | null = 'video-1', updateCount = 1) {
    const tx = {
      upload: {
        findUnique: vi.fn().mockResolvedValue(
          videoId ? { videoId } : null,
        ),
      },
      video: {
        findUnique: vi.fn().mockResolvedValue(null),
        updateMany: vi.fn().mockResolvedValue({ count: updateCount }),
      },
    };

    return {
      service: new VideoProcessingCallbacks(),
      tx,
    };
  }

  it('marks a video ready and stores all probe metadata', async () => {
    const { service, tx } = setup();

    const callback = {
      job_id: 'JOB-1',
      media_info: {
        duration_ms: 12000,
        width: 1920,
        height: 1080,
        fps: 30,
        codec: 'h264',
      },
    } as CompletedCallback;

    await expect(
      service.markCompleted(callback, tx as never),
    ).resolves.toBe(true);

    expect(tx.upload.findUnique).toHaveBeenCalledWith({
      where: { jobId: 'job-1' },
      select: { videoId: true },
    });

    expect(tx.video.updateMany).toHaveBeenCalledWith({
      where: { id: 'video-1' },
      data: {
        state: 'ready',
        mediaInfo: {
          duration_ms: 12000,
          width: 1920,
          height: 1080,
          fps: 30,
          codec: 'h264',
        },
        stage: null,
      },
    });
  });

  it('marks a video failed and clears its media metadata', async () => {
    const { service, tx } = setup();

    const callback = {
      job_id: 'job-1',
      failed_stage: 'probe',
      error: 'Invalid video',
    } as FailedCallback;

    await expect(
      service.markFailed(callback, tx as never),
    ).resolves.toBe(true);

    expect(tx.video.updateMany).toHaveBeenCalledWith({
      where: { id: 'video-1' },
      data: {
        state: 'failed',
        mediaInfo: Prisma.DbNull,
        stage: 'probe',
      },
    });
  });

  it('updates progress state and stage', async () => {
    const { service, tx } = setup();

    const callback = {
      job_id: 'job-1',
      stage: 'index',
    } as ProgressCallback;

    await expect(
      service.applyProgress(callback, tx as never),
    ).resolves.toBe(true);

    expect(tx.video.updateMany).toHaveBeenCalledWith({
      where: {
        id: 'video-1',
        state: { in: ['pending_dispatch', 'queued', 'running'] },
      },
      data: {
        state: 'running',
        stage: 'index',
      },
    });
  });

  it('returns false when the processing job is unknown', async () => {
    const { service, tx } = setup(null);

    const callback = {
      job_id: 'unknown-job',
      stage: 'probe',
    } as ProgressCallback;

    await expect(
      service.applyProgress(callback, tx as never),
    ).resolves.toBe(false);

    expect(tx.video.updateMany).not.toHaveBeenCalled();
  });

  it('acknowledges superseded progress without overwriting a terminal state', async () => {
    const { service, tx } = setup('video-1', 0);
    tx.video.findUnique.mockResolvedValue({ id: 'video-1' });
    const event = { job_id: 'job-1', stage: 'probe' } as ProgressCallback;
    await expect(service.applyProgress(event, tx as never)).resolves.toBe(true);
    expect(tx.video.updateMany.mock.calls[0][0].where).toMatchObject({
      state: { in: ['pending_dispatch', 'queued', 'running'] },
      OR: [{ stage: null }, { stage: 'probe' }],
    });
  });

  it('returns false when the video update affects no rows', async () => {
    const { service, tx } = setup('video-1', 0);

    const callback = {
      job_id: 'job-1',
      stage: 'probe',
    } as ProgressCallback;

    await expect(
      service.applyProgress(callback, tx as never),
    ).resolves.toBe(false);
  });
});
