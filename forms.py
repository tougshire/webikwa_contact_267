import time

from django import forms
from django.core import signing

SALT = "webikwa_contact_267.form.timestamp"
MIN_SECONDS = 3  # humans rarely submit faster than this
MAX_SECONDS = 60 * 60 * 2  # token expires after 2 hours


class ContactForm(forms.Form):
    name = forms.CharField(max_length=100)
    email = forms.EmailField(max_length=254)
    subject = forms.CharField(max_length=150, required=False)
    message = forms.CharField(
        min_length=10, max_length=5000, widget=forms.Textarea(attrs={"rows": 7})
    )
    consent = forms.BooleanField(required=True)

    # Spam traps -------------------------------------------------------------
    # Honeypot: A nonsense field. There should be a note on the form to leave this field blank
    # or you can use html/css on the form to ensure this field is hidden
    # both visually and from screen readers
    guildid = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    # Signed render time: rejects instant submissions and stale/forged tokens.
    # It is rendered by hand in the template from `fresh_ts`, so every render
    # (including a re-render after an error) carries a new valid token.
    ts = forms.CharField(required=False)

    def __init__(self, *args, consent_label=None, **kwargs):
        super().__init__(*args, **kwargs)
        if consent_label:
            self.fields["consent"].label = consent_label
        self.fresh_ts = signing.dumps(int(time.time()), salt=SALT)

    def clean_ts(self):
        token = self.cleaned_data.get("ts", "")
        try:
            issued = signing.loads(token, salt=SALT, max_age=MAX_SECONDS)
        except signing.BadSignature:
            raise forms.ValidationError("This form expired. Please try again.")
        if time.time() - issued < MIN_SECONDS:
            raise forms.ValidationError(
                "That was very quick! Please wait a moment and submit again."
            )
        return token

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean_subject(self):
        return " ".join(self.cleaned_data.get("subject", "").split())

