import hashlib
import json
import shutil
import tempfile
from datetime import date as date_type, datetime, timezone as datetime_timezone
from decimal import Decimal
from functools import wraps
from importlib import metadata as importlib_metadata
from pathlib import Path
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from ledger import backups, exports, insights, selectors, services
from ledger.models import (
    ActualBankBalanceSnapshot,
    BankAccount,
    Bucket,
    LedgerEntry,
    RecurringOccurrence,
    RecurringRule,
    TransactionTemplate,
)
from web import charts
from web.forms import (
    AccountForm,
    BankBalanceSnapshotForm,
    BucketForm,
    DisplayTimezoneForm,
    ExternalTransactionForm,
    GapAdjustmentForm,
    HouseholdUserCreateForm,
    HouseholdUserPasswordForm,
    InsightsFilterForm,
    RecurringRuleForm,
    SetupAdminForm,
    TemplateForm,
    TransactionSearchForm,
    TransferForm,
    format_amount_input,
)
from web.models import SetupAlreadyCompleted, complete_initial_setup, is_setup_complete
from web.templatetags.money import signed_eur

User = get_user_model()


def _is_household_admin(user):
    return bool(user.is_authenticated and user.is_active and (user.is_staff or user.is_superuser))


def _active_admin_count():
    return User.objects.filter(
        Q(is_staff=True) | Q(is_superuser=True),
        is_active=True,
    ).count()


def household_login_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not is_setup_complete():
            return redirect("setup")
        if not request.user.is_authenticated:
            login_url = reverse("login")
            query = urlencode({"next": request.get_full_path()})
            return redirect(f"{login_url}?{query}")
        return view_func(request, *args, **kwargs)

    return wrapper


def household_admin_required(view_func):
    @wraps(view_func)
    @household_login_required
    def wrapper(request, *args, **kwargs):
        if not _is_household_admin(request.user):
            raise PermissionDenied("Household admin access required.")
        return view_func(request, *args, **kwargs)

    return wrapper


def _attach_validation_errors(form, exc):
    if hasattr(exc, "message_dict"):
        for field, msgs in exc.message_dict.items():
            target = field if field in form.fields else None
            for msg in msgs:
                form.add_error(target, msg)
    else:
        for msg in exc.messages:
            form.add_error(None, msg)


def _safe_redirect(request, next_url, fallback_name, **fallback_kwargs):
    if next_url and url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect(fallback_name, **fallback_kwargs)


# --- Setup & Auth ---

@require_http_methods(["GET", "POST"])
def setup_view(request):
    if is_setup_complete():
        return redirect("dashboard" if request.user.is_authenticated else "login")

    if request.method == "POST":
        form = SetupAdminForm(request.POST)
        if form.is_valid():
            try:
                user = complete_initial_setup(
                    username=form.cleaned_data["username"],
                    email=form.cleaned_data.get("email", ""),
                    password=form.cleaned_data["password1"],
                )
            except SetupAlreadyCompleted:
                messages.info(request, "Setup has already been completed. Please sign in.")
                return redirect("login")
            login(request, user)
            messages.success(request, "Household setup complete. Welcome to Peculium.")
            return redirect("dashboard")
    else:
        form = SetupAdminForm()
    return render(request, "web/setup.html", {"form": form})


@require_http_methods(["GET", "POST"])
def login_view(request):
    if not is_setup_complete():
        return redirect("setup")
    if request.user.is_authenticated:
        return redirect("dashboard")

    next_url = request.POST.get("next") or request.GET.get("next") or ""
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        if next_url and url_has_allowed_host_and_scheme(
            url=next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("dashboard")

    return render(
        request,
        "web/login.html",
        {"form": form, "next": next_url},
    )


@require_POST
def logout_view(request):
    logout(request)
    return redirect("login")


# --- Household User Management (admin only) ---

@household_admin_required
@require_http_methods(["GET"])
def household_users_view(request):
    users = list(User.objects.all().order_by("username", "pk"))
    active_admins = _active_admin_count()
    return render(
        request,
        "web/household_users.html",
        {
            "users": users,
            "active_admin_count": active_admins,
        },
    )


@household_admin_required
@require_http_methods(["GET", "POST"])
def household_user_create_view(request):
    if request.method == "POST":
        form = HouseholdUserCreateForm(request.POST)
        if form.is_valid():
            is_admin = bool(form.cleaned_data.get("is_admin"))
            User.objects.create_user(
                username=form.cleaned_data["username"],
                email=form.cleaned_data.get("email", ""),
                password=form.cleaned_data["password1"],
                is_staff=is_admin,
                is_superuser=is_admin,
            )
            messages.success(
                request,
                f"Household user '{form.cleaned_data['username']}' created.",
            )
            return redirect("household_users")
    else:
        form = HouseholdUserCreateForm()
    return render(request, "web/household_user_form.html", {"form": form})


@household_admin_required
@require_http_methods(["GET", "POST"])
def household_user_password_view(request, pk):
    target_user = get_object_or_404(User, pk=pk)
    if request.method == "POST":
        form = HouseholdUserPasswordForm(request.POST, target_user=target_user)
        if form.is_valid():
            target_user.set_password(form.cleaned_data["password1"])
            target_user.save(update_fields=["password"])
            messages.success(request, f"Password updated for '{target_user.username}'.")
            return redirect("household_users")
    else:
        form = HouseholdUserPasswordForm(target_user=target_user)
    return render(
        request,
        "web/household_user_password.html",
        {"form": form, "target_user": target_user},
    )


@household_admin_required
@require_POST
def household_user_toggle_active_view(request, pk):
    with transaction.atomic():
        target_user = get_object_or_404(User, pk=pk)
        if target_user.is_active and _is_household_admin(target_user):
            if _active_admin_count() <= 1:
                messages.error(request, "Cannot deactivate the last active household admin.")
                return redirect("household_users")
        target_user.is_active = not target_user.is_active
        target_user.save(update_fields=["is_active"])
    status = "activated" if target_user.is_active else "deactivated"
    messages.success(request, f"User '{target_user.username}' {status}.")
    return redirect("household_users")


@household_admin_required
@require_POST
def household_user_toggle_admin_view(request, pk):
    with transaction.atomic():
        target_user = get_object_or_404(User, pk=pk)
        currently_admin = target_user.is_staff or target_user.is_superuser
        if currently_admin and target_user.is_active and _active_admin_count() <= 1:
            messages.error(request, "Cannot remove admin access from the last active admin.")
            return redirect("household_users")
        new_value = not currently_admin
        target_user.is_staff = new_value
        target_user.is_superuser = new_value
        target_user.save(update_fields=["is_staff", "is_superuser"])
    role = "household admin" if new_value else "household member"
    messages.success(request, f"User '{target_user.username}' is now a {role}.")
    return redirect("household_users")


# --- Dashboard ---

@household_login_required
@require_http_methods(["GET"])
def dashboard_view(request):
    show_archived = request.GET.get("archived") == "1"
    dashboard = selectors.dashboard_read_model(currency="EUR")
    return render(
        request,
        "web/dashboard.html",
        {
            "dashboard": dashboard,
            "show_archived": show_archived,
        },
    )


# --- Accounts ---

@household_login_required
@require_http_methods(["GET", "POST"])
def account_create_view(request):
    if request.method == "POST":
        form = AccountForm(request.POST)
        if form.is_valid():
            try:
                account = services.create_account(name=form.cleaned_data["name"])
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Account '{account.name}' created.")
                return redirect("account_detail", pk=account.pk)
    else:
        form = AccountForm()
    return render(
        request,
        "web/account_form.html",
        {"form": form, "title": "New bank account", "submit_label": "Create account"},
    )


@household_login_required
@require_http_methods(["GET"])
def account_detail_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    calculated = selectors.account_calculated_balance(account, currency=account.currency)
    warnings = []
    if calculated < 0:
        warnings.append("Overdraft: account calculated balance is negative.")

    active_buckets = []
    archived_buckets = []
    for bucket in account.buckets.all().order_by("name", "pk"):
        bal = selectors.bucket_balance(bucket, currency=account.currency)
        b_warnings = []
        if bal < 0:
            b_warnings.append("Overspending: bucket balance is negative.")
        item = {
            "bucket": bucket,
            "id": bucket.pk,
            "name": bucket.name,
            "archived": bucket.archived,
            "balance": bal,
            "warnings": b_warnings,
            "can_delete": selectors.can_delete_bucket(bucket),
        }
        if bucket.archived:
            archived_buckets.append(item)
        else:
            active_buckets.append(item)

    history_rows = selectors.account_history_rows(account)
    latest_snapshot = selectors.account_latest_snapshot(account)
    actual_balance = (
        latest_snapshot.actual_balance if latest_snapshot is not None else None
    )
    gap = actual_balance - calculated if actual_balance is not None else None
    snapshot_history = selectors.account_snapshot_history(account)
    adjustment_form = None
    if gap is not None and gap != Decimal("0.00"):
        adjustment_form = GapAdjustmentForm(
            account=account,
            initial={"expected_gap": f"{gap:.2f}"},
        )

    return render(
        request,
        "web/account_detail.html",
        {
            "account": account,
            "calculated_balance": calculated,
            "latest_snapshot": latest_snapshot,
            "actual_balance": actual_balance,
            "gap": gap,
            "recent_snapshots": snapshot_history[:5],
            "snapshot_count": len(snapshot_history),
            "adjustment_form": adjustment_form,
            "warnings": warnings,
            "can_delete": selectors.can_delete_account(account),
            "active_buckets": active_buckets,
            "archived_buckets": archived_buckets,
            "history_rows": history_rows,
        },
    )


@household_login_required
@require_http_methods(["GET", "POST"])
def account_rename_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    if request.method == "POST":
        form = AccountForm(request.POST)
        if form.is_valid():
            try:
                services.rename_account(account, form.cleaned_data["name"])
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Account renamed to '{account.name}'.")
                return redirect("account_detail", pk=account.pk)
    else:
        form = AccountForm(initial={"name": account.name})
    return render(
        request,
        "web/account_form.html",
        {
            "form": form,
            "account": account,
            "title": f"Rename {account.name}",
            "submit_label": "Save name",
        },
    )


@household_login_required
@require_POST
def account_archive_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    services.archive_account(account)
    messages.success(request, f"Account '{account.name}' archived.")
    return redirect("account_detail", pk=account.pk)


@household_login_required
@require_POST
def account_unarchive_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    services.unarchive_account(account)
    messages.success(request, f"Account '{account.name}' restored from archive.")
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "account_detail",
        pk=account.pk,
    )


