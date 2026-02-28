# core/urls.py
from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    # Dashboard at root
    path("", views.dashboard, name="dashboard"),

    # Dashboard CSV report (used by Dashboard → Reports card)
    path("dashboard/report.csv", views.dashboard_report_csv, name="dashboard_report_csv"),
    path("dashboard/current_on_leave.csv", views.current_on_leave_csv, name="current_on_leave_csv"),

    # Leave apply & my leaves
    path("leave/apply/", views.leave_apply, name="leave_apply"),
    path("leave/my/", views.leave_my, name="leave_my"),

    # Approvals (in‑app)
    path("approvals/", views.approval_queue, name="approval_queue"),
    path("approve/<int:pk>/", views.approve_request, name="approve_request"),
    path("reject/<int:pk>/", views.reject_request, name="reject_request"),

    # One-click email approval
    path("leave/approve/<int:pk>/<str:token>/", views.email_approve, name="email_approve"),
    path("leave/reject/<int:pk>/<str:token>/", views.email_reject, name="email_reject"),

    # Auth routes
    path("login/", auth_views.LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(next_page="core:login"), name="logout"),
]