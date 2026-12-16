from django.conf import settings
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from messaging.webhook import webhook

api_v1: list[URLPattern | URLResolver] = [
    path("messaging/events", webhook),
    path("", include("messaging.urls")),
    path("", include("core.urls")),
    path("", include("tenants.urls")),
    path("", include("accounts.urls")),
    path("", include("catalog.urls")),
    path("", include("scheduling.urls")),
]

if settings.API_DOCS_ENABLED:
    api_v1 += [
        path("schema", SpectacularAPIView.as_view(), name="schema"),
        path("docs", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    ]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include(api_v1)),
]
