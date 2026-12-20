import { AuthModule } from '../auth/auth.module';
import { InferenceClientModule } from '../inference-client/inference-client.module';
import { Module } from '@nestjs/common';
import { CamerasController } from './cameras.controller';
import { CamerasService } from './cameras.service';

@Module({
  imports: [AuthModule, InferenceClientModule],
  controllers: [CamerasController],
  providers: [CamerasService],
  exports: [CamerasService],
})
export class CamerasModule {}
