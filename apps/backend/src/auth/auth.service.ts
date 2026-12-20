import { Inject, Injectable } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { nestConfig } from '../config/config';
import { AUTH_REPOSITORY, AuthRepository } from './auth.repository';
import { LoginData, MeData, Session } from './auth.types';
import { LoginRateLimiter } from './login-rate-limiter';
import { verifyPassword } from './password';
import { RefreshSessionStore } from './refresh-session.store';

// Compared against when the email is unknown, so timing does not reveal which emails exist.
const DUMMY_HASH =
  'scrypt$00000000000000000000000000000000$' + '00'.repeat(64);

@Injectable()
export class AuthService {
  constructor(
    @Inject(AUTH_REPOSITORY) private readonly repo: AuthRepository,
    private readonly sessions: RefreshSessionStore,
    private readonly limiter: LoginRateLimiter,
    private readonly jwt: JwtService,
  ) {}

  async login(email: string, password: string, clientKey: string): Promise<{ data: LoginData; refreshToken: string }> {
    const key = `${email.toLowerCase()}|${clientKey}`;
    this.limiter.assertAllowed(key);

    const user = await this.repo.findUserByEmail(email);
    const passwordOk = verifyPassword(password, user?.password_hash ?? DUMMY_HASH);
    if (!user || !passwordOk) {
      this.limiter.recordFailure(key);
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Invalid email or password.');
    }
    if (user.disabled) {
      throw new ShawafException(ErrorCode.ACCOUNT_DISABLED, 'This account is disabled.');
    }

    const session = await this.issueSession(user.id);
    this.limiter.reset(key);
    return session;
  }

  /** Login `data` and a new refresh session for a user that is already verified. */
  async issueSession(userId: string): Promise<{ data: LoginData; refreshToken: string }> {
    const data = await this.buildLoginData(userId);
    return { data, refreshToken: this.sessions.start(userId) };
  }

  async refresh(token: string | undefined): Promise<{ data: LoginData; refreshToken: string }> {
    const rotated = token ? this.sessions.rotate(token) : null;
    if (!rotated) {
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Refresh session is not valid.');
    }
    try {
      return { data: await this.buildLoginData(rotated.userId), refreshToken: rotated.token };
    } catch (error) {
      this.sessions.revoke(rotated.token);
      throw error;
    }
  }

  logout(token: string | undefined): void {
    if (token) this.sessions.revoke(token);
  }

  async me(session: Session): Promise<MeData> {
    const { user, organization } = await this.load(session.user_id, session.organization_id);
    return {
      user_id: user.id,
      organization_id: organization.id,
      role: session.role,
      user: { id: user.id, email: user.email, full_name: user.full_name },
      organization: { id: organization.id, name: organization.name, kind: organization.kind },
    };
  }

  private async buildLoginData(userId: string): Promise<LoginData> {
    const membership = await this.repo.findMembership(userId);
    if (!membership) {
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Account has no organization.');
    }
    const { user, organization } = await this.load(userId, membership.organization_id);
    const session: Session = { user_id: user.id, organization_id: organization.id, role: membership.role };
    const access_token = this.jwt.sign(
      { sub: session.user_id, organization_id: session.organization_id, role: session.role },
      { secret: nestConfig.jwtSecret, expiresIn: nestConfig.accessTokenTtlSeconds },
    );
    return {
      access_token,
      expires_in: nestConfig.accessTokenTtlSeconds,
      user: { id: user.id, email: user.email, full_name: user.full_name },
      organization: { id: organization.id, name: organization.name, kind: organization.kind },
      role: membership.role,
    };
  }

  private async load(userId: string, organizationId: string) {
    const user = await this.repo.findUserById(userId);
    const organization = await this.repo.findOrganization(organizationId);
    if (!user || !organization) {
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Account not found.');
    }
    if (user.disabled) {
      throw new ShawafException(ErrorCode.ACCOUNT_DISABLED, 'This account is disabled.');
    }
    return { user, organization };
  }
}
