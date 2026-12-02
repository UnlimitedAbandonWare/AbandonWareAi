package com.example.lms.api.even;

/**
 * Trusted post-commit observer for owner credential lifecycle transitions.
 * Registered once by configuration wiring before the state is published.
 * Callbacks run outside the state lock, after the durable transition
 * committed; they must stay cheap and must never re-enter
 * {@link G2LocalOwnerTokenState}. A throwing listener is logged and skipped
 * without breaking the transition or the remaining listeners.
 */
public interface G2CredentialLifecycleListener {
    /** The credential was durably revoked by its owner; the id is the public credential ID, never a bearer. */
    void onRevoked(String credentialId);

    /** A reissue durably replaced previousCredentialId with newCredentialId. */
    void onReissued(String previousCredentialId, String newCredentialId);
}
