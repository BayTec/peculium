from ledger import selectors, services

_NAV_GROUPS = {
    "dashboard": "dashboard",
    "account_create": "dashboard",
    "account_detail": "dashboard",
    "account_rename": "dashboard",
    "account_snapshots": "dashboard",
    "account_snapshot_create": "dashboard",
    "account_bucket_create": "dashboard",
    "bucket_create": "dashboard",
    "bucket_detail": "dashboard",
    "bucket_rename": "dashboard",
    "insights": "insights",
    "transaction_search": "history",
    "transaction_create": "quick",
    "transaction_edit": "history",
    "transfer_create": "quick",
    "transfer_edit": "history",
    "quick_entry": "quick",
    "template_list": "templates",
    "template_create": "templates",
    "template_edit": "templates",
    "template_run": "templates",
    "recurring_list": "recurring",
    "recurring_create": "recurring",
    "recurring_detail": "recurring",
    "recurring_edit": "recurring",
    "archive": "archive",
    "settings": "settings",
    "household_users": "household",
    "household_user_create": "household",
    "household_user_password": "household",
}


def ui_context(request):
    resolver_match = getattr(request, "resolver_match", None)
    url_name = getattr(resolver_match, "url_name", None)
    active_nav = _NAV_GROUPS.get(url_name, "")
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        return {
            "display_timezone": services.get_display_timezone(),
            "due_manual_count": selectors.due_manual_count(),
            "active_nav": active_nav,
        }
    return {
        "display_timezone": "UTC",
        "due_manual_count": 0,
        "active_nav": active_nav,
    }
