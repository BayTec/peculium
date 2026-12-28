import re
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from ledger.models import BankAccount, Bucket
from ledger.validations import (
    MONEY_MAX_DIGITS,
    MONEY_QUANTUM,
    validate_label,
    validate_name,
    validate_note,
)

User = get_user_model()

_SIMPLE_DECIMAL_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _parse_euro_decimal(raw):
    if not isinstance(raw, str):
        raise ValidationError("Enter a valid EUR amount.")
    text = raw.strip().replace("€", "").replace("\u00a0", "").replace(" ", "")
    if not text:
        raise ValidationError("Enter an amount.")

    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            # German/European format: 1.234,56
            int_part, frac_part = text.rsplit(",", 1)
            if "," in int_part:
                raise ValidationError("Enter a valid EUR amount.")
            if not all(len(chunk) == 3 for chunk in int_part.split(".")[1:]):
                raise ValidationError("Enter a valid EUR amount.")
            text = int_part.replace(".", "") + "." + frac_part
        else:
            # US format: 1,234.56
            int_part, frac_part = text.rsplit(".", 1)
            if "." in int_part:
                raise ValidationError("Enter a valid EUR amount.")
            if not all(len(chunk) == 3 for chunk in int_part.split(",")[1:]):
                raise ValidationError("Enter a valid EUR amount.")
            text = int_part.replace(",", "") + "." + frac_part
    elif "," in text:
        if text.count(",") > 1:
            raise ValidationError("Enter a valid EUR amount.")
        text = text.replace(",", ".")
    elif text.count(".") > 1:
        raise ValidationError("Enter a valid EUR amount.")

    if not _SIMPLE_DECIMAL_RE.match(text):
        raise ValidationError("Enter a valid EUR amount (e.g. 54,44 or 54.44).")

    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValidationError("Enter a valid EUR amount.") from exc

    if not value.is_finite():
        raise ValidationError("Amount must be finite.")
    if value.as_tuple().exponent < -2:
        raise ValidationError("Amount must have at most two decimal places.")
    try:
        normalized = value.quantize(MONEY_QUANTUM)
    except InvalidOperation as exc:
        raise ValidationError("Amount is outside the supported range.") from exc
    if len(normalized.as_tuple().digits) > MONEY_MAX_DIGITS:
        raise ValidationError("Amount exceeds the supported range.")
    if normalized <= 0:
        raise ValidationError("Amount must be greater than zero.")
    return normalized


class EuroAmountField(forms.CharField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", forms.TextInput(attrs={
            "inputmode": "decimal",
            "placeholder": "0,00",
            "autocomplete": "off",
        }))
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        return _parse_euro_decimal(str(value))


def format_amount_input(amount):
    if amount is None:
        return ""
    return f"{abs(amount):.2f}".replace(".", ",")


def _bucket_queryset(*, include_pks=()):
    include_ids = [pk for pk in include_pks if pk is not None]
    qs = Bucket.objects.select_related("bank_account").order_by(
        "bank_account__name", "name", "pk"
    )
    if include_ids:
        return qs.filter(
            Q(archived=False, bank_account__archived=False) | Q(pk__in=include_ids)
        )
    return qs.filter(archived=False, bank_account__archived=False)


class BucketChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        suffix = ""
        if obj.archived or obj.bank_account.archived:
            suffix = " (archived)"
        return f"{obj.bank_account.name} / {obj.name}{suffix}"


class SetupAdminForm(forms.Form):
    username = forms.CharField(max_length=150, label="Admin username")
    email = forms.EmailField(required=False, label="Email (optional)")
    password1 = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if not username:
            raise ValidationError("Username is required.")
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("That username is already taken.")
        return username

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2:
            if password1 != password2:
                self.add_error("password2", "Passwords do not match.")
            else:
                temp_user = User(
                    username=cleaned.get("username", ""),
                    email=cleaned.get("email", ""),
                )
                try:
                    validate_password(password1, user=temp_user)
                except ValidationError as exc:
                    self.add_error("password1", exc)
        return cleaned


class HouseholdUserCreateForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField(required=False, label="Email (optional)")
    is_admin = forms.BooleanField(
        required=False,
        label="Household admin",
        help_text="Admins can add and manage household users.",
    )
    password1 = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if not username:
            raise ValidationError("Username is required.")
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("That username is already taken.")
        return username

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2:
            if password1 != password2:
                self.add_error("password2", "Passwords do not match.")
            else:
                temp_user = User(
                    username=cleaned.get("username", ""),
                    email=cleaned.get("email", ""),
                )
                try:
                    validate_password(password1, user=temp_user)
                except ValidationError as exc:
                    self.add_error("password1", exc)
        return cleaned


class HouseholdUserPasswordForm(forms.Form):
    password1 = forms.CharField(
        label="New password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm new password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, target_user=None, **kwargs):
        self.target_user = target_user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2:
            if password1 != password2:
                self.add_error("password2", "Passwords do not match.")
            else:
                try:
                    validate_password(password1, user=self.target_user)
                except ValidationError as exc:
                    self.add_error("password1", exc)
        return cleaned


class AccountForm(forms.Form):
    name = forms.CharField(max_length=100, label="Account name")

    def clean_name(self):
        return validate_name(self.cleaned_data["name"])


class BucketForm(forms.Form):
    bank_account = forms.ModelChoiceField(
        queryset=BankAccount.objects.none(),
        label="Bank account",
    )
    name = forms.CharField(max_length=100, label="Bucket name")

    def __init__(self, *args, include_account_pk=None, show_account=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not show_account:
            self.fields.pop("bank_account", None)
            return
        qs = BankAccount.objects.order_by("name", "pk")
        if include_account_pk is not None:
            qs = qs.filter(Q(archived=False) | Q(pk=include_account_pk))
        else:
            qs = qs.filter(archived=False)
        self.fields["bank_account"].queryset = qs

    def clean_name(self):
        return validate_name(self.cleaned_data["name"])


class ExternalTransactionForm(forms.Form):
    DIRECTION_CHOICES = (
        ("expense", "Expense (−)"),
        ("income", "Income (+)"),
    )

    direction = forms.ChoiceField(
        choices=DIRECTION_CHOICES,
        initial="expense",
        label="Type",
    )
    bucket = BucketChoiceField(queryset=Bucket.objects.none(), label="Bucket")
    amount = EuroAmountField(label="Amount (EUR)")
    label = forms.CharField(max_length=255, label="Label")
    date = forms.DateField(
        initial=lambda: timezone.now().date(),
        label="Date (UTC)",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    note = forms.CharField(
        required=False,
        label="Note (optional)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, include_bucket_pks=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["bucket"].queryset = _bucket_queryset(include_pks=include_bucket_pks)

    def clean_label(self):
        return validate_label(self.cleaned_data["label"])

    def clean_note(self):
        return validate_note(self.cleaned_data.get("note", ""))

    def signed_amount(self):
        amount = self.cleaned_data["amount"]
        if self.cleaned_data["direction"] == "expense":
            return -amount
        return amount


class TransferForm(forms.Form):
    source = BucketChoiceField(queryset=Bucket.objects.none(), label="From bucket")
    destination = BucketChoiceField(queryset=Bucket.objects.none(), label="To bucket")
    amount = EuroAmountField(label="Amount (EUR)")
    date = forms.DateField(
        initial=lambda: timezone.now().date(),
        label="Date (UTC)",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    note = forms.CharField(
        required=False,
        label="Note (optional)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, include_bucket_pks=(), **kwargs):
        super().__init__(*args, **kwargs)
        qs = _bucket_queryset(include_pks=include_bucket_pks)
        self.fields["source"].queryset = qs
        self.fields["destination"].queryset = qs

    def clean_note(self):
        return validate_note(self.cleaned_data.get("note", ""))

    def clean(self):
        cleaned = super().clean()
        source = cleaned.get("source")
        destination = cleaned.get("destination")
        if source and destination and source.pk == destination.pk:
            self.add_error("destination", "Source and destination buckets must differ.")
        return cleaned
