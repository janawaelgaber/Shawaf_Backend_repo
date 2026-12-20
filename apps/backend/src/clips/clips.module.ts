import { AuthModule } from '../auth/auth.module';
import { Module } from '@nestjs/common';
import { InferenceClientModule } from '../inference-client/inference-client.module';
import { CallbackDatabaseModule } from '../internal-callbacks/callback-database.module';
import { StorageModule } from '../storage/storage.module';
import { ClipCallbacks } from './clip-callbacks';
import { ClipsController } from './clips.controller';
import { ClipsService } from './clips.service';

/** Rokayya. SCRUM-82. She does not read PLAYBACK_PAD_MS. No processing_run_id on the clip request. */
@Module({
  imports: [AuthModule, InferenceClientModule, StorageModule, CallbackDatabaseModule],
  controllers: [ClipsController],
  providers: [ClipsService, { provide: ClipCallbacks, useExisting: ClipsService }],
  exports: [ClipCallbacks],
})
export class ClipsModule {}
