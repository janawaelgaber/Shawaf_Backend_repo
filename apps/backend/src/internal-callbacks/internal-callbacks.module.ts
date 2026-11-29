import { Module } from '@nestjs/common';
import { HmacModule } from '../common/hmac/hmac.module';

/**
 * SCRUM-117 and SCRUM-133 controllers must apply @UseGuards(InferenceSignatureGuard).
 * Each callback returns { data: { accepted, duplicate } }.
 */
@Module({ imports: [HmacModule] })
export class InternalCallbacksModule {}
