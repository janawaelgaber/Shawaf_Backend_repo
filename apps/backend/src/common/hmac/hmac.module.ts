import { Module } from '@nestjs/common';
import { InferenceSignatureGuard } from './inference-signature.guard';

@Module({
  providers: [InferenceSignatureGuard],
  exports: [InferenceSignatureGuard],
})
export class HmacModule {}
