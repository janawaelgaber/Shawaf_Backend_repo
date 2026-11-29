import { Injectable } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import { randomUUID } from 'node:crypto';
import type { CameraScope } from '../common/auth/camera-scope';
import type { LiveEventCallback } from '../inference-client/generated/live-event';
import { CallbackDatabase } from '../internal-callbacks/callback-database';
import { LiveEventCallbacks } from './live-event-callbacks';

const NEW_ALERT = 'new';

@Injectable()
export class AlertsService implements LiveEventCallbacks {
  constructor(private readonly database: CallbackDatabase) {}

  async recordLiveEvent(event: LiveEventCallback, tx: Prisma.TransactionClient): Promise<void> {
    await tx.alert.createMany({
      data: {
        alertId: randomUUID(),
        cameraId: event.camera_id,
        organizationId: event.organization_id,
        label: event.label,
        externalEventId: event.external_event_id,
        openedAt: new Date(event.sent_at),
        status: NEW_ALERT,
      },
      skipDuplicates: true,
    });
  }

  async listNew(scope: CameraScope) {
    const alerts = await this.database.alert.findMany({
      where: {
        organizationId: scope.organization_id,
        cameraId: { in: scope.camera_ids },
        status: NEW_ALERT,
      },
      orderBy: [{ openedAt: 'desc' }, { alertId: 'asc' }],
    });

    return {
      data: {
        items: alerts.map((alert) => ({
          alert_id: alert.alertId,
          camera_id: alert.cameraId,
          organization_id: alert.organizationId,
          label: alert.label,
          external_event_id: alert.externalEventId,
          opened_at: alert.openedAt.toISOString(),
          status: NEW_ALERT,
        })),
      },
    };
  }
}
