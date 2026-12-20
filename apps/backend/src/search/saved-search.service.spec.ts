import { NotFoundException, UnauthorizedException } from '@nestjs/common';
import type { Request } from 'express';
import type { CallbackDatabase } from '../internal-callbacks/callback-database';
import { SavedSearchController } from './saved-search.controller';
import { SavedSearchService } from './saved-search.service';

const organizationId = '11111111-1111-4111-8111-111111111111';
const searchId = '22222222-2222-4222-8222-222222222222';
const resultId = '33333333-3333-4333-8333-333333333333';
const videoId = '44444444-4444-4444-8444-444444444444';

describe('SCRUM-77 saved searches', () => {
  const search = { searchId, queryText: 'red shirt', createdAt: new Date('2026-11-03T10:00:00Z') };
  const result = {
    resultId, videoId, matchStartMs: 25000, matchEndMs: 30000,
    playbackStartMs: 23000, playbackEndMs: 32000, rank: 1,
    score: .8, searchId,
  };
  const findManyQueries = jest.fn();
  const findQuery = jest.fn();
  const findResults = jest.fn();
  const createQuery = jest.fn();
  const createResult = jest.fn();
  const db = {
    searchQuery: { findMany: findManyQueries, findFirst: findQuery, create: createQuery },
    searchResult: { findMany: findResults, create: createResult },
  } as unknown as CallbackDatabase;
  const service = new SavedSearchService(db);
  const controller = new SavedSearchController(service);

  beforeEach(() => {
    jest.clearAllMocks();
    findManyQueries.mockResolvedValue([search]);
    findQuery.mockResolvedValue(search);
    findResults.mockResolvedValue([result]);
  });

  it('lists only organization searches', async () => {
    expect(await service.list(organizationId)).toEqual({ data: { items: [
      { search_id: searchId, query_text: 'red shirt', created_at: search.createdAt.toISOString() },
    ] } });
    expect(findManyQueries).toHaveBeenCalledWith(expect.objectContaining({ where: { organizationId } }));
  });

  it('opens saved results without score, search_id, inserts or new inference calls', async () => {
    expect(await service.get(organizationId, searchId, [])).toEqual({
      data: { search_id: searchId, query_text: 'red shirt', results: [{
        result_id: resultId, video_id: videoId, match_start_ms: 25000, match_end_ms: 30000,
        playback_start_ms: 23000, playback_end_ms: 32000, rank: 1,
      }] },
    });
    expect(findQuery).toHaveBeenCalledWith(expect.objectContaining({ where: { organizationId, searchId } }));
    expect(findResults).toHaveBeenCalledWith(expect.objectContaining({ where: { searchId, video: { cameraId: { in: [] }, camera: { organizationId } } } }));
    expect(createQuery).not.toHaveBeenCalled();
    expect(createResult).not.toHaveBeenCalled();
  });

  it('rejects unknown or foreign searches before returning results', async () => {
    findQuery.mockResolvedValue(null);
    await expect(service.get(organizationId, searchId, [])).rejects.toBeInstanceOf(NotFoundException);
    expect(findResults).not.toHaveBeenCalled();
  });

  it('supports a saved search with no moments', async () => {
    findResults.mockResolvedValue([]);
    expect((await service.get(organizationId, searchId, [])).data.results).toEqual([]);
  });

  it('rejects missing session and invalid search id', () => {
    expect(() => controller.list({} as Request)).toThrow(UnauthorizedException);
    const request = { cameraScope: { organization_id: organizationId, camera_ids: [] } } as unknown as Request & { cameraScope: { organization_id: string; camera_ids: string[] } };
    expect(() => controller.get(request, 'invalid')).toThrow(NotFoundException);
  });
});
