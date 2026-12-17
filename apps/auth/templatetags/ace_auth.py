"""Template helpers for the sign-in pages (apps/auth/templates/).

`ace_input` renders a form field's widget the way every auth page wants it: no
placeholder that only repeats the visible label, and the input hints a person's
browser and phone need — an address is never auto-capitalised or spell-checked, a
one-time code says so (`autocomplete="one-time-code"`). Django itself adds
`aria-invalid` and the `aria-describedby` that points at `<id>_helptext` /
`<id>_error`; `auth/_field.html` renders elements with exactly those ids.
"""
from __future__ import annotations

from django import template

register = template.Library()

#: Form fields that take a one-time code: allauth's mailbox code, the authenticator
#: code (or a recovery code — letters as well as digits, so no numeric keypad here).
CODE_FIELDS = frozenset({"code"})


@register.filter
def ace_input(bound_field, extra: str = ""):
    """The field's widget with the shared input hints. `extra` adds space-separated
    `name=value` attributes for one page (e.g. the TOTP enrolment's numeric keypad)."""
    attrs: dict[str, object] = {"placeholder": False}
    input_type = getattr(bound_field.field.widget, "input_type", "")
    if input_type == "email":
        attrs.update(autocapitalize="off", spellcheck="false")
    if bound_field.name in CODE_FIELDS:
        attrs.update(autocomplete="one-time-code", autocapitalize="off",
                     spellcheck="false")
    for pair in extra.split():
        name, _, value = pair.partition("=")
        attrs[name] = value
    return bound_field.as_widget(attrs=attrs)


@register.filter
def in_groups(value, size: int = 4) -> str:
    """`ABCDEFGH` → `ABCD EFGH`: a long key a person can read off and type in."""
    text = str(value)
    return " ".join(text[i:i + size] for i in range(0, len(text), size))
