from ledger import selectors, services


def ui_context(request):
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        return {
            "display_timezone": services.get_display_timezone(),
            "due_manual_count": selectors.due_manual_count(),
        }
    return {
        "display_timezone": "UTC",
        "due_manual_count": 0,
    }