@household_login_required
@require_POST
def account_delete_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    name = account.name
    try:
        services.delete_account(account)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return _safe_redirect(
            request,
            request.POST.get("next") or "",
            "account_detail",
            pk=account.pk,
        )
    messages.success(request, f"Account '{name}' deleted.")
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "dashboard",
    )


# --- Bank Balance Snapshots & Gap Reconciliation ---

@household_login_required
@require_http_methods(["GET", "POST"])
def account_snapshot_create_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    calculated = selectors.account_calculated_balance(account, currency=account.currency)
    latest_snapshot = selectors.account_latest_snapshot(account)
    next_url = request.POST.get("next") or request.GET.get("next") or ""

    if request.method == "POST":
        form = BankBalanceSnapshotForm(request.POST)
        if form.is_valid():
            try:
                services.record_bank_balance_snapshot(
                    account=account,
                    actual_balance=form.cleaned_data["actual_balance"],
                    taken_at=form.cleaned_data["taken_at"],
                    note=form.cleaned_data["note"],
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, "Actual bank balance snapshot recorded.")
                return _safe_redirect(
                    request, next_url, "account_detail", pk=account.pk
                )
    else:
        form = BankBalanceSnapshotForm()

    return render(
        request,
        "web/snapshot_form.html",
        {
            "account": account,
            "form": form,
            "calculated_balance": calculated,
            "latest_snapshot": latest_snapshot,
            "next": next_url,
        },
    )


@household_login_required
@require_http_methods(["GET"])
def account_snapshots_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    calculated = selectors.account_calculated_balance(account, currency=account.currency)
    latest_snapshot = selectors.account_latest_snapshot(account)
    actual_balance = (
        latest_snapshot.actual_balance if latest_snapshot is not None else None
    )
    gap = actual_balance - calculated if actual_balance is not None else None
    snapshots = selectors.account_snapshot_history(account)
    return render(
        request,
        "web/account_snapshots.html",
        {
            "account": account,
            "calculated_balance": calculated,
            "latest_snapshot": latest_snapshot,
            "actual_balance": actual_balance,
            "gap": gap,
            "snapshots": snapshots,
        },
    )


@household_login_required
@require_POST
def account_snapshot_delete_view(request, account_pk, snapshot_pk):
    snapshot = get_object_or_404(
        ActualBankBalanceSnapshot,
        pk=snapshot_pk,
        bank_account_id=account_pk,
    )
    latest = selectors.account_latest_snapshot(snapshot.bank_account)
    was_latest = latest is not None and latest.pk == snapshot.pk
    services.delete_bank_balance_snapshot(snapshot)
    if was_latest:
        messages.success(request, "Latest balance snapshot rolled back.")
    else:
        messages.success(request, "Balance snapshot deleted.")
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "account_detail",
        pk=account_pk,
    )


@household_login_required
@require_POST
def account_snapshot_revert_view(request, account_pk, snapshot_pk):
    snapshot = get_object_or_404(
        ActualBankBalanceSnapshot.objects.select_related("bank_account"),
        pk=snapshot_pk,
        bank_account_id=account_pk,
    )
    services.revert_to_bank_balance_snapshot(snapshot, actor=request.user)
    messages.success(request, "Reverted actual bank balance to snapshot value.")
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "account_snapshots",
        pk=account_pk,
    )


