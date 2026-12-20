import { AuthModule } from '../auth/auth.module';
import { Module } from '@nestjs/common';
import { CallbackDatabaseModule } from '../internal-callbacks/callback-database.module';
import { AlertsController } from './alerts.controller';
import { AlertsService } from './alerts.service';
import { LiveEventCallbacks } from './live-event-callbacks';

@Module({
  imports: [AuthModule, CallbackDatabaseModule],
  controllers: [AlertsController],
  providers: [AlertsService, { provide: LiveEventCallbacks, useExisting: AlertsService }],
  exports: [LiveEventCallbacks],
})
export class AlertsModule {}
