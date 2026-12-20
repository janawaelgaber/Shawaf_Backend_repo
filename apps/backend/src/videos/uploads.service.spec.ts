import { ConflictException, ServiceUnavailableException } from '@nestjs/common';
import { describe, expect, it, vi } from 'vitest';
import { UploadsService } from './uploads.service';

describe('UploadsService.seal', () => {
  const requestedAt = new Date('2026-12-03T10:00:00.000Z');

  const makeUpload = () => ({
    id: 'upload-1',
    organizationId: 'org-1',
    cameraId: 'camera-1',
    videoId: 'video-1',
    expectedSizeBytes: BigInt(100),
    jobId: null as string | null,
    sealIdempotencyKey: null as string | null,
    requestedAt: null as Date | null,
    video: {
      id: 'video-1',
      mediaRef: 'videos/video-1/original.mp4',
      contentType: 'video/mp4',
      sizeBytes: BigInt(100),
      recordedStartUtc: null,
      state: 'pending_dispatch',
    },
    camera: {
      id: 'camera-1',
      organizationId: 'org-1',
    },
  });

  function setup(dispatch = vi.fn().mockResolvedValue({
    job_id: 'job-1',
    video_id: 'video-1',
    state: 'pending_dispatch' as const,
  })) {
    const upload = makeUpload();

    const prisma = {
      upload: {
        findFirst: vi.fn().mockImplementation(async () => ({ ...upload })),
        updateMany: vi.fn().mockImplementation(async ({ data }) => {
          Object.assign(upload, data);
          return { count: 1 };
        }),
      },
    };

    const processing = { dispatch };
    const storage = {
      headObject: vi.fn().mockResolvedValue({
        key: 'videos/video-1/original.mp4',
        size: 100,
        contentType: 'video/mp4',
      }),
    };

    const service = new UploadsService(
      prisma as never,
      storage as never,
      processing as never,
    );

    return { service, prisma, processing, upload, storage };
  }

  it('reuses the same job ID for repeated requests with the same key', async () => {
    const { service, processing, upload } = setup();

    await service.seal('org-1', 'upload-1', 'key-123');
    const firstJobId = upload.jobId;
    upload.video.state = 'queued';

    await service.seal('org-1', 'upload-1', 'key-123');

    expect(firstJobId).toBeTruthy();
    expect(upload.jobId).toBe(firstJobId);
    expect(processing.dispatch).toHaveBeenCalledTimes(1);
    expect(processing.dispatch.mock.calls[0][0].job_id).toBe(firstJobId);
  });

  it.each(['running', 'ready', 'failed'])('does not dispatch again after %s', async state => {
    const { service, processing, upload } = setup();
    await service.seal('org-1', 'upload-1', 'key-123');
    upload.video.state = state;
    expect((await service.seal('org-1', 'upload-1', 'key-123')).data.job_id).toBe(upload.jobId);
    expect(processing.dispatch).toHaveBeenCalledTimes(1);
  });

  it('rejects a different idempotency key', async () => {
    const { service } = setup();

    await service.seal('org-1', 'upload-1', 'key-123');

    await expect(
      service.seal('org-1', 'upload-1', 'different-key'),
    ).rejects.toMatchObject({ response: expect.objectContaining({
      code: 'JOB_CONFLICT',
    }) });
  });

  it('returns INFERENCE_UNAVAILABLE when inference returns 503', async () => {
    const dispatch = vi.fn().mockRejectedValue(
      new ServiceUnavailableException('Pipeline unavailable'),
    );
    const { service } = setup(dispatch);

    await expect(
      service.seal('org-1', 'upload-1', 'key-123'),
    ).rejects.toMatchObject({ response: expect.objectContaining({
      code: 'INFERENCE_UNAVAILABLE',
    }) });
  });

  it('rejects when stored object size differs from expected size', async () => {
    const { service, storage } = setup();

    storage.headObject.mockResolvedValue({
      key: 'videos/video-1/original.mp4',
      size: 99,
      contentType: 'video/mp4',
    });

    await expect(
      service.seal('org-1', 'upload-1', 'key-123'),
    ).rejects.toMatchObject({ status: 400 });
  });

  it('rejects when stored object content type is not a video', async () => {
    const { service, storage } = setup();

    storage.headObject.mockResolvedValue({
      key: 'videos/video-1/original.mp4',
      size: 100,
      contentType: 'application/pdf',
    });

    await expect(
      service.seal('org-1', 'upload-1', 'key-123'),
    ).rejects.toMatchObject({ status: 400 });
  });

  it('rejects when stored video content type differs from uploaded content type', async () => {
    const { service, storage } = setup();

    storage.headObject.mockResolvedValue({
      key: 'videos/video-1/original.mp4',
      size: 100,
      contentType: 'video/webm',
    });

    await expect(
      service.seal('org-1', 'upload-1', 'key-123'),
    ).rejects.toMatchObject({ status: 400 });
  });
  it('returns 404 when the upload does not belong to the organization', async () => {
    const { service, prisma } = setup();
    prisma.upload.findFirst.mockResolvedValue(null);

    await expect(
      service.seal('other-org', 'upload-1', 'key-123'),
    ).rejects.toMatchObject({ status: 404 });
  });
});