@household_login_required
@require_POST
def account_adjust_gap_view(request, pk):
    account = get_object_or_404(BankAccount, pk=pk)
    form = GapAdjustmentForm(request.POST, account=account)
    if not form.is_valid():
        error_messages = []
        for field_errors in form.errors.values():
            error_messages.extend(field_errors)
        messages.error(request, " ".join(error_messages) or "Invalid adjustment request.")
        return redirect("account_detail", pk=account.pk)

    try:
        entry = services.book_balance_gap_adjustment(
            account=account,
            bucket=form.cleaned_data["bucket"],
            label=form.cleaned_data["label"],
            date=form.cleaned_data["date"],
            note=form.cleaned_data["note"],
            expected_gap=form.cleaned_data["expected_gap"],
            actor=request.user,
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("account_detail", pk=account.pk)

    messages.success(
        request,
        f"Adjustment booked into '{entry.bucket.name}' ({signed_eur(entry.amount)}).",
    )
    return redirect("account_detail", pk=account.pk)


# --- Buckets ---

@household_login_required
@require_http_methods(["GET", "POST"])
def bucket_create_view(request, account_pk=None):
    account = get_object_or_404(BankAccount, pk=account_pk) if account_pk else None
    if request.method == "POST":
        form = BucketForm(
            request.POST,
            include_account_pk=account.pk if account else None,
            show_account=account is None,
        )
        if form.is_valid():
            target_account = account or form.cleaned_data["bank_account"]
            try:
                bucket = services.create_bucket(
                    bank_account=target_account,
                    name=form.cleaned_data["name"],
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Bucket '{bucket.name}' created.")
                return redirect("account_detail", pk=target_account.pk)
    else:
        initial = {}
        preselect = request.GET.get("account")
        if preselect and account is None:
            initial["bank_account"] = preselect
        form = BucketForm(
            initial=initial,
            include_account_pk=account.pk if account else None,
            show_account=account is None,
        )
    return render(
        request,
        "web/bucket_form.html",
        {
            "form": form,
            "account": account,
            "title": f"New bucket in {account.name}" if account else "New bucket",
            "submit_label": "Create bucket",
        },
    )


@household_login_required
@require_http_methods(["GET"])
def bucket_detail_view(request, pk):
    bucket = get_object_or_404(Bucket.objects.select_related("bank_account"), pk=pk)
    balance = selectors.bucket_balance(bucket, currency=bucket.bank_account.currency)
    warnings = []
    if balance < 0:
        warnings.append("Overspending: bucket balance is negative.")
    trend_months = 12 if request.GET.get("months") == "12" else 6
    trend = insights.bucket_trend(
        bucket,
        months=trend_months,
        currency=bucket.bank_account.currency,
    )
    spending_chart = charts.build_bucket_spending_chart(
        trend["months"],
        average_spending=trend["average_monthly_spending"],
    )
    balance_chart = charts.build_bucket_balance_chart(trend["months"])
    history_rows = selectors.bucket_history_rows(bucket)
    return render(
        request,
        "web/bucket_detail.html",
        {
            "bucket": bucket,
            "account": bucket.bank_account,
            "balance": balance,
            "warnings": warnings,
            "can_delete": selectors.can_delete_bucket(bucket),
            "trend_months": trend_months,
            "trend": trend,
            "spending_chart": spending_chart,
            "balance_chart": balance_chart,
            "history_rows": history_rows,
        },
    )


@household_login_required
@require_http_methods(["GET", "POST"])
def bucket_rename_view(request, pk):
    bucket = get_object_or_404(Bucket.objects.select_related("bank_account"), pk=pk)
    if request.method == "POST":
        form = BucketForm(request.POST, show_account=False)
        if form.is_valid():
            try:
                services.rename_bucket(bucket, form.cleaned_data["name"])
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Bucket renamed to '{bucket.name}'.")
                return redirect("bucket_detail", pk=bucket.pk)
    else:
        form = BucketForm(initial={"name": bucket.name}, show_account=False)
    return render(
        request,
        "web/bucket_form.html",
        {
            "form": form,
            "bucket": bucket,
            "account": bucket.bank_account,
            "title": f"Rename {bucket.name}",
            "submit_label": "Save name",
        },
    )


@household_login_required
@require_POST
def bucket_archive_view(request, pk):
    bucket = get_object_or_404(Bucket, pk=pk)
    services.archive_bucket(bucket)
    messages.success(request, f"Bucket '{bucket.name}' archived.")
    return redirect("bucket_detail", pk=bucket.pk)


@household_login_required
@require_POST
def bucket_unarchive_view(request, pk):
    bucket = get_object_or_404(Bucket, pk=pk)
    services.unarchive_bucket(bucket)
    messages.success(request, f"Bucket '{bucket.name}' restored from archive.")
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "bucket_detail",
        pk=bucket.pk,
    )


@household_login_required
@require_POST
def bucket_delete_view(request, pk):
    bucket = get_object_or_404(Bucket.objects.select_related("bank_account"), pk=pk)
    account_pk = bucket.bank_account_id
    name = bucket.name
    try:
        services.delete_bucket(bucket)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return _safe_redirect(
            request,
            request.POST.get("next") or "",
            "bucket_detail",
            pk=bucket.pk,
        )
    messages.success(request, f"Bucket '{name}' deleted.")
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "account_detail",
        pk=account_pk,
    )


# --- External Transactions ---

