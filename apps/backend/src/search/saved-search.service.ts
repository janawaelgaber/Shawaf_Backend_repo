import { Injectable, NotFoundException } from '@nestjs/common';
import { CallbackDatabase } from '../internal-callbacks/callback-database';

/** SCRUM-77: read-only saved-search access, with organization isolation. */
@Injectable()
export class SavedSearchService {
  constructor(private readonly database: CallbackDatabase) {}

  async list(organizationId: string) {
    const searches = await this.database.searchQuery.findMany({
      where: { organizationId },
      select: { searchId: true, queryText: true, createdAt: true },
      orderBy: [{ createdAt: 'desc' }, { searchId: 'asc' }],
    });
    return {
      data: {
        items: searches.map((row) => ({
          search_id: row.searchId,
          query_text: row.queryText,
          created_at: row.createdAt.toISOString(),
        })),
      },
    };
  }

  async get(organizationId: string, searchId: string, cameraIds: string[]) {
    // Verify ownership before loading any results. search_results has no organization_id.
    const query = await this.database.searchQuery.findFirst({
      where: { searchId, organizationId },
      select: { searchId: true, queryText: true },
    });
    if (!query) {
      throw new NotFoundException('Search not found');
    }
    const rows = await this.database.searchResult.findMany({
      where: { searchId: query.searchId, video: { cameraId: { in: cameraIds }, camera: { organizationId } } },
      select: {
        resultId: true, videoId: true, matchStartMs: true, matchEndMs: true,
        playbackStartMs: true, playbackEndMs: true, rank: true,
      },
      orderBy: [{ rank: 'asc' }, { resultId: 'asc' }],
    });
    return {
      data: {
        search_id: query.searchId,
        query_text: query.queryText,
        results: rows.map((row) => ({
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
