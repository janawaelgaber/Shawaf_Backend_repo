import { afterEach, describe, expect, it, vi } from 'vitest';
import { ShawafException } from '../common/errors/shawaf-exception';
import { PlaybackService } from './playback.service';

describe('PlaybackService', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.useRealTimers();
  });

  const scope = {
    organization_id: 'org-1',
    camera_ids: ['camera-1', 'camera-2'],
  };

  function setup(video: { cameraId: string; state: string } | null) {
    const database = {
      video: {
        findFirst: vi.fn().mockResolvedValue(video),
      },
    };

    const storage = {
      buildOriginalVideoKey: vi.fn().mockReturnValue(
        'videos/video-1/original.mp4',
      ),
      signedGetUrl: vi.fn().mockResolvedValue(
        'https://minio.example/videos/video-1/original.mp4?signature=test',
      ),
    };

    return {
      service: new PlaybackService(database as never, storage as never),
      database,
      storage,
    };
  }

  it('does not sign media without playback permission, even for an in-scope camera', async () => {
    const { service, storage } = setup({ cameraId: 'camera-1', state: 'ready' });
    await expect(service.createPlaybackUrl(scope, 'video-1', 'org_admin')).rejects.toMatchObject({ status: 403 });
    expect(storage.signedGetUrl).not.toHaveBeenCalled();
  });

  it('returns an expiring playback URL for a ready authorized video', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-03T12:00:00.000Z'));
    vi.stubEnv('STORAGE_DRIVER', 'minio');

    const { service, database, storage } = setup({
      cameraId: 'camera-1',
      state: 'ready',
    });

    await expect(
      service.createPlaybackUrl(scope, 'video-1', 'investigator'),
    ).resolves.toEqual({
      url: 'https://minio.example/videos/video-1/original.mp4?signature=test',
      expires_at: '2026-12-03T12:15:00.000Z',
    });

    expect(database.video.findFirst).toHaveBeenCalled();
    expect(storage.buildOriginalVideoKey).toHaveBeenCalledWith('video-1');
    expect(storage.signedGetUrl).toHaveBeenCalledWith(
      'videos/video-1/original.mp4',
      900,
    );
  });

  it('rejects videos that are not ready', async () => {
    const { service, storage } = setup({
      cameraId: 'camera-1',
      state: 'processing',
    });

    await expect(
      service.createPlaybackUrl(scope, 'video-1', 'investigator'),
    ).rejects.toMatchObject({
      response: { code: 'VIDEO_NOT_READY' },
    });

    expect(storage.signedGetUrl).not.toHaveBeenCalled();
  });

  it('returns 404 when the video is outside the organization', async () => {
    const { service, database, storage } = setup(null);

    await expect(
      service.createPlaybackUrl(scope, 'video-1', 'investigator'),
    ).rejects.toBeInstanceOf(ShawafException);

    expect(database.video.findFirst).toHaveBeenCalledWith({
      where: {
        id: 'video-1',
        camera: { organizationId: 'org-1' },
      },
      select: {
        cameraId: true,
        state: true,
      },
    });

    expect(storage.signedGetUrl).not.toHaveBeenCalled();
  });

  it('returns 404 when the camera is outside the authorized scope', async () => {
    const { service, storage } = setup({
      cameraId: 'camera-3',
      state: 'ready',
    });

    await expect(
      service.createPlaybackUrl(scope, 'video-1', 'investigator'),
    ).rejects.toMatchObject({
      response: { code: 'CAMERA_NOT_FOUND' },
    });

    expect(storage.signedGetUrl).not.toHaveBeenCalled();
  });

  it('uses the local fixture URL when storage is local', async () => {
    vi.stubEnv('STORAGE_DRIVER', 'local');
    vi.stubEnv('PUBLIC_API_BASE_URL', 'http://localhost:4000');

    const { service, storage } = setup({
      cameraId: 'camera-1',
      state: 'ready',
    });

    const result = await service.createPlaybackUrl(scope, 'video-1', 'investigator');

    expect(result.url).toBe(
      'http://localhost:4000/api/v1/fixtures/sample.mp4',
    );
    expect(result.expires_at).toBeTruthy();
    expect(storage.signedGetUrl).not.toHaveBeenCalled();
  });
});
