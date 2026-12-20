import { Injectable, NotFoundException } from '@nestjs/common';
import { Prisma } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { ShawafException, ErrorCode } from '../common/errors/shawaf-exception';
import {
  StreamMode,
  UpsertStreamDto,
  UpsertDetectionRulesDto,
} from './dto/stream.dto';

@Injectable()
export class CamerasService {
  constructor(private readonly prisma: PrismaService) {}

  async createSite(organizationId: string, dto: { name: string }) {
    const site = await this.prisma.site.create({
      data: { organizationId, name: dto.name },
      select: { id: true, organizationId: true, name: true },
    });

    return {
      id: site.id,
      organization_id: site.organizationId,
      name: site.name,
    };
  }

  async createCamera(
    organizationId: string,
    dto: { site_id: string; display_name: string },
  ) {
    const site = await this.prisma.site.findFirst({
      where: { id: dto.site_id, organizationId },
      select: { id: true },
    });

    if (!site) throw new NotFoundException('Site not found');

    const camera = await this.prisma.camera.create({
      data: {
        organizationId,
        siteId: dto.site_id,
        displayName: dto.display_name,
      },
      select: {
        id: true,
        organizationId: true,
        siteId: true,
        displayName: true,
      },
    });

    return this.cameraResponse(camera);
  }

  async listCameras(organizationId: string) {
    const cameras = await this.prisma.camera.findMany({
      where: { organizationId },
      select: {
        id: true,
        organizationId: true,
        siteId: true,
        displayName: true,
      },
      orderBy: { displayName: 'asc' },
    });

    return cameras.map((camera) => this.cameraResponse(camera));
  }

  async getCamera(organizationId: string, cameraId: string) {
    const camera = await this.prisma.camera.findFirst({
      where: { id: cameraId, organizationId },
      select: {
        id: true,
        organizationId: true,
        siteId: true,
        displayName: true,
      },
    });

    if (!camera) throw new NotFoundException('Camera not found');
    return this.cameraResponse(camera);
  }

  private cameraResponse(camera: {
    id: string;
    organizationId: string;
    siteId: string;
    displayName: string;
  }) {
    return {
      id: camera.id,
      organization_id: camera.organizationId,
      site_id: camera.siteId,
      display_name: camera.displayName,
    };
  }

  private async ensureCamera(organizationId: string, cameraId: string) {
    const camera = await this.prisma.camera.findFirst({
      where: { id: cameraId, organizationId },
      select: { id: true },
    });

    if (!camera) throw new NotFoundException('Camera not found');
  }

  // ---------------------------------------------------------------------------
  // SCRUM-119. The stream object below is exactly what Omar's SCRUM-86 reads and
  // what Labib's PUT /internal/v1/live-streams/{cameraId} forwards. No frames go
  // on Redis here and no ingress program is started; the browser live view is Phase 2.
  // ---------------------------------------------------------------------------

  private streamResponse(stream: StreamRow): LiveStream {
    return {
      camera_id: stream.cameraId,
      mode: stream.mode as StreamMode,
      rtsp_url: stream.rtspUrl,
      config_version: stream.configVersion,
      monitoring: stream.monitoring as 'on' | 'off',
      rules: toRules(stream.rules),
    };
  }

  /**
   * Rules and monitoring may be saved before PUT /stream: the row is created with
   * rtsp_url null (the SCRUM-86 fixture case). Concurrent creates are safe: skipDuplicates.
   */
  private async ensureStream(cameraId: string): Promise<void> {
    await this.prisma.cameraStream.createMany({
      data: { cameraId, mode: 'rtsp_pull', rtspUrl: null },
      skipDuplicates: true,
    });
  }

