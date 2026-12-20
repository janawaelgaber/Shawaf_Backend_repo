import { Injectable } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import { randomUUID } from 'node:crypto';
import type { CameraScope } from '../common/auth/camera-scope';
import { InferenceClient } from '../inference-client/inference.client';
import { CallbackDatabase } from '../internal-callbacks/callback-database';
import { SearchScopeService } from '../videos/search-scope.service';

export interface SearchRequest {
  queryText: string;
  videoIds: string[] | null;
  cameraIds: string[] | null;
  limit: number;
}

const MAX_DATABASE_INT = 2_147_483_647;
const DEFAULT_PLAYBACK_PAD_MS = 2000;
const configuredPadMs = Number(process.env.PLAYBACK_PAD_MS ?? DEFAULT_PLAYBACK_PAD_MS);
const PLAYBACK_PAD_MS = Number.isSafeInteger(configuredPadMs) && configuredPadMs >= 0 &&
  configuredPadMs <= MAX_DATABASE_INT ? configuredPadMs : DEFAULT_PLAYBACK_PAD_MS;

function durationMs(info: Prisma.JsonValue): number | undefined {
  if (info === null || typeof info !== 'object' || Array.isArray(info)) {
    return undefined;
  }
  const duration = info.duration_ms;
  if (typeof duration === 'number' && Number.isInteger(duration) && duration > 0 && duration <= MAX_DATABASE_INT) {
    return duration;
  }
  return undefined;
}

@Injectable()
export class SearchService {
  constructor(
    private readonly database: CallbackDatabase,
    private readonly scopeResolver: SearchScopeService,
    private readonly inference: InferenceClient,
  ) {}

  async run(scope: CameraScope, request: SearchRequest, requestId?: string) {
    const { authorized_video_ids } = await this.scopeResolver.resolveSearchScope(scope, request.videoIds, request.cameraIds);
    const searchId = randomUUID();
    const createdAt = new Date();
    const hits = authorized_video_ids.length === 0 ? [] : await this.inference.search({
      search_id: searchId,
      organization_id: scope.organization_id,
      query_text: request.queryText,
      authorized_video_ids,
      identity_reference: null,
      include_tentative: true,
      limit: request.limit,
    }, requestId);
    const videos = hits.length === 0 ? [] : await this.database.video.findMany({
      where: {
        id: { in: authorized_video_ids },
        state: 'ready',
        cameraId: { in: request.cameraIds ?? scope.camera_ids },
        camera: { organizationId: scope.organization_id },
      },
      select: { id: true, mediaInfo: true },
    });
    const durations = new Map(videos.map((video) => [video.id, durationMs(video.mediaInfo)]));

    const results: Prisma.SearchResultCreateManySearchInput[] = [];
    for (const hit of hits) {
      if (typeof hit?.video_id !== 'string') {
        continue;
      }
      const videoId = hit.video_id.toLowerCase();
      const duration = durations.get(videoId);
      const start = hit.match_start_ms;
      const end = hit.match_end_ms;
      if (
        duration === undefined ||
        !Number.isInteger(start) || start < 0 || start >= duration ||
        !Number.isInteger(end) || end <= start || end > MAX_DATABASE_INT
      ) {
        continue;
      }
      results.push({
        resultId: randomUUID(),
        videoId,
        matchStartMs: start,
        matchEndMs: end,
        playbackStartMs: Math.max(0, start - PLAYBACK_PAD_MS),
        playbackEndMs: Math.min(duration, end + PLAYBACK_PAD_MS),
        rank: results.length + 1,
      });
      if (results.length === request.limit) {
        break;
      }
    }

    await this.database.searchQuery.create({
      data: {
        searchId,
        organizationId: scope.organization_id,
        queryText: request.queryText,
        createdAt,
        ...(results.length === 0 ? {} : { results: { createMany: { data: results } } }),
      },
      select: { searchId: true },
    });

    return {
      data: {
        search_id: searchId,
        results: results.map((row) => ({
          result_id: row.resultId,
          video_id: row.videoId,
          match_start_ms: row.matchStartMs,
          match_end_ms: row.matchEndMs,
          playback_start_ms: row.playbackStartMs,
          playback_end_ms: row.playbackEndMs,
          rank: row.rank,
        })),
      },
    };
  }
}
