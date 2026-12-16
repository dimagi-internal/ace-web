from django.apps import AppConfig


class AuthConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.auth"
    label = "ace_auth"  # avoid clash with django.contrib.auth

    def ready(self) -> None:
        # Password sign-in's second factor (apps/auth/mfa_enforcement.py): a password
        # signup counts as a password sign-in, and enrolling a factor proves it.
        # Imported here: allauth's models load only once apps are ready.
        from allauth.account.signals import user_signed_up  # noqa: PLC0415
        from allauth.mfa.signals import (  # noqa: PLC0415
            authenticator_added,
            authenticator_removed,
            authenticator_reset,
        )
        from django.contrib.auth.signals import user_logged_in  # noqa: PLC0415

        from apps.auth import mfa_audit  # noqa: PLC0415
        from apps.auth.mfa_enforcement import clear_pat_session, record_enrolment  # noqa: PLC0415
        from apps.auth.password_views import on_signed_up  # noqa: PLC0415

        # Any sign-in un-marks a pat-to-session cookie (mfa_enforcement.acts_by_token).
        user_logged_in.connect(clear_pat_session, dispatch_uid="ace-clear-pat-session")
        user_signed_up.connect(on_signed_up, dispatch_uid="ace-password-signup")
        authenticator_added.connect(record_enrolment, dispatch_uid="ace-mfa-enrolment")
        authenticator_added.connect(mfa_audit.on_added, dispatch_uid="ace-mfa-audit-added")
        authenticator_removed.connect(mfa_audit.on_removed, dispatch_uid="ace-mfa-audit-removed")
        authenticator_reset.connect(mfa_audit.on_reset, dispatch_uid="ace-mfa-audit-reset")
