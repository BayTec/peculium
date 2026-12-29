import re
from datetime import timezone as datetime_timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import available_timezones

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from ledger.insights import (
    VALID_ARCHIVE_SCOPES,
    VALID_ENTRY_TYPES,
    VALID_PERIOD_PRESETS,
    _parse_month_str,
)
from ledger.models import BankAccount, Bucket, RecurringRule, TransactionTemplate
from ledger.timezones import validate_display_timezone
from ledger.validations import (
    MONEY_MAX_DIGITS,
    MONEY_QUANTUM,
    validate_amount,
    validate_direction,
    validate_frequency,
    validate_kind,
    validate_label,
    validate_monthly_day_rule,
    validate_name,
    validate_note,
    validate_posting_mode,
)

User = get_user_model()

_SIMPLE_DECIMAL_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _parse_euro_decimal(raw, *, allow_zero=False, allow_negative=False):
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
    if not allow_zero and not allow_negative and normalized <= 0:
        raise ValidationError("Amount must be greater than zero.")
    if not allow_negative and normalized < 0:
        raise ValidationError("Amount must not be negative.")
    if not allow_zero and normalized == 0:
        raise ValidationError("Amount must be greater than zero.")
    return normalized


class EuroAmountField(forms.CharField):
    def __init__(self, *args, allow_zero=False, allow_negative=False, **kwargs):
        self.allow_zero = allow_zero
        self.allow_negative = allow_negative
        kwargs.setdefault("widget", forms.TextInput(attrs={
            "inputmode": "decimal",
            "placeholder": "0,00",
            "autocomplete": "off",
        }))
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        return _parse_euro_decimal(
            str(value),
            allow_zero=self.allow_zero,
            allow_negative=self.allow_negative,
        )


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
    label = forms.CharField(
        max_length=255,
        label="Label",
        widget=forms.TextInput(attrs={"list": "recent-labels", "autocomplete": "off"}),
    )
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


class AccountBucketChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class BankBalanceSnapshotForm(forms.Form):
    actual_balance = EuroAmountField(
        allow_zero=True,
        allow_negative=True,
        label="Actual bank balance (EUR)",
        widget=forms.TextInput(
            attrs={
                "inputmode": "decimal",
                "placeholder": "0,00",
                "autocomplete": "off",
            }
        ),
    )
    taken_at = forms.DateTimeField(
        required=False,
        label="Snapshot time (UTC, optional)",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=[
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d %H:%M:%S",
        ],
    )
    note = forms.CharField(
        required=False,
        label="Note (optional)",
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "placeholder": "e.g. Banking app check or monthly statement",
            }
        ),
    )

    def clean_taken_at(self):
        value = self.cleaned_data.get("taken_at")
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=datetime_timezone.utc)
        return value.astimezone(datetime_timezone.utc)

    def clean_note(self):
        return validate_note(self.cleaned_data.get("note", ""))