@household_login_required
@require_http_methods(["GET", "POST"])
def transaction_create_view(request):
    preselect_bucket = request.GET.get("bucket")
    include_pks = []
    initial = {}
    if preselect_bucket and preselect_bucket.isdigit():
        include_pks.append(int(preselect_bucket))
        initial["bucket"] = int(preselect_bucket)

    if request.method == "POST":
        form = ExternalTransactionForm(request.POST, include_bucket_pks=include_pks)
        if form.is_valid():
            try:
                entry = services.record_external_entry(
                    bucket=form.cleaned_data["bucket"],
                    amount=form.signed_amount(),
                    label=form.cleaned_data["label"],
                    date=form.cleaned_data["date"],
                    note=form.cleaned_data["note"],
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Transaction '{entry.label}' recorded.")
                next_url = request.POST.get("next") or ""
                if next_url and url_has_allowed_host_and_scheme(
                    url=next_url,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    return redirect(next_url)
                return redirect("account_detail", pk=entry.bucket.bank_account_id)
    else:
        form = ExternalTransactionForm(initial=initial, include_bucket_pks=include_pks)

    return render(
        request,
        "web/transaction_form.html",
        {
            "form": form,
            "title": "New transaction",
            "submit_label": "Record transaction",
            "recent_labels": selectors.recent_external_labels(),
            "next": request.POST.get("next") or request.GET.get("next") or "",
        },
    )


@household_login_required
@require_http_methods(["GET", "POST"])
def transaction_edit_view(request, pk):
    entry = get_object_or_404(
        LedgerEntry.objects.select_related("bucket__bank_account", "created_by", "updated_by"),
        pk=pk,
        transfer_group__isnull=True,
    )
    if request.method == "POST":
        form = ExternalTransactionForm(
            request.POST,
            include_bucket_pks=(entry.bucket_id,),
        )
        if form.is_valid():
            try:
                services.update_external_entry(
                    entry,
                    bucket=form.cleaned_data["bucket"],
                    amount=form.signed_amount(),
                    label=form.cleaned_data["label"],
                    date=form.cleaned_data["date"],
                    note=form.cleaned_data["note"],
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Transaction '{entry.label}' updated.")
                return redirect("account_detail", pk=entry.bucket.bank_account_id)
    else:
        form = ExternalTransactionForm(
            initial={
                "direction": "income" if entry.amount > 0 else "expense",
                "bucket": entry.bucket_id,
                "amount": format_amount_input(entry.amount),
                "label": entry.label,
                "date": entry.date.isoformat(),
                "note": entry.note,
            },
            include_bucket_pks=(entry.bucket_id,),
        )

    return render(
        request,
        "web/transaction_form.html",
        {
            "form": form,
            "entry": entry,
            "recent_labels": selectors.recent_external_labels(),
            "title": f"Edit transaction: {entry.label}",
            "submit_label": "Save changes",
        },
    )


@household_login_required
@require_POST
def transaction_delete_view(request, pk):
    entry = get_object_or_404(
        LedgerEntry.objects.select_related("bucket"),
        pk=pk,
        transfer_group__isnull=True,
    )
    account_pk = entry.bucket.bank_account_id
    label = entry.label
    services.delete_external_entry(entry)
    messages.success(request, f"Transaction '{label}' deleted.")
    return redirect("account_detail", pk=account_pk)


# --- Internal Transfers ---

@household_login_required
@require_http_methods(["GET", "POST"])
def transfer_create_view(request):
    preselect_source = request.GET.get("source")
    include_pks = []
    initial = {}
    if preselect_source and preselect_source.isdigit():
        include_pks.append(int(preselect_source))
        initial["source"] = int(preselect_source)

    if request.method == "POST":
        form = TransferForm(request.POST, include_bucket_pks=include_pks)
        if form.is_valid():
            try:
                src, _ = services.transfer_between_buckets(
                    source=form.cleaned_data["source"],
                    destination=form.cleaned_data["destination"],
                    amount=form.cleaned_data["amount"],
                    date=form.cleaned_data["date"],
                    note=form.cleaned_data["note"],
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, "Transfer recorded.")
                next_url = request.POST.get("next") or ""
                if next_url and url_has_allowed_host_and_scheme(
                    url=next_url,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    return redirect(next_url)
                return redirect("account_detail", pk=src.bucket.bank_account_id)
    else:
        form = TransferForm(initial=initial, include_bucket_pks=include_pks)

    return render(
        request,
        "web/transfer_form.html",
        {
            "form": form,
            "title": "New transfer",
            "submit_label": "Record transfer",
            "next": request.POST.get("next") or request.GET.get("next") or "",
        },
    )


@household_login_required
@require_http_methods(["GET", "POST"])
def transfer_edit_view(request, transfer_group):
    try:
        transfer = selectors.transfer_read_model(transfer_group)
    except ValidationError:
        raise Http404("Transfer not found.")

    include_pks = (transfer["source_bucket"].pk, transfer["destination_bucket"].pk)
    if request.method == "POST":
        form = TransferForm(request.POST, include_bucket_pks=include_pks)
        if form.is_valid():
            try:
                src, _ = services.update_transfer(
                    transfer["transfer_group"],
                    source=form.cleaned_data["source"],
                    destination=form.cleaned_data["destination"],
                    amount=form.cleaned_data["amount"],
                    date=form.cleaned_data["date"],
                    note=form.cleaned_data["note"],
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, "Transfer updated.")
                return redirect("account_detail", pk=src.bucket.bank_account_id)
    else:
        form = TransferForm(
            initial={
                "source": transfer["source_bucket"].pk,
                "destination": transfer["destination_bucket"].pk,
                "amount": format_amount_input(transfer["amount"]),
                "date": transfer["date"].isoformat(),
                "note": transfer["note"],
            },
            include_bucket_pks=include_pks,
        )

    return render(
        request,
        "web/transfer_form.html",
        {
            "form": form,
            "transfer": transfer,
            "title": "Edit transfer",
            "submit_label": "Save transfer",
        },
    )


@household_login_required
@require_POST
def transfer_delete_view(request, transfer_group):
    try:
        transfer = selectors.transfer_read_model(transfer_group)
    except ValidationError:
        raise Http404("Transfer not found.")
    account_pk = transfer["source_bucket"].bank_account_id
    services.delete_transfer(transfer["transfer_group"])
    messages.success(request, "Transfer deleted.")
    return redirect("account_detail", pk=account_pk)


# --- On-Demand Templates ---

def _template_or_rule_bucket_pks(obj):
    return tuple(
        pk
        for pk in (obj.bucket_id, obj.source_bucket_id, obj.destination_bucket_id)
        if pk is not None
    )


def _template_or_rule_initial(obj):
    initial = {
        "name": obj.name,
        "kind": obj.kind,
        "amount": format_amount_input(obj.amount),
        "label": obj.label,
        "note": obj.note,
    }
    if obj.kind == "external":
        if hasattr(obj, "direction") and obj.direction:
            initial["direction"] = obj.direction
        else:
            initial["direction"] = "income" if (obj.amount is not None and obj.amount > 0) else "expense"
        initial["bucket"] = obj.bucket_id
    else:
        initial["direction"] = "expense"
        initial["source_bucket"] = obj.source_bucket_id
        initial["destination_bucket"] = obj.destination_bucket_id
    return initial


@household_login_required
@require_http_methods(["GET"])
def template_list_view(request):
    return render(
        request,
        "web/template_list.html",
        {"templates": selectors.list_templates()},
    )


@household_login_required
@require_http_methods(["GET", "POST"])
def template_create_view(request):
    if request.method == "POST":
        form = TemplateForm(request.POST)
        if form.is_valid():
            try:
                tpl = services.create_template(
                    name=form.cleaned_data["name"],
                    kind=form.cleaned_data["kind"],
                    direction=form.cleaned_data.get("direction", ""),
                    amount=form.signed_amount(),
                    bucket=form.cleaned_data.get("bucket"),
                    source_bucket=form.cleaned_data.get("source_bucket"),
                    destination_bucket=form.cleaned_data.get("destination_bucket"),
                    label=form.cleaned_data.get("label", ""),
                    note=form.cleaned_data.get("note", ""),
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Template '{tpl.name}' created.")
                return redirect("template_list")
    else:
        form = TemplateForm()
    return render(
        request,
        "web/template_form.html",
        {
            "form": form,
            "title": "New template",
            "submit_label": "Create template",
        },
    )


@household_login_required
@require_http_methods(["GET", "POST"])
def template_edit_view(request, pk):
    tpl = get_object_or_404(
        TransactionTemplate.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
            "created_by",
            "updated_by",
        ),
        pk=pk,
    )
    include_pks = _template_or_rule_bucket_pks(tpl)
    if request.method == "POST":
        form = TemplateForm(request.POST, include_bucket_pks=include_pks)
        if form.is_valid():
            try:
                services.update_template(
                    tpl,
                    name=form.cleaned_data["name"],
                    kind=form.cleaned_data["kind"],
                    direction=form.cleaned_data.get("direction", ""),
                    amount=form.signed_amount(),
                    bucket=form.cleaned_data.get("bucket"),
                    source_bucket=form.cleaned_data.get("source_bucket"),
                    destination_bucket=form.cleaned_data.get("destination_bucket"),
                    label=form.cleaned_data.get("label", ""),
                    note=form.cleaned_data.get("note", ""),
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Template '{tpl.name}' updated.")
                return redirect("template_list")
    else:
        form = TemplateForm(
            initial=_template_or_rule_initial(tpl),
            include_bucket_pks=include_pks,
        )
    return render(
        request,
        "web/template_form.html",
        {
            "form": form,
            "template": tpl,
            "title": f"Edit template: {tpl.name}",
            "submit_label": "Save template",
        },
    )


@household_login_required
@require_POST
def template_delete_view(request, pk):
    tpl = get_object_or_404(TransactionTemplate, pk=pk)
    name = tpl.name
    services.delete_template(tpl)
    messages.success(request, f"Template '{name}' deleted.")
    return redirect("template_list")


@household_login_required
@require_http_methods(["GET", "POST"])
def template_run_view(request, pk):
    tpl = get_object_or_404(
        TransactionTemplate.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
        ),
        pk=pk,
    )
    include_pks = _template_or_rule_bucket_pks(tpl)
    is_external = tpl.kind == TransactionTemplate.KIND_EXTERNAL
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    safe_next = (
        next_url
        if next_url
        and url_has_allowed_host_and_scheme(
            url=next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        )
        else ""
    )

    if request.method == "POST":
        if is_external:
            form = ExternalTransactionForm(request.POST, include_bucket_pks=include_pks)
            if form.is_valid():
                try:
                    entry = services.execute_template(
                        tpl,
                        bucket=form.cleaned_data["bucket"],
                        amount=form.signed_amount(),
                        label=form.cleaned_data["label"],
                        date=form.cleaned_data["date"],
                        note=form.cleaned_data["note"],
                        actor=request.user,
                    )
                except ValidationError as exc:
                    _attach_validation_errors(form, exc)
                else:
                    messages.success(
                        request,
                        f"Booked transaction '{entry.label}' from template '{tpl.name}'.",
                    )
                    return _safe_redirect(
                        request,
                        next_url,
                        "account_detail",
                        pk=entry.bucket.bank_account_id,
                    )
        else:
            form = TransferForm(request.POST, include_bucket_pks=include_pks)
            if form.is_valid():
                try:
                    src, _ = services.execute_template(
                        tpl,
                        source_bucket=form.cleaned_data["source"],
                        destination_bucket=form.cleaned_data["destination"],
                        amount=form.cleaned_data["amount"],
                        date=form.cleaned_data["date"],
                        note=form.cleaned_data["note"],
                        actor=request.user,
                    )
                except ValidationError as exc:
                    _attach_validation_errors(form, exc)
                else:
                    messages.success(
                        request,
                        f"Booked transfer from template '{tpl.name}'.",
                    )
                    return _safe_redirect(
                        request,
                        next_url,
                        "account_detail",
                        pk=src.bucket.bank_account_id,
                    )
    else:
        today_iso = timezone.now().date().isoformat()
        if is_external:
            form = ExternalTransactionForm(
                initial={
                    "direction": tpl.direction or ("income" if (tpl.amount is not None and tpl.amount > 0) else "expense"),
                    "bucket": tpl.bucket_id,
                    "amount": format_amount_input(tpl.amount),
                    "label": tpl.label,
                    "date": today_iso,
                    "note": tpl.note,
                },
                include_bucket_pks=include_pks,
            )
        else:
            form = TransferForm(
                initial={
                    "source": tpl.source_bucket_id,
                    "destination": tpl.destination_bucket_id,
                    "amount": format_amount_input(tpl.amount),
                    "date": today_iso,
                    "note": tpl.note,
                },
                include_bucket_pks=include_pks,
            )

    return render(
        request,
        "web/template_run.html",
        {
            "template": tpl,
            "form": form,
            "is_external": is_external,
            "next": safe_next,
        },
    )


# --- Recurring Rules ---

def _parse_scheduled_date(raw_date):
    try:
        return date_type.fromisoformat(raw_date)
    except ValueError:
        raise Http404("Invalid scheduled date.")


@household_login_required
@require_http_methods(["GET"])
def recurring_list_view(request):
    rules_data = selectors.list_recurring_rules()
    due_items = selectors.due_manual_occurrences()
    return render(
        request,
        "web/recurring_list.html",
        {
            "due_items": due_items,
            "active_rules": rules_data["active_rules"],
            "inactive_rules": rules_data["inactive_rules"],
        },
    )


@household_login_required
@require_http_methods(["GET", "POST"])
def recurring_create_view(request):
    if request.method == "POST":
        form = RecurringRuleForm(request.POST)
        if form.is_valid():
            try:
                rule = services.create_recurring_rule(
                    name=form.cleaned_data["name"],
                    kind=form.cleaned_data["kind"],
                    amount=form.signed_amount(),
                    frequency=form.cleaned_data["frequency"],
                    monthly_day_rule=form.cleaned_data["monthly_day_rule"],
                    start_date=form.cleaned_data["start_date"],
                    end_date=form.cleaned_data.get("end_date"),
                    posting_mode=form.cleaned_data["posting_mode"],
                    is_active=bool(form.cleaned_data.get("is_active")),
                    bucket=form.cleaned_data.get("bucket"),
                    source_bucket=form.cleaned_data.get("source_bucket"),
                    destination_bucket=form.cleaned_data.get("destination_bucket"),
                    label=form.cleaned_data.get("label", ""),
                    note=form.cleaned_data.get("note", ""),
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(request, f"Recurring rule '{rule.name}' created.")
                return redirect("recurring_detail", pk=rule.pk)
    else:
        form = RecurringRuleForm()
    return render(
        request,
        "web/recurring_form.html",
        {
            "form": form,
            "title": "New recurring rule",
            "submit_label": "Create rule",
        },
    )


@household_login_required
@require_http_methods(["GET"])
def recurring_detail_view(request, pk):
    rule = get_object_or_404(
        RecurringRule.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
            "created_by",
            "updated_by",
        ),
        pk=pk,
    )
    detail = selectors.recurring_rule_detail(rule)
    return render(request, "web/recurring_detail.html", detail)


@household_login_required
@require_http_methods(["GET", "POST"])
def recurring_edit_view(request, pk):
    rule = get_object_or_404(
        RecurringRule.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
            "created_by",
            "updated_by",
        ),
        pk=pk,
    )
    include_pks = _template_or_rule_bucket_pks(rule)
    if request.method == "POST":
        form = RecurringRuleForm(request.POST, include_bucket_pks=include_pks)
        if form.is_valid():
            try:
                services.update_recurring_rule(
                    rule,
                    name=form.cleaned_data["name"],
                    kind=form.cleaned_data["kind"],
                    amount=form.signed_amount(),
                    frequency=form.cleaned_data["frequency"],
                    monthly_day_rule=form.cleaned_data["monthly_day_rule"],
                    start_date=form.cleaned_data["start_date"],
                    end_date=form.cleaned_data.get("end_date"),
                    posting_mode=form.cleaned_data["posting_mode"],
                    is_active=bool(form.cleaned_data.get("is_active")),
                    bucket=form.cleaned_data.get("bucket"),
                    source_bucket=form.cleaned_data.get("source_bucket"),
                    destination_bucket=form.cleaned_data.get("destination_bucket"),
                    label=form.cleaned_data.get("label", ""),
                    note=form.cleaned_data.get("note", ""),
                    actor=request.user,
                )
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(
                    request,
                    f"Recurring rule '{rule.name}' updated (applies to future runs only).",
                )
                return redirect("recurring_detail", pk=rule.pk)
    else:
        initial = _template_or_rule_initial(rule)
        initial.update(
            {
                "frequency": rule.frequency,
                "monthly_day_rule": rule.monthly_day_rule,
                "start_date": rule.start_date.isoformat(),
                "end_date": rule.end_date.isoformat() if rule.end_date else "",
                "posting_mode": rule.posting_mode,
                "is_active": rule.is_active,
            }
        )
        form = RecurringRuleForm(initial=initial, include_bucket_pks=include_pks)
    return render(
        request,
        "web/recurring_form.html",
        {
            "form": form,
            "rule": rule,
            "title": f"Edit rule: {rule.name}",
            "submit_label": "Save changes",
        },
    )


@household_login_required
@require_POST
def recurring_toggle_active_view(request, pk):
    rule = get_object_or_404(RecurringRule, pk=pk)
    if rule.is_active:
        services.pause_recurring_rule(rule, actor=request.user)
        messages.success(request, f"Recurring rule '{rule.name}' paused.")
    else:
        services.resume_recurring_rule(rule, actor=request.user)
        messages.success(request, f"Recurring rule '{rule.name}' resumed.")
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "recurring_detail",
        pk=rule.pk,
    )


@household_login_required
@require_POST
def recurring_delete_view(request, pk):
    rule = get_object_or_404(RecurringRule, pk=pk)
    name = rule.name
    services.delete_recurring_rule(rule)
    messages.success(
        request,
        f"Recurring rule '{name}' deleted. Previously posted entries were kept.",
    )
    return redirect("recurring_list")


@household_login_required
@require_POST
def recurring_occurrence_post_view(request, pk, scheduled_date):
    rule = get_object_or_404(RecurringRule, pk=pk)
    target_date = _parse_scheduled_date(scheduled_date)
    try:
        _, created = services.post_recurring_occurrence(
            rule,
            scheduled_date=target_date,
            trigger=RecurringOccurrence.TRIGGER_MANUAL,
            actor=request.user,
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        if created:
            messages.success(
                request,
                f"Posted '{rule.name}' for {target_date.isoformat()}.",
            )
        else:
            messages.info(
                request,
                f"'{rule.name}' for {target_date.isoformat()} was already posted.",
            )
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "recurring_list",
    )


@household_login_required
@require_POST
def recurring_occurrence_skip_view(request, pk, scheduled_date):
    rule = get_object_or_404(RecurringRule, pk=pk)
    target_date = _parse_scheduled_date(scheduled_date)
    try:
        _, created = services.skip_recurring_occurrence(
            rule,
            scheduled_date=target_date,
            actor=request.user,
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        if created:
            messages.success(
                request,
                f"Skipped '{rule.name}' for {target_date.isoformat()}. Future runs remain scheduled.",
            )
        else:
            messages.info(
                request,
                f"'{rule.name}' for {target_date.isoformat()} was already skipped.",
            )
    return _safe_redirect(
        request,
        request.POST.get("next") or "",
        "recurring_list",
    )


# --- Display Timezone Settings ---

@household_login_required
@require_http_methods(["GET", "POST"])
def settings_view(request):
    current_tz = services.get_display_timezone()
    if request.method == "POST":
        form = DisplayTimezoneForm(request.POST)
        if form.is_valid():
            try:
                services.set_display_timezone(form.cleaned_data["timezone"])
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            else:
                messages.success(
                    request,
                    f"Display timezone updated to {form.cleaned_data['timezone']}.",
                )
                return redirect("settings")
    else:
        form = DisplayTimezoneForm(initial={"timezone": current_tz})

    now_utc = timezone.now()
    return render(
        request,
        "web/settings.html",
        {
            "form": form,
            "current_timezone": current_tz,
            "now_utc": now_utc,
            "is_household_admin": _is_household_admin(request.user),
        },
    )


# --- Data Exports & Backups ---

def _export_utc_stamp():
    return datetime.now(datetime_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


@household_login_required
@require_http_methods(["GET"])
def export_json_view(request):
    stamp = _export_utc_stamp()
    payload_bytes = exports.export_ledger_json_bytes()
    response = HttpResponse(
        payload_bytes,
        content_type="application/json; charset=utf-8",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="peculium-export-{stamp}.json"'
    )
    response["Cache-Control"] = "no-store"
    return response


@household_login_required
@require_http_methods(["GET"])
def export_csv_view(request):
    stamp = _export_utc_stamp()
    dataset = (request.GET.get("dataset") or "entries").strip().lower()
    if dataset == "entries":
        content = exports.export_entries_csv().encode("utf-8")
        content_type = "text/csv; charset=utf-8"
        filename = f"peculium-entries-{stamp}.csv"
    elif dataset == "snapshots":
        content = exports.export_snapshots_csv().encode("utf-8")
        content_type = "text/csv; charset=utf-8"
        filename = f"peculium-snapshots-{stamp}.csv"
    elif dataset == "bundle":
        content = exports.export_csv_bundle_zip()
        content_type = "application/zip"
        filename = f"peculium-csv-bundle-{stamp}.zip"
    else:
        return HttpResponse(
            "Invalid export dataset.",
            status=400,
            content_type="text/plain; charset=utf-8",
        )
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"
    return response


@household_admin_required
@require_POST
def backup_download_view(request):
    stamp = _export_utc_stamp()
    filename = f"peculium-backup-{stamp}.sqlite3"
    tmpdir = tempfile.mkdtemp(prefix="peculium-web-backup-")
    backup_path = Path(tmpdir) / filename
    try:
        result = backups.create_sqlite_backup(output_path=backup_path, verify=True)
    except backups.BackupError as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        messages.error(request, str(exc))
        return redirect("settings")

    def _stream_and_cleanup():
        try:
            with open(result["path"], "rb") as handle:
                while chunk := handle.read(65536):
                    yield chunk
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    response = StreamingHttpResponse(
        _stream_and_cleanup(),
        content_type="application/vnd.sqlite3",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Content-Length"] = str(result["size_bytes"])
    response["Cache-Control"] = "no-store"
    return response


# --- Budget Insights, Trends, Search & Archive ---

@household_login_required
@require_http_methods(["GET"])
def insights_view(request):
    form = InsightsFilterForm(request.GET or None)
    preset = "month"
    month_param = None
    start_param = None
    end_param = None
    trend_months = 6
    selected_bucket = None
    filter_errors = []

    if form.is_bound:
        if form.is_valid():
            preset = form.cleaned_data.get("preset") or "month"
            month_param = form.cleaned_data.get("month") or None
            start_param = form.cleaned_data.get("start_date")
            end_param = form.cleaned_data.get("end_date")
            trend_months = form.cleaned_data.get("trend_months") or 6
            selected_bucket = form.cleaned_data.get("bucket")
        else:
            for field_errors in form.errors.values():
                filter_errors.extend(field_errors)

    try:
        period = insights.resolve_period(
            preset,
            month=month_param,
            start_date=start_param,
            end_date=end_param,
        )
    except ValidationError as exc:
        filter_errors.extend(exc.messages)
        period = insights.resolve_period("month")

    summary = insights.period_summary(
        period["start_date"],
        period["end_date"],
        currency="EUR",
        compare_start=period["compare_start"],
        compare_end=period["compare_end"],
    )

    end_month = (period["end_date"].year, period["end_date"].month)
    cashflow = insights.monthly_cashflow_trend(
        end_month=end_month,
        months=trend_months,
        currency="EUR",
    )
    cashflow_chart = charts.build_cashflow_chart(cashflow["months"])

    if selected_bucket is None:
        if summary["bucket_breakdown"]:
            selected_bucket = summary["bucket_breakdown"][0]["bucket"]
        else:
            selected_bucket = (
                Bucket.objects.filter(bank_account__currency="EUR")
                .select_related("bank_account")
                .order_by("archived", "bank_account__name", "name", "pk")
                .first()
            )

    bucket_trend_data = None
    bucket_spending_chart = None
    bucket_balance_chart = None
    if selected_bucket is not None:
        bucket_trend_data = insights.bucket_trend(
            selected_bucket,
            end_month=end_month,
            months=trend_months,
            currency="EUR",
        )
        bucket_spending_chart = charts.build_bucket_spending_chart(
            bucket_trend_data["months"],
            average_spending=bucket_trend_data["average_monthly_spending"],
        )
        bucket_balance_chart = charts.build_bucket_balance_chart(
            bucket_trend_data["months"]
        )

    all_buckets = list(
        Bucket.objects.filter(bank_account__currency="EUR")
        .select_related("bank_account")
        .order_by("archived", "bank_account__name", "name", "pk")
    )

    # Preserve trend_months and bucket across preset/month navigation links.
    base_params = {"trend_months": str(trend_months)}
    if request.GET.get("bucket") and selected_bucket is not None:
        base_params["bucket"] = str(selected_bucket.pk)

    prev_month_url = None
    next_month_url = None
    if period["preset"] == "month":
        prev_month_url = f"{reverse('insights')}?{urlencode({**base_params, 'preset': 'month', 'month': period['prev_month']})}"
        next_month_url = f"{reverse('insights')}?{urlencode({**base_params, 'preset': 'month', 'month': period['next_month']})}"

    preset_links = []
    for value, label in (
        ("month", "Month"),
        ("last_3m", "3M"),
        ("last_6m", "6M"),
        ("last_12m", "12M"),
        ("ytd", "YTD"),
        ("custom", "Custom"),
    ):
        link_params = {**base_params, "preset": value}
        if value == "custom":
            link_params["start_date"] = period["start_date"].isoformat()
            link_params["end_date"] = period["end_date"].isoformat()
        elif value == "month" and period["month_str"]:
            link_params["month"] = period["month_str"]
        preset_links.append(
            {
                "value": value,
                "label": label,
                "active": period["preset"] == value,
                "url": f"{reverse('insights')}?{urlencode(link_params)}",
            }
        )

    trend_window_links = []
    for window in (6, 12):
        w_params = {"preset": period["preset"], "trend_months": str(window)}
        if period["preset"] == "month" and period["month_str"]:
            w_params["month"] = period["month_str"]
        elif period["preset"] == "custom":
            w_params["start_date"] = period["start_date"].isoformat()
            w_params["end_date"] = period["end_date"].isoformat()
        if request.GET.get("bucket") and selected_bucket is not None:
            w_params["bucket"] = str(selected_bucket.pk)
        trend_window_links.append(
            {
                "months": window,
                "label": f"{window}m",
                "active": trend_months == window,
                "url": f"{reverse('insights')}?{urlencode(w_params)}",
            }
        )

    return render(
        request,
        "web/insights.html",
        {
            "form": form,
            "filter_errors": filter_errors,
            "period": period,
            "summary": summary,
            "cashflow": cashflow,
            "cashflow_chart": cashflow_chart,
            "selected_bucket": selected_bucket,
            "all_buckets": all_buckets,
            "bucket_trend": bucket_trend_data,
            "bucket_spending_chart": bucket_spending_chart,
            "bucket_balance_chart": bucket_balance_chart,
            "trend_months": trend_months,
            "preset_links": preset_links,
            "trend_window_links": trend_window_links,
            "prev_month_url": prev_month_url,
            "next_month_url": next_month_url,
            "base_params": base_params,
        },
    )


@household_login_required
@require_http_methods(["GET"])
def transaction_search_view(request):
    form = TransactionSearchForm(request.GET or None)
    filter_errors = []
    has_active_filters = False

    if form.is_bound and not form.is_valid():
        for field_errors in form.errors.values():
            filter_errors.extend(field_errors)
        result = {
            "currency": "EUR",
            "rows": [],
            "summary": {
                "total_count": 0,
                "external_count": 0,
                "transfer_count": 0,
                "external_income": Decimal("0.00"),
                "external_spending": Decimal("0.00"),
                "net_external": Decimal("0.00"),
            },
        }
        has_active_filters = True
    else:
        cleaned = form.cleaned_data if form.is_bound else {}
        q = cleaned.get("q") or ""
        account = cleaned.get("account")
        bucket = cleaned.get("bucket")
        entry_type = cleaned.get("entry_type") or "all"
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        created_by = cleaned.get("user")
        archive_scope = cleaned.get("archive_scope") or "all"
        has_active_filters = any(
            [
                bool(q),
                account is not None,
                bucket is not None,
                entry_type != "all",
                date_from is not None,
                date_to is not None,
                created_by is not None,
                archive_scope != "all",
            ]
        )
        result = insights.search_ledger_entries(
            q=q,
            account=account,
            bucket=bucket,
            entry_type=entry_type,
            date_from=date_from,
            date_to=date_to,
            user=created_by,
            archive_scope=archive_scope,
            currency="EUR",
        )

    paginator = Paginator(result["rows"], 50)
    page_obj = paginator.get_page(request.GET.get("page"))

    query_params = request.GET.copy()
    query_params.pop("page", None)
    querystring_no_page = query_params.urlencode()

    context = {
        "form": form,
        "filter_errors": filter_errors,
        "has_active_filters": has_active_filters,
        "summary": result["summary"],
        "page_obj": page_obj,
        "querystring_no_page": querystring_no_page,
    }
    if request.headers.get("HX-Request") == "true":
        return render(request, "web/partials/transaction_search_results.html", context)
    return render(request, "web/transaction_search.html", context)


@household_login_required
@require_http_methods(["GET"])
def archive_view(request):
    archive = selectors.archive_read_model(currency="EUR")
    return render(request, "web/archive.html", {"archive": archive})


# --- PWA Manifest, Service Worker & Quick Entry ---

_PWA_SW_REVISION = "v1-0-0"


def _pwa_version():
    try:
        return importlib_metadata.version("peculium")
    except importlib_metadata.PackageNotFoundError:
        return "1.0.0"


def _pwa_static_urls():
    return {
        "css": static("css/peculium.css"),
        "htmx": static("vendor/htmx.min.js"),
        "alpine": static("vendor/alpine.min.js"),
        "pwa_js": static("js/pwa.js"),
        "icon_svg": static("icons/icon.svg"),
        "icon_192": static("icons/icon-192.png"),
        "icon_512": static("icons/icon-512.png"),
        "icon_maskable_512": static("icons/icon-maskable-512.png"),
        "apple_touch_icon": static("icons/apple-touch-icon.png"),
        "offline": static("pwa/offline.html"),
    }


@require_http_methods(["GET"])
def pwa_manifest_view(request):
    assets = _pwa_static_urls()
    manifest = {
        "id": "/",
        "name": "Peculium",
        "short_name": "Peculium",
        "description": "Household bank, money, and budget manager with accounts and virtual buckets.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f8fafc",
        "theme_color": "#047857",
        "icons": [
            {
                "src": assets["icon_192"],
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": assets["icon_512"],
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": assets["icon_maskable_512"],
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
        "shortcuts": [
            {
                "name": "Quick entry",
                "short_name": "Quick",
                "description": "Record a routine expense or income quickly.",
                "url": reverse("quick_entry"),
                "icons": [
                    {
                        "src": assets["icon_192"],
                        "sizes": "192x192",
                        "type": "image/png",
                    }
                ],
            },
            {
                "name": "New transfer",
                "short_name": "Transfer",
                "description": "Move money between two budget buckets.",
                "url": f"{reverse('quick_entry')}?tab=transfer",
                "icons": [
                    {
                        "src": assets["icon_192"],
                        "sizes": "192x192",
                        "type": "image/png",
                    }
                ],
            },
            {
                "name": "Templates",
                "short_name": "Templates",
                "description": "Launch a saved on-demand template.",
                "url": f"{reverse('quick_entry')}?tab=templates",
                "icons": [
                    {
                        "src": assets["icon_192"],
                        "sizes": "192x192",
                        "type": "image/png",
                    }
                ],
            },
        ],
    }
    response = HttpResponse(
        json.dumps(manifest, indent=2),
        content_type="application/manifest+json; charset=utf-8",
    )
    response["Cache-Control"] = "no-cache"
    return response


@require_http_methods(["GET"])
def service_worker_view(request):
    assets = _pwa_static_urls()
    precache_urls = list(assets.values())
    digest = hashlib.sha256(
        json.dumps(
            {"rev": _PWA_SW_REVISION, "urls": precache_urls},
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:12]
    cache_name = f"peculium-static-v{_pwa_version()}-{digest}"
    response = render(
        request,
        "web/pwa/sw.js",
        {
            "cache_name_json": json.dumps(cache_name),
            "precache_urls_json": json.dumps(precache_urls),
            "offline_url_json": json.dumps(assets["offline"]),
        },
        content_type="application/javascript; charset=utf-8",
    )
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


@household_login_required
@require_http_methods(["GET", "POST"])
def quick_entry_view(request):
    valid_tabs = {"expense", "transfer", "templates"}
    raw_tab = (request.GET.get("tab") or "expense").strip().lower()
    active_tab = raw_tab if raw_tab in valid_tabs else "expense"
    next_url = request.POST.get("next") or request.GET.get("next") or ""

    today_iso = timezone.now().date().isoformat()
    tx_initial = {"direction": "expense", "date": today_iso}
    raw_dir = (request.GET.get("direction") or "").strip().lower()
    if raw_dir in ("expense", "income"):
        tx_initial["direction"] = raw_dir
    raw_bucket = request.GET.get("bucket") or ""
    if raw_bucket.isdigit():
        tx_initial["bucket"] = int(raw_bucket)

    tr_initial = {"date": today_iso}
    raw_source = request.GET.get("source") or ""
    if raw_source.isdigit():
        tr_initial["source"] = int(raw_source)
    raw_dest = request.GET.get("destination") or ""
    if raw_dest.isdigit():
        tr_initial["destination"] = int(raw_dest)

    tx_form = ExternalTransactionForm(prefix="tx", initial=tx_initial)
    tr_form = TransferForm(prefix="tr", initial=tr_initial)
    tx_details_open = False
    tr_details_open = False

    if request.method == "POST":
        quick_kind = (request.POST.get("quick_kind") or "external").strip().lower()
        after = (request.POST.get("after") or "done").strip().lower()

        if quick_kind == "transfer":
            active_tab = "transfer"
            tr_form = TransferForm(request.POST, prefix="tr")
            if tr_form.is_valid():
                try:
                    src, _ = services.transfer_between_buckets(
                        source=tr_form.cleaned_data["source"],
                        destination=tr_form.cleaned_data["destination"],
                        amount=tr_form.cleaned_data["amount"],
                        date=tr_form.cleaned_data["date"],
                        note=tr_form.cleaned_data["note"],
                        actor=request.user,
                    )
                except ValidationError as exc:
                    _attach_validation_errors(tr_form, exc)
                else:
                    messages.success(request, "Transfer recorded.")
                    if after == "another":
                        params = urlencode(
                            {
                                "tab": "transfer",
                                "source": tr_form.cleaned_data["source"].pk,
                                "destination": tr_form.cleaned_data["destination"].pk,
                            }
                        )
                        return redirect(f"{reverse('quick_entry')}?{params}")
                    return _safe_redirect(
                        request,
                        next_url,
                        "account_detail",
                        pk=src.bucket.bank_account_id,
                    )
            tr_details_open = bool(tr_form["date"].errors or tr_form["note"].errors)
        else:
            active_tab = "expense"
            tx_form = ExternalTransactionForm(request.POST, prefix="tx")
            if tx_form.is_valid():
                try:
                    entry = services.record_external_entry(
                        bucket=tx_form.cleaned_data["bucket"],
                        amount=tx_form.signed_amount(),
                        label=tx_form.cleaned_data["label"],
                        date=tx_form.cleaned_data["date"],
                        note=tx_form.cleaned_data["note"],
                        actor=request.user,
                    )
                except ValidationError as exc:
                    _attach_validation_errors(tx_form, exc)
                else:
                    messages.success(request, f"Transaction '{entry.label}' recorded.")
                    if after == "another":
                        params = urlencode(
                            {
                                "tab": "expense",
                                "bucket": entry.bucket_id,
                                "direction": tx_form.cleaned_data["direction"],
                            }
                        )
                        return redirect(f"{reverse('quick_entry')}?{params}")
                    return _safe_redirect(
                        request,
                        next_url,
                        "account_detail",
                        pk=entry.bucket.bank_account_id,
                    )
            tx_details_open = bool(tx_form["date"].errors or tx_form["note"].errors)

    active_buckets_qs = tx_form.fields["bucket"].queryset
    has_active_buckets = active_buckets_qs.exists()
    active_bucket_count = active_buckets_qs.count()

    # Keep a quick default bucket selected on GET if none was specified.
    if request.method == "GET" and has_active_buckets and "bucket" not in tx_initial:
        first_bucket = active_buckets_qs.first()
        if first_bucket is not None:
            tx_form.initial["bucket"] = first_bucket.pk

    templates = selectors.list_templates()
    recent_labels = selectors.recent_external_labels()
    template_next = f"{reverse('quick_entry')}?tab=templates"

    return render(
        request,
        "web/quick_entry.html",
        {
            "active_tab": active_tab,
            "tx_form": tx_form,
            "tr_form": tr_form,
            "tx_details_open": tx_details_open,
            "tr_details_open": tr_details_open,
            "has_active_buckets": has_active_buckets,
            "active_bucket_count": active_bucket_count,
            "templates": templates,
            "template_next": template_next,
            "recent_labels": recent_labels,
            "next": next_url,
        },
    )
