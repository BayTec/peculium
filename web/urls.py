from django.urls import path

from web import views

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    # PWA manifest & service worker (public, root scope)
    path("manifest.webmanifest", views.pwa_manifest_view, name="pwa_manifest"),
    path("sw.js", views.service_worker_view, name="service_worker"),
    # Setup & Auth
    path("setup/", views.setup_view, name="setup"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    # Quick entry (mobile-first routine booking flow)
    path("quick/", views.quick_entry_view, name="quick_entry"),
    # Household user management
    path("household/users/", views.household_users_view, name="household_users"),
    path("household/users/new/", views.household_user_create_view, name="household_user_create"),
    path(
        "household/users/<int:pk>/password/",
        views.household_user_password_view,
        name="household_user_password",
    ),
    path(
        "household/users/<int:pk>/toggle-active/",
        views.household_user_toggle_active_view,
        name="household_user_toggle_active",
    ),
    path(
        "household/users/<int:pk>/toggle-admin/",
        views.household_user_toggle_admin_view,
        name="household_user_toggle_admin",
    ),
    # Accounts
    path("accounts/new/", views.account_create_view, name="account_create"),
    path("accounts/<int:pk>/", views.account_detail_view, name="account_detail"),
    path("accounts/<int:pk>/rename/", views.account_rename_view, name="account_rename"),
    path("accounts/<int:pk>/archive/", views.account_archive_view, name="account_archive"),
    path("accounts/<int:pk>/unarchive/", views.account_unarchive_view, name="account_unarchive"),
    path("accounts/<int:pk>/delete/", views.account_delete_view, name="account_delete"),
    path("accounts/<int:pk>/snapshots/", views.account_snapshots_view, name="account_snapshots"),
    path(
        "accounts/<int:pk>/snapshots/new/",
        views.account_snapshot_create_view,
        name="account_snapshot_create",
    ),
    path(
        "accounts/<int:account_pk>/snapshots/<int:snapshot_pk>/delete/",
        views.account_snapshot_delete_view,
        name="account_snapshot_delete",
    ),
    path(
        "accounts/<int:account_pk>/snapshots/<int:snapshot_pk>/revert/",
        views.account_snapshot_revert_view,
        name="account_snapshot_revert",
    ),
    path(
        "accounts/<int:pk>/adjust-gap/",
        views.account_adjust_gap_view,
        name="account_adjust_gap",
    ),
    path(
        "accounts/<int:account_pk>/buckets/new/",
        views.bucket_create_view,
        name="account_bucket_create",
    ),
    # Buckets
    path("buckets/new/", views.bucket_create_view, name="bucket_create"),
    path("buckets/<int:pk>/", views.bucket_detail_view, name="bucket_detail"),
    path("buckets/<int:pk>/rename/", views.bucket_rename_view, name="bucket_rename"),
    path("buckets/<int:pk>/archive/", views.bucket_archive_view, name="bucket_archive"),
    path("buckets/<int:pk>/unarchive/", views.bucket_unarchive_view, name="bucket_unarchive"),
    path("buckets/<int:pk>/delete/", views.bucket_delete_view, name="bucket_delete"),
    # External transactions
    path("transactions/", views.transaction_search_view, name="transaction_search"),
    path("transactions/new/", views.transaction_create_view, name="transaction_create"),
    path("transactions/<int:pk>/edit/", views.transaction_edit_view, name="transaction_edit"),
    path("transactions/<int:pk>/delete/", views.transaction_delete_view, name="transaction_delete"),
    # Internal transfers
    path("transfers/new/", views.transfer_create_view, name="transfer_create"),
    path("transfers/<uuid:transfer_group>/edit/", views.transfer_edit_view, name="transfer_edit"),
    path(
        "transfers/<uuid:transfer_group>/delete/",
        views.transfer_delete_view,
        name="transfer_delete",
    ),
    # Templates
    path("templates/", views.template_list_view, name="template_list"),
    path("templates/new/", views.template_create_view, name="template_create"),
    path("templates/<int:pk>/edit/", views.template_edit_view, name="template_edit"),
    path("templates/<int:pk>/delete/", views.template_delete_view, name="template_delete"),
    path("templates/<int:pk>/run/", views.template_run_view, name="template_run"),
    # Recurring rules
    path("recurring/", views.recurring_list_view, name="recurring_list"),
    path("recurring/new/", views.recurring_create_view, name="recurring_create"),
    path("recurring/<int:pk>/", views.recurring_detail_view, name="recurring_detail"),
    path("recurring/<int:pk>/edit/", views.recurring_edit_view, name="recurring_edit"),
    path(
        "recurring/<int:pk>/toggle-active/",
        views.recurring_toggle_active_view,
        name="recurring_toggle_active",
    ),
    path("recurring/<int:pk>/delete/", views.recurring_delete_view, name="recurring_delete"),
    path(
        "recurring/<int:pk>/occurrences/<str:scheduled_date>/post/",
        views.recurring_occurrence_post_view,
        name="recurring_occurrence_post",
    ),
    path(
        "recurring/<int:pk>/occurrences/<str:scheduled_date>/skip/",
        views.recurring_occurrence_skip_view,
        name="recurring_occurrence_skip",
    ),
    # Insights & Archive
    path("insights/", views.insights_view, name="insights"),
    path("archive/", views.archive_view, name="archive"),
    # Settings, Exports & Backups
    path("settings/", views.settings_view, name="settings"),
    path("settings/backup/download/", views.backup_download_view, name="backup_download"),
    path("exports/json/", views.export_json_view, name="export_json"),
    path("exports/csv/", views.export_csv_view, name="export_csv"),
]
