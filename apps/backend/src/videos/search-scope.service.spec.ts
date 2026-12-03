import { describe, expect, it, vi } from 'vitest';
import { ShawafException } from '../common/errors/shawaf-exception';
import { SearchScopeService } from './search-scope.service';

describe('SearchScopeService.resolveSearchScope', () => {
  const scope = {
    organization_id: 'org-1',
    camera_ids: ['camera-1', 'camera-2'],
  };

  function setup(videos = [{ id: 'video-1' }, { id: 'video-2' }]) {
    const database = {
      video: {
        findMany: vi.fn().mockResolvedValue(videos),
      },
    };

    return {
      service: new SearchScopeService(database as never),
      database,
    };
  }

  it('returns authorized ready videos for the organization cameras', async () => {
    const { service, database } = setup();

    await expect(
      service.resolveSearchScope(scope, null, null),
    ).resolves.toEqual({
      authorized_video_ids: ['video-1', 'video-2'],
    });

    expect(database.video.findMany).toHaveBeenCalledWith({
      where: {
        state: 'ready',
        camera: { organizationId: 'org-1' },
        cameraId: { in: ['camera-1', 'camera-2'] },
      },
      select: { id: true },
      orderBy: { id: 'asc' },
    });
  });

  it('intersects requested video IDs with the authorized scope', async () => {
    const { service, database } = setup([{ id: 'video-1' }]);

    await service.resolveSearchScope(
      scope,
      ['VIDEO-1', 'VIDEO-2'],
      ['CAMERA-1'],
    );

    expect(database.video.findMany).toHaveBeenCalledWith({
      where: {
        state: 'ready',
        camera: { organizationId: 'org-1' },
        cameraId: { in: ['camera-1'] },
        id: { in: ['video-1', 'video-2'] },
      },
      select: { id: true },
      orderBy: { id: 'asc' },
    });
  });

  it('rejects a requested camera outside the authorized scope', async () => {
    const { service, database } = setup();

    await expect(
      service.resolveSearchScope(scope, null, ['camera-3']),
    ).rejects.toBeInstanceOf(ShawafException);

    expect(database.video.findMany).not.toHaveBeenCalled();
  });

  it('returns an empty list when no ready videos match', async () => {
    const { service } = setup([]);

    await expect(
      service.resolveSearchScope(scope, null, null),
    ).resolves.toEqual({
      authorized_video_ids: [],
    });
  });
});
