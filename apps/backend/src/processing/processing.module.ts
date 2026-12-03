import { Module } from '@nestjs/common';
import { InferenceClientModule } from '../inference-client/inference-client.module';
import { ProcessingService } from './processing.service';

@Module({
  imports: [InferenceClientModule],
  providers: [ProcessingService],
  exports: [ProcessingService],
})
export class ProcessingModule {}
