import { AuthModule } from '../auth/auth.module';
import { Module } from '@nestjs/common';
import { CallbackDatabaseModule } from '../internal-callbacks/callback-database.module';
import { ProcessingModule } from '../processing/processing.module';
import { StorageModule } from '../storage/storage.module';
import { UploadsController } from './uploads.controller';
import { UploadsService } from './uploads.service';
import { ProcessingCallbacks } from './processing-callbacks';
import { VideoProcessingCallbacks } from './video-processing-callbacks.service';
import { SearchScopeService } from './search-scope.service';
import { PlaybackController, PlaybackFixtureController } from './playback.controller';
import { PlaybackService } from './playback.service';

@Module({
  imports: [AuthModule, ProcessingModule, StorageModule, CallbackDatabaseModule],
  controllers: [UploadsController, PlaybackController, PlaybackFixtureController],
  providers: [
    UploadsService,
    VideoProcessingCallbacks,
    SearchScopeService,
    PlaybackService,
    { provide: ProcessingCallbacks, useExisting: VideoProcessingCallbacks },
  ],
  exports: [UploadsService, ProcessingCallbacks, SearchScopeService],
})
export class VideosModule {}
