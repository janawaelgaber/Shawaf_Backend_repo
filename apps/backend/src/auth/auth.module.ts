import { Module } from '@nestjs/common';
import { JwtModule } from '@nestjs/jwt';
import { AccessTokenGuard } from './access-token.guard';
import { AUTH_REPOSITORY, SeedAuthRepository } from './auth.repository';
import { AuthController } from './auth.controller';
import { AuthService } from './auth.service';
import { LoginRateLimiter } from './login-rate-limiter';
import { RefreshSessionStore } from './refresh-session.store';

/** Jana. SCRUM-24 and SCRUM-121. Login, refresh, logout, and me. */
@Module({
  imports: [JwtModule.register({})],
  controllers: [AuthController],
  providers: [
    AuthService,
    RefreshSessionStore,
    LoginRateLimiter,
    AccessTokenGuard,
    { provide: AUTH_REPOSITORY, useClass: SeedAuthRepository },
  ],
  exports: [AccessTokenGuard, JwtModule],
})
export class AuthModule {}
