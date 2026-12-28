from django.contrib import admin
from django.urls import include, path

from peculium.views import health_view

urlpatterns = [
    path("health/", health_view, name="health"),
    path("admin/", admin.site.urls),
    path("", include("web.urls")),
]
