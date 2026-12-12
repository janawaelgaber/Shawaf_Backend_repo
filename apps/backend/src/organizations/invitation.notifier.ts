export const INVITATION_NOTIFIER = Symbol('INVITATION_NOTIFIER');

/** Delivers the plain token to the invitee. Email sending does not exist yet (SCRUM-116 mock). */
export interface InvitationNotifier {
  send(invitation: { email: string; token: string; expires_at: string }): Promise<void>;
}

/** Sends nothing. The token is never returned by the API. */
export class NoopInvitationNotifier implements InvitationNotifier {
  async send(): Promise<void> {}
}