  async upsertStream(
    organizationId: string,
    cameraId: string,
    dto: UpsertStreamDto,
  ): Promise<LiveStream> {
    const rtspUrl = dto.rtsp_url ?? null;

    if (dto.mode === 'push' && rtspUrl !== null) {
      throw new ShawafException(
        ErrorCode.VALIDATION_FAILED,
        'rtsp_url must be null when mode is push',
      );
    }

    if (
      rtspUrl !== null &&
      !rtspUrl.startsWith('rtsp://') &&
      !rtspUrl.startsWith('rtsps://')
    ) {
      throw new ShawafException(
        ErrorCode.VALIDATION_FAILED,
        'rtsp_url must use rtsp:// or rtsps://',
      );
    }

    await this.ensureCamera(organizationId, cameraId);
    await this.ensureStream(cameraId);

    const stream = await this.prisma.cameraStream.update({
      where: { cameraId },
      data: {
        mode: dto.mode,
        rtspUrl,
        configVersion: { increment: 1 },
      },
    });

    return this.streamResponse(stream);
  }

  async upsertDetectionRules(
    organizationId: string,
    cameraId: string,
    dto: UpsertDetectionRulesDto,
  ): Promise<LiveStream> {
    const seen = new Set<string>();
    const rules: DetectionRule[] = dto.rules.map((rule) => {
      if (!isLiveLabel(rule.label)) {
        throw new ShawafException(
          ErrorCode.LIVE_EVENT_LABEL_UNKNOWN,
          `Unknown live event label: ${rule.label}`,
        );
      }
      if (seen.has(rule.label)) {
        throw new ShawafException(
          ErrorCode.VALIDATION_FAILED,
          `Duplicate detection rule label: ${rule.label}`,
        );
      }
      seen.add(rule.label);
      // Exactly the four SCRUM-86 fields, nothing else is stored.
      return {
        label: rule.label,
        min_score: rule.min_score,
        min_duration_ms: rule.min_duration_ms,
        cooldown_s: rule.cooldown_s,
      };
    });

    await this.ensureCamera(organizationId, cameraId);
    await this.ensureStream(cameraId);

    const stream = await this.prisma.cameraStream.update({
      where: { cameraId },
      data: {
        rules: rules as unknown as Prisma.InputJsonValue,
        configVersion: { increment: 1 },
      },
    });

    return this.streamResponse(stream);
  }

  /**
   * Idempotent: start twice stays on, keeps one row, and does not bump config_version.
   * A real on/off change bumps config_version so a stale sync to inference cannot undo it.
   */
  async setMonitoring(
    organizationId: string,
    cameraId: string,
    monitoring: 'on' | 'off',
  ): Promise<LiveStream> {
    await this.ensureCamera(organizationId, cameraId);
    await this.ensureStream(cameraId);

    await this.prisma.cameraStream.updateMany({
      where: { cameraId, monitoring: { not: monitoring } },
      data: { monitoring, configVersion: { increment: 1 } },
    });

    const stream = await this.prisma.cameraStream.findUniqueOrThrow({
      where: { cameraId },
    });

    return this.streamResponse(stream);
  }
}

export const LIVE_LABELS = ['fight', 'fall', 'running', 'crowd_formation', 'fire'] as const;
export type LiveLabel = (typeof LIVE_LABELS)[number];

export interface DetectionRule {
  label: LiveLabel;
  min_score: number;
  min_duration_ms: number;
  cooldown_s: number;
}

/** SCRUM-119 output, read by SCRUM-86 and contracts LiveStream. */
export interface LiveStream {
  camera_id: string;
  mode: StreamMode;
  rtsp_url: string | null;
  config_version: number;
  monitoring: 'on' | 'off';
  rules: DetectionRule[];
}

interface StreamRow {
  cameraId: string;
  mode: string;
  rtspUrl: string | null;
  configVersion: number;
  monitoring: string;
  rules: Prisma.JsonValue;
}

function isLiveLabel(label: string): label is LiveLabel {
  return (LIVE_LABELS as readonly string[]).includes(label);
}

function toRules(value: Prisma.JsonValue): DetectionRule[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const rule = item as Partial<Record<keyof DetectionRule, unknown>> | null;
    if (!rule || typeof rule.label !== 'string' || !isLiveLabel(rule.label)) return [];
    return [{
      label: rule.label,
      min_score: Number(rule.min_score),
      min_duration_ms: Number(rule.min_duration_ms),
      cooldown_s: Number(rule.cooldown_s),
    }];
  });
}
