"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from community import views as community_views

urlpatterns = [
    path("manifest.json", community_views.pwa_manifest, name="pwa_manifest"),
    path("sw.js", community_views.pwa_service_worker, name="pwa_service_worker"),
    path("admin/", admin.site.urls),
    path("maintenance/", include("maintenance.urls")),
    path("schedules/", include("schedules.urls")),
    path("community/", include("community.urls")),
    path("analytics/", include("analytics.urls")),
    path("", include("accounts.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
