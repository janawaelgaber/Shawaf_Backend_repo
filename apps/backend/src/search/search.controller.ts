import { ScopedRoute } from '../common/auth/scoped-route';
import { Body, Controller, HttpCode, HttpStatus, Post, Req, UnauthorizedException } from '@nestjs/common';
import type { Request } from 'express';
import type { CameraScope } from '../common/auth/camera-scope';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { SearchService } from './search.service';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DEFAULT_SEARCH_LIMIT = 10;

interface SearchBody {
  query_text?: unknown;
  video_ids?: unknown;
  camera_ids?: unknown;
  identity_reference?: unknown;
  limit?: unknown;
}

function parseIdFilter(value: unknown, name: string): string[] | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (!Array.isArray(value) || value.some((id) => typeof id !== 'string' || !UUID.test(id))) {
    throw new ShawafException(ErrorCode.VALIDATION_FAILED, `${name} must contain UUIDs`);
  }
  return value.map((id: string) => id.toLowerCase());
}

@ScopedRoute('search.run')
@Controller('search')
export class SearchController {
  constructor(private readonly search: SearchService) {}

  @Post()
  @HttpCode(HttpStatus.OK)
  run(@Req() request: Request & { cameraScope?: CameraScope }, @Body() body?: SearchBody) {
    const { cameraScope } = request;
    if (!cameraScope) {
      throw new UnauthorizedException();
    }

    const queryText = body?.query_text;
    const limit = body?.limit === undefined ? DEFAULT_SEARCH_LIMIT : body.limit;
    if (
      typeof queryText !== 'string' || !queryText.trim() || queryText.length > 500 ||
      body?.identity_reference !== null ||
      typeof limit !== 'number' || !Number.isSafeInteger(limit) || limit < 1
    ) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invalid search request');
    }

    return this.search.run(cameraScope, {
      queryText,
      videoIds: parseIdFilter(body.video_ids, 'video_ids'),
      cameraIds: parseIdFilter(body.camera_ids, 'camera_ids'),
      limit,
    }, request.res?.locals.requestId);
  }
}
