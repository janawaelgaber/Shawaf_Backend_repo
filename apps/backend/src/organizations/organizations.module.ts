import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { INVITATION_NOTIFIER, NoopInvitationNotifier } from './invitation.notifier';
import { INVITATION_REPOSITORY, InMemoryInvitationRepository } from './invitation.repository';
import { InvitationsAcceptController } from './invitations-accept.controller';
import { OrganizationsController } from './organizations.controller';
import { OrganizationsService } from './organizations.service';

/** Jana. Invitations, SCRUM-116 and SCRUM-121. She chooses the remaining invitation columns. */
@Module({
  imports: [AuthModule],
  controllers: [OrganizationsController, InvitationsAcceptController],
  providers: [
    OrganizationsService,
    { provide: INVITATION_REPOSITORY, useClass: InMemoryInvitationRepository },
    { provide: INVITATION_NOTIFIER, useClass: NoopInvitationNotifier },
  ],
})
export class OrganizationsModule {}
