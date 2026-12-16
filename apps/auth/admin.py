from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import AdminPasswordChangeForm, ReadOnlyPasswordHashField

from .models import MfaEvent, User


class UserCreationForm(forms.ModelForm):
    """Create a user with a password — one of the ways in besides an invite.

    Django's stock creation form is username-based; this one is email-based.
    The new user still has to pass `login_gate.admission_rule` to sign in
    (domain, invite, or a workspace membership added in the same admin), and
    enrols a second factor on their first password sign-in. The admin vouches for
    the address, so it is saved verified (allauth would otherwise mail a code first).
    """

    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput)
    password2 = forms.CharField(label="Confirm password", strip=False, widget=forms.PasswordInput)

    class Meta:
        model = User
        fields = ("email", "display_name")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("A user with this email already exists.")
        return email

    def clean(self):
        from django.contrib.auth import password_validation

        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2:
            if p1 != p2:
                self.add_error("password2", "The two passwords don't match.")
            else:
                password_validation.validate_password(p1, User(email=cleaned.get("email", "")))
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
            self._save_m2m()
        return user

    def _save_m2m(self):
        # Runs once the user row exists, on both paths: save(commit=True) above, and
        # the admin's save(commit=False) → obj.save() → form.save_m2m().
        from allauth.account.models import EmailAddress

        super()._save_m2m()
        EmailAddress.objects.get_or_create(
            user=self.instance, email=self.instance.email,
            defaults={"verified": True, "primary": True})


class UserChangeForm(forms.ModelForm):
    password = ReadOnlyPasswordHashField(
        label="Password",
        help_text='Raw passwords are not stored. <a href="../password/">Change the password</a>.',
    )

    class Meta:
        model = User
        fields = "__all__"


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm
    list_display = ("email", "display_name", "two_step", "is_active", "is_staff", "created_at")
    actions = ["reset_two_step"]
    list_filter = ("is_active", "is_staff")
    search_fields = ("email", "display_name")
    ordering = ("email",)
    readonly_fields = ("created_at", "updated_at", "last_login")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Profile", {"fields": ("display_name", "google_sub")}),
        ("Access", {
            "fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions"),
        }),
        ("Dates", {"fields": ("last_login", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (None, {
            "classes": ("wide",),
            "fields": ("email", "display_name", "password1", "password2"),
        }),
    )

    @admin.display(description="Two-step")
    def two_step(self, obj):
        from allauth.mfa.models import Authenticator

        kinds = set(Authenticator.objects.filter(user=obj).values_list("type", flat=True))
        parts = [label for kind, label in ((Authenticator.Type.TOTP, "app"),
                                           (Authenticator.Type.WEBAUTHN, "security key"))
                 if kind in kinds]
        return ", ".join(parts) or "—"

    @admin.action(description="Reset two-step sign-in (locked-out user)")
    def reset_two_step(self, request, queryset):
        """Remove every authenticator, security key and recovery code. The person's
        next password sign-in enrols from scratch. Each reset is an MfaEvent naming
        the admin who did it."""
        from .mfa_audit import admin_reset

        for user in queryset:
            admin_reset(user, actor=request.user)
        self.message_user(
            request, f"Reset two-step sign-in for {queryset.count()} user(s).", messages.SUCCESS
        )


@admin.register(MfaEvent)
class MfaEventAdmin(admin.ModelAdmin):
    """Read-only audit of second-factor changes."""

    list_display = ("created_at", "email", "action", "authenticator_type", "actor")
    list_filter = ("action", "authenticator_type")
    search_fields = ("email",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
