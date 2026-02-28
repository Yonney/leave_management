# leave_mgmt/leave_mgmt/urls.py
from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView

urlpatterns = [
    path('admin/', admin.site.urls),

    # Include all core routes under the 'core' namespace at the ROOT ('/')
    path('', include(('core.urls', 'core'), namespace='core')),

    # Optional: allow /dashboard/ to hit the same dashboard
    path('dashboard/', RedirectView.as_view(pattern_name='core:dashboard', permanent=False)),
]