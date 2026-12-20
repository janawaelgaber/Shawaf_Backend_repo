import { Module } from '@nestjs/common';
import { JwtModule } from '@nestjs/jwt';
import { CAMERA_SCOPE_REPOSITORY, SeedCameraScopeRepository } from '../common/auth/camera-scope.repository';
import { CameraScopeService } from '../common/auth/camera-scope.service';
import { PermissionsGuard } from '../common/auth/permissions.guard';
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
    PermissionsGuard,
    CameraScopeService,
    { provide: AUTH_REPOSITORY, useClass: SeedAuthRepository },
    { provide: CAMERA_SCOPE_REPOSITORY, useClass: SeedCameraScopeRepository },
  ],
  exports: [AccessTokenGuard, PermissionsGuard, CameraScopeService, AuthService, AUTH_REPOSITORY, JwtModule],
})
export class AuthModule {}