class GapAdjustmentForm(forms.Form):
    bucket = AccountBucketChoiceField(
        queryset=Bucket.objects.none(),
        label="Target bucket",
    )
    label = forms.CharField(
        max_length=255,
        initial="Balance adjustment",
        label="Label",
    )
    date = forms.DateField(
        initial=lambda: timezone.now().date(),
        label="Date (UTC)",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    note = forms.CharField(
        required=False,
        label="Note (optional)",
        widget=forms.TextInput(attrs={"placeholder": "Optional reconciliation note"}),
    )
    expected_gap = forms.CharField(widget=forms.HiddenInput(), required=True)

    def __init__(self, *args, account=None, **kwargs):
        super().__init__(*args, **kwargs)
        if account is not None:
            qs = Bucket.objects.filter(bank_account=account, archived=False).order_by(
                "name", "pk"
            )
            self.fields["bucket"].queryset = qs
            if not self.is_bound and "bucket" not in self.initial:
                first_bucket = qs.first()
                if first_bucket is not None:
                    self.fields["bucket"].initial = first_bucket.pk

    def clean_label(self):
        return validate_label(self.cleaned_data["label"])

    def clean_note(self):
        return validate_note(self.cleaned_data.get("note", ""))

    def clean_expected_gap(self):
        raw = str(self.cleaned_data["expected_gap"]).strip()
        try:
            value = Decimal(raw)
        except InvalidOperation as exc:
            raise ValidationError("Invalid expected gap value.") from exc
        return validate_amount(value, field="expected_gap", allow_zero=True)


class TemplateForm(forms.Form):
    KIND_CHOICES = TransactionTemplate.KIND_CHOICES
    DIRECTION_CHOICES = (
        ("expense", "Expense (−)"),
        ("income", "Income (+)"),
    )

    name = forms.CharField(max_length=100, label="Template name")
    kind = forms.ChoiceField(
        choices=KIND_CHOICES,
        initial=TransactionTemplate.KIND_EXTERNAL,
        label="Type",
    )
    direction = forms.ChoiceField(
        choices=DIRECTION_CHOICES,
        initial="expense",
        required=False,
        label="Direction",
    )
    bucket = BucketChoiceField(
        queryset=Bucket.objects.none(),
        required=False,
        label="Bucket",
    )
    source_bucket = BucketChoiceField(
        queryset=Bucket.objects.none(),
        required=False,
        label="From bucket",
    )
    destination_bucket = BucketChoiceField(
        queryset=Bucket.objects.none(),
        required=False,
        label="To bucket",
    )
    amount = EuroAmountField(required=False, label="Default amount (EUR, optional)")
    label = forms.CharField(max_length=255, required=False, label="Label")
    note = forms.CharField(
        required=False,
        label="Note (optional)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, include_bucket_pks=(), **kwargs):
        super().__init__(*args, **kwargs)
        qs = _bucket_queryset(include_pks=include_bucket_pks)
        self.fields["bucket"].queryset = qs
        self.fields["source_bucket"].queryset = qs
        self.fields["destination_bucket"].queryset = qs

    def clean_name(self):
        return validate_name(self.cleaned_data["name"])

    def clean_kind(self):
        return validate_kind(self.cleaned_data["kind"])

    def clean_note(self):
        return validate_note(self.cleaned_data.get("note", ""))

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        if kind == TransactionTemplate.KIND_EXTERNAL:
            raw_direction = cleaned.get("direction") or TransactionTemplate.DIRECTION_EXPENSE
            cleaned["direction"] = validate_direction(raw_direction)
            if not cleaned.get("bucket"):
                self.add_error("bucket", "Select a bucket for this transaction.")
            raw_label = cleaned.get("label", "")
            try:
                cleaned["label"] = validate_label(raw_label)
            except ValidationError as exc:
                self.add_error("label", exc)
            cleaned["source_bucket"] = None
            cleaned["destination_bucket"] = None
        elif kind == TransactionTemplate.KIND_TRANSFER:
            source = cleaned.get("source_bucket")
            destination = cleaned.get("destination_bucket")
            if not source:
                self.add_error("source_bucket", "Select a source bucket.")
            if not destination:
                self.add_error("destination_bucket", "Select a destination bucket.")
            if source and destination and source.pk == destination.pk:
                self.add_error(
                    "destination_bucket",
                    "Source and destination buckets must differ.",
                )
            cleaned["bucket"] = None
            cleaned["label"] = ""
            cleaned["direction"] = ""
        return cleaned

    def signed_amount(self):
        amount = self.cleaned_data.get("amount")
        if amount is None:
            return None
        if self.cleaned_data["kind"] == TransactionTemplate.KIND_EXTERNAL:
            if self.cleaned_data.get("direction") == TransactionTemplate.DIRECTION_EXPENSE:
                return -amount
        return amount


class RecurringRuleForm(TemplateForm):
    amount = EuroAmountField(required=True, label="Amount (EUR)")
    frequency = forms.ChoiceField(
        choices=RecurringRule.FREQUENCY_CHOICES,
        initial=RecurringRule.FREQUENCY_MONTHLY,
        label="Frequency (UTC)",
    )
    monthly_day_rule = forms.ChoiceField(
        choices=RecurringRule.MONTHLY_DAY_RULE_CHOICES,
        initial=RecurringRule.MONTHLY_DAY_ANCHOR,
        required=False,
        label="Monthly day",
    )
    start_date = forms.DateField(
        initial=lambda: timezone.now().date(),
        label="Start date (UTC anchor)",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    end_date = forms.DateField(
        required=False,
        label="End date (UTC, optional)",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    posting_mode = forms.ChoiceField(
        choices=RecurringRule.MODE_CHOICES,
        initial=RecurringRule.MODE_MANUAL,
        label="Posting mode",
    )
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        label="Active rule",
        help_text="Paused rules stay in history and do not post or appear in the due list.",
    )

    def __init__(self, *args, include_bucket_pks=(), **kwargs):
        super().__init__(*args, include_bucket_pks=include_bucket_pks, **kwargs)
        self.fields["name"].label = "Rule name"

    def clean_frequency(self):
        return validate_frequency(self.cleaned_data["frequency"])

    def clean_monthly_day_rule(self):
        value = self.cleaned_data.get("monthly_day_rule") or RecurringRule.MONTHLY_DAY_ANCHOR
        return validate_monthly_day_rule(value)

    def clean_posting_mode(self):
        return validate_posting_mode(self.cleaned_data["posting_mode"])

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("frequency") != RecurringRule.FREQUENCY_MONTHLY:
            cleaned["monthly_day_rule"] = RecurringRule.MONTHLY_DAY_ANCHOR
        start_date = cleaned.get("start_date")
        end_date = cleaned.get("end_date")
        if start_date and end_date and end_date < start_date:
            self.add_error("end_date", "End date must be on or after the start date.")
        return cleaned


def _timezone_choices():
    zones = sorted(available_timezones())
    if "UTC" in zones:
        zones.remove("UTC")
    return [("UTC", "UTC (default)")] + [(tz, tz) for tz in zones]


class DisplayTimezoneForm(forms.Form):
    timezone = forms.ChoiceField(
        choices=(),
        label="Display timezone",
        help_text=(
            "Controls how timestamps are displayed in the UI only. "
            "Storage, calculations, recurrence anchors, and scheduling always stay UTC."
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["timezone"].choices = _timezone_choices()

    def clean_timezone(self):
        return validate_display_timezone(self.cleaned_data["timezone"])


def _archive_account_label(account):
    return f"{account.name} (archived)" if account.archived else account.name


def _archive_bucket_label(bucket):
    suffix = " (archived)" if (bucket.archived or bucket.bank_account.archived) else ""
    return f"{bucket.bank_account.name} / {bucket.name}{suffix}"


class _LabeledAccountChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return _archive_account_label(obj)


class _LabeledBucketChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return _archive_bucket_label(obj)


class InsightsFilterForm(forms.Form):
    PRESET_CHOICES = [
        ("month", "Month"),
        ("last_3m", "Last 3 months"),
        ("last_6m", "Last 6 months"),
        ("last_12m", "Last 12 months"),
        ("ytd", "Year to date"),
        ("custom", "Custom range"),
    ]
    TREND_MONTH_CHOICES = [
        ("6", "6 months"),
        ("12", "12 months"),
    ]

    preset = forms.ChoiceField(
        choices=PRESET_CHOICES,
        required=False,
        initial="month",
    )
    month = forms.CharField(
        required=False,
        label="Month",
        widget=forms.TextInput(attrs={"type": "month"}),
    )
    start_date = forms.DateField(
        required=False,
        label="From",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    end_date = forms.DateField(
        required=False,
        label="To",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    trend_months = forms.ChoiceField(
        choices=TREND_MONTH_CHOICES,
        required=False,
        initial="6",
        label="Trend window",
    )
    bucket = _LabeledBucketChoiceField(
        queryset=Bucket.objects.none(),
        required=False,
        empty_label="Top spending bucket",
        label="Bucket trend",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["bucket"].queryset = (
            Bucket.objects.select_related("bank_account")
            .order_by("archived", "bank_account__name", "name", "pk")
        )

    def clean_preset(self):
        value = (self.cleaned_data.get("preset") or "month").strip().lower()
        if value not in VALID_PERIOD_PRESETS:
            raise ValidationError("Unsupported period preset.")
        return value

    def clean_trend_months(self):
        value = (self.cleaned_data.get("trend_months") or "6").strip()
        if value not in ("6", "12"):
            raise ValidationError("Trend window must be 6 or 12 months.")
        return int(value)

    def clean(self):
        cleaned = super().clean()
        preset = cleaned.get("preset") or "month"
        month_raw = (cleaned.get("month") or "").strip()
        start_date = cleaned.get("start_date")
        end_date = cleaned.get("end_date")

        if preset == "month" and month_raw:
            try:
                _parse_month_str(month_raw)
            except ValidationError as exc:
                self.add_error("month", exc.messages[0])
            else:
                cleaned["month"] = month_raw
        elif preset == "custom":
            if not start_date:
                self.add_error("start_date", "Select a start date for a custom range.")
            if not end_date:
                self.add_error("end_date", "Select an end date for a custom range.")
            if start_date and end_date and start_date > end_date:
                self.add_error("end_date", "End date must be on or after the start date.")
        return cleaned


class TransactionSearchForm(forms.Form):
    ENTRY_TYPE_CHOICES = [
        ("all", "All types"),
        ("expense", "Expenses (−)"),
        ("income", "Income (+)"),
        ("external", "External only"),
        ("transfer", "Transfers only"),
    ]
    ARCHIVE_SCOPE_CHOICES = [
        ("all", "All (active & archived)"),
        ("active", "Active only"),
        ("archived", "Archived only"),
    ]

    q = forms.CharField(
        required=False,
        label="Search",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Label, note, account, bucket…",
                "autocomplete": "off",
            }
        ),
    )
    account = _LabeledAccountChoiceField(
        queryset=BankAccount.objects.none(),
        required=False,
        empty_label="All accounts",
        label="Account",
    )
    bucket = _LabeledBucketChoiceField(
        queryset=Bucket.objects.none(),
        required=False,
        empty_label="All buckets",
        label="Bucket",
    )
    entry_type = forms.ChoiceField(
        choices=ENTRY_TYPE_CHOICES,
        required=False,
        initial="all",
        label="Type",
    )
    date_from = forms.DateField(
        required=False,
        label="From",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    date_to = forms.DateField(
        required=False,
        label="To",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    user = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        empty_label="All users",
        label="Created by",
    )
    archive_scope = forms.ChoiceField(
        choices=ARCHIVE_SCOPE_CHOICES,
        required=False,
        initial="all",
        label="Archive",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = BankAccount.objects.order_by(
            "archived", "name", "pk"
        )
        self.fields["bucket"].queryset = (
            Bucket.objects.select_related("bank_account")
            .order_by("archived", "bank_account__name", "name", "pk")
        )
        self.fields["user"].queryset = User.objects.order_by("username", "pk")

    def clean_entry_type(self):
        value = (self.cleaned_data.get("entry_type") or "all").strip().lower()
        if value not in VALID_ENTRY_TYPES:
            raise ValidationError("Unsupported entry type.")
        return value

    def clean_archive_scope(self):
        value = (self.cleaned_data.get("archive_scope") or "all").strip().lower()
        if value not in VALID_ARCHIVE_SCOPES:
            raise ValidationError("Unsupported archive scope.")
        return value

    def clean(self):
        cleaned = super().clean()
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_to", "End date must be on or after the start date.")
        return cleaned
