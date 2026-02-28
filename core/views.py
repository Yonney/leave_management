# core/views.py
from datetime import date, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail, EmailMultiAlternatives
from django.db.models import Sum
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.dateparse import parse_date

from .forms import (
    CompanyForm,
    DepartmentForm,
    LeaveApplyForm,
    LeaveTypeForm,
    UserCreateForm,
)
from .models import Company, Department, LeaveApplication, LeaveType, User


# -----------------------------------------------------------
# DATE UTILS: weekday-only counter (Mon–Fri) + overlap helper
# -----------------------------------------------------------
def count_weekdays(start_date: date, end_date: date, *, inclusive: bool = True) -> int:
    """
    Count weekdays (Mon–Fri) between start_date and end_date.
    inclusive=True counts both start and end if they are weekdays.
    """
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    if not inclusive:
        end_date = end_date - timedelta(days=1)

    if end_date < start_date:
        return 0

    total_days = (end_date - start_date).days + 1  # inclusive length
    full_weeks, extra_days = divmod(total_days, 7)
    weekday_count = full_weeks * 5

    for i in range(extra_days):
        d = start_date + timedelta(days=i)
        if d.weekday() < 5:  # 0=Mon .. 4=Fri
            weekday_count += 1

    return weekday_count


def _overlap_weekdays(a_start: date, a_end: date, r_start, r_end) -> int:
    """
    Weekday count for the overlap between application [a_start, a_end] (inclusive)
    and report range [r_start, r_end] (inclusive). If a bound is None, it is unbounded.
    """
    eff_start = a_start if r_start is None else max(a_start, r_start)
    eff_end = a_end if r_end is None else min(a_end, r_end)
    if eff_end < eff_start:
        return 0
    return count_weekdays(eff_start, eff_end, inclusive=True)


# -----------------------------------------------------------
# ROLE CHECK DECORATOR
# -----------------------------------------------------------
def role_required(*roles):
    def decorator(view_func):
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect("core:login")
            if request.user.role not in roles:
                messages.error(request, "You do not have permission to access this page.")
                return redirect("core:dashboard")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


# -----------------------------------------------------------
# DASHBOARD WITH BALANCE + REPORTS (Company/Department filters)
# -----------------------------------------------------------
@login_required
def dashboard(request):
    user = request.user

    # Recent leaves
    my_leaves = LeaveApplication.objects.filter(user=user)[:5]

    # Pending approvals
    pending_approvals = []
    if user.role in ("APPROVER", "ADMIN"):
        pending_approvals = (
            LeaveApplication.objects.filter(status="PENDING")
            .exclude(user=user)
            .order_by("-created_at")[:5]
        )

    # Balance calculation for the logged-in user
    leave_types_all = LeaveType.objects.all()
    balances = []
    for lt in leave_types_all:
        used = (
            LeaveApplication.objects.filter(
                user=user, leave_type=lt, status="APPROVED"
            ).aggregate(total=Sum("days"))["total"]
            or 0
        )
        remaining = lt.default_days - used
        balances.append(
            {
                "name": lt.name,
                "allocated": lt.default_days,
                "used": used,
                "remaining": remaining,
            }
        )

    # People currently on leave today (inclusive)
    today = timezone.now().date()
    current_leaves = (
        LeaveApplication.objects.select_related("user", "leave_type")
        .filter(
            status="APPROVED",
            start_date__lte=today,
            end_date__gte=today,
        )
        .order_by("start_date", "user__last_name", "user__first_name")
    )

    # ============================
    # Reports (for approvers/admin)
    # ============================
    report_rows = []
    report_leave_types = []

    report_start_date = parse_date(request.GET.get("start_date") or "")
    report_end_date = parse_date(request.GET.get("end_date") or "")
    report_company = request.GET.get("company") or ""       # company id (str) or ""
    report_department = request.GET.get("department") or "" # department id (str) or ""

    # Dropdown sources
    report_companies = Company.objects.all().order_by("name")
    if report_company:
        report_departments = Department.objects.filter(company_id=report_company).order_by("name")
    else:
        report_departments = Department.objects.all().order_by("name")

    if user.role in ("APPROVER", "ADMIN"):
        leave_types = LeaveType.objects.filter(active=True).order_by("name")
        report_leave_types = [lt.name for lt in leave_types]
        lt_alloc = {lt.id: (lt.default_days or 0) for lt in leave_types}

        # Users in scope (filtered by company/department if provided)
        users_qs = User.objects.select_related("company", "department").order_by("email")
        if report_company:
            users_qs = users_qs.filter(company_id=report_company)
        if report_department:
            users_qs = users_qs.filter(department_id=report_department)
        users = list(users_qs)

        # Initialize taken map
        taken_map = {u.id: {lt.id: 0 for lt in leave_types} for u in users}

        # Approved applications overlapping the selected window (and filters)
        qs = LeaveApplication.objects.select_related(
            "user", "user__company", "user__department", "leave_type"
        ).filter(status="APPROVED")

        if report_start_date:
            qs = qs.filter(end_date__gte=report_start_date)
        if report_end_date:
            qs = qs.filter(start_date__lte=report_end_date)
        if report_company:
            qs = qs.filter(user__company_id=report_company)
        if report_department:
            qs = qs.filter(user__department_id=report_department)

        for app in qs.iterator():
            if not app.user_id or not app.leave_type_id:
                continue

            days = _overlap_weekdays(app.start_date, app.end_date, report_start_date, report_end_date)
            if days <= 0:
                continue

            if app.user_id in taken_map and app.leave_type_id in taken_map[app.user_id]:
                taken_map[app.user_id][app.leave_type_id] += days

        for u in users:
            row = {
                "user": u,
                "company": getattr(u.company, "name", ""),
                "department": getattr(u.department, "name", ""),
                "per_type": [],
            }
            for lt in leave_types:
                alloc = lt_alloc[lt.id]
                taken = taken_map[u.id][lt.id]
                balance = max(alloc - taken, 0)
                row["per_type"].append({"allocated": alloc, "taken": taken, "balance": balance})
            report_rows.append(row)

    return render(
        request,
        "dashboard.html",
        {
            "my_leaves": my_leaves,
            "pending_approvals": pending_approvals,
            "balances": balances,
            "current_leaves": current_leaves,
            # Report context
            "report_rows": report_rows,
            "report_leave_types": report_leave_types,
            "report_start_date": report_start_date.isoformat() if report_start_date else "",
            "report_end_date": report_end_date.isoformat() if report_end_date else "",
            "report_companies": report_companies,
            "report_departments": report_departments,
            "report_company": report_company,
            "report_department": report_department,
        },
    )


# -----------------------------------------------------------
# APPLY FOR LEAVE (counts weekdays only; sends email)
# -----------------------------------------------------------
@login_required
def leave_apply(request):
    if request.method == "POST":
        # IMPORTANT: pass user=request.user so form can validate overlaps
        form = LeaveApplyForm(request.POST, user=request.user)
        if form.is_valid():
            leave = form.save(commit=False)
            leave.user = request.user

            # Weekday-only count (Mon–Fri), inclusive of start & end
            leave.days = count_weekdays(leave.start_date, leave.end_date, inclusive=True)

            # Generate a token for one-click email approval and save
            token = get_random_string(32)
            leave.email_token = token
            leave.save()

            # Find a single approver (first with role APPROVER)
            approver = User.objects.filter(role="APPROVER").first()
            if approver and approver.email:
                approve_url = request.build_absolute_uri(
                    reverse("core:email_approve", args=[leave.pk, token])
                )
                reject_url = request.build_absolute_uri(
                    reverse("core:email_reject", args=[leave.pk, token])
                )

                # --------- Plain-text (fallback) ----------
                text_message = (
                    "A new leave request needs your approval.\n\n"
                    f"Employee: {request.user.get_full_name() or request.user.email}\n"
                    f"Type: {leave.leave_type.name}\n"
                    f"Dates: {leave.start_date} → {leave.end_date}\n"
                    f"Days: {leave.days}\n\n"
                    f"Approve: {approve_url}\n"
                    f"Reject : {reject_url}\n"
                )

                # --------- HTML (buttons) ----------
                # Using your brand colors: green #34B233, red #DC241F
                # Inline-only styles so they render in email clients.
                employee_name = (request.user.get_full_name() or request.user.email)
                html_message = f"""\
<!DOCTYPE html>
<html>
  <body style="margin:0;padding:0;background:#f7f8f9;">
    <div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#222;padding:16px;">
      <h2 style="margin:0 0 12px 0;color:#000;">A new leave request needs your approval</h2>

      <div style="background:#ffffff;border:1px solid #e9ecef;border-radius:12px;padding:16px 18px;">
        <p style="margin:6px 0;"><span style="color:#6c757d;display:inline-block;width:95px;">Employee</span>
          <strong>{employee_name}</strong></p>
        <p style="margin:6px 0;"><span style="color:#6c757d;display:inline-block;width:95px;">Type</span>
          <span>{leave.leave_type.name}</span></p>
        <p style="margin:6px 0;"><span style="color:#6c757d;display:inline-block;width:95px;">Dates</span>
          <span>{leave.start_date} → {leave.end_date}</span></p>
        <p style="margin:6px 0;"><span style="color:#6c757d;display:inline-block;width:95px;">Days</span>
          <span>{leave.days}</span></p>

        <div style="margin-top:16px;">
          <a href="{approve_url}"
             style="display:inline-block;background-color:#34B233;color:#ffffff !important;
                    text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:700;
                    margin-right:10px;">
             Approve
          </a>
          <a href="{reject_url}"
             style="display:inline-block;background-color:#DC241F;color:#ffffff !important;
                    text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:700;">
             Reject
          </a>
        </div>
      </div>

      <p style="color:#6c757d;font-size:13px;margin:14px 2px 0 2px;">
        If the buttons don’t work, copy &amp; paste the links below:
      </p>
      <p style="color:#6c757d;font-size:12px;word-break:break-all;margin:6px 2px;">
        Approve: <a href="{approve_url}" style="color:#34B233;">{approve_url}</a><br/>
        Reject: <a href="{reject_url}" style="color:#DC241F;">{reject_url}</a>
      </p>
    </div>
  </body>
</html>
"""

                subject = "Leave Request Approval Needed"
                from_email = getattr(settings, "DEFAULT_FROM_EMAIL", None)
                to = [approver.email]

                try:
                    email = EmailMultiAlternatives(subject, text_message, from_email, to)
                    email.attach_alternative(html_message, "text/html")
                    email.send(fail_silently=False)
                    messages.success(
                        request,
                        f"Email sent from {from_email} to {approver.email}"
                    )
                except Exception as e:
                    messages.error(request, f"Email failed: {e}")
            else:
                messages.warning(
                    request,
                    "No approver with a valid email was found. Request submitted but no email was sent.",
                )

            messages.success(request, "Leave request submitted.")
            return redirect("core:leave_my")
    else:
        # IMPORTANT: pass user=request.user on GET too (helps widgets/logic if needed)
        form = LeaveApplyForm(user=request.user)

    return render(request, "leave/leave_apply.html", {"form": form})


# -----------------------------------------------------------
# VIEW MY LEAVE REQUESTS
# -----------------------------------------------------------
@login_required
def leave_my(request):
    leaves = LeaveApplication.objects.filter(user=request.user)
    return render(request, "leave/leave_list.html", {"leaves": leaves, "mine": True})


# -----------------------------------------------------------
# APPROVAL PAGES (in-app)
# -----------------------------------------------------------
@login_required
@role_required("APPROVER", "ADMIN")
def approval_queue(request):
    leaves = LeaveApplication.objects.filter(status="PENDING").exclude(user=request.user)
    return render(request, "leave/approval_list.html", {"leaves": leaves})


@login_required
@role_required("APPROVER", "ADMIN")
def approve_request(request, pk):
    leave = get_object_or_404(LeaveApplication, pk=pk)
    leave.status = "APPROVED"
    leave.approver = request.user
    leave.decision_note = f"Approved by {request.user.get_full_name() or request.user.email}"
    leave.email_token = None  # invalidate token
    leave.save()

    # Notify submitter
    if leave.user.email:
        send_mail(
            "Your leave has been APPROVED",
            f"Your {leave.leave_type.name} leave from {leave.start_date} to {leave.end_date} has been approved.",
            getattr(settings, "DEFAULT_FROM_EMAIL", None),
            [leave.user.email],
            fail_silently=False,
        )
        
    messages.success(request, "Leave approved.")
    return redirect("core:approval_queue")


@login_required
@role_required("APPROVER", "ADMIN")
def reject_request(request, pk):
    leave = get_object_or_404(LeaveApplication, pk=pk)
    leave.status = "REJECTED"
    leave.approver = request.user
    leave.decision_note = f"Rejected by {request.user.get_full_name() or request.user.email}"
    leave.email_token = None  # invalidate token
    leave.save()

    # Notify submitter
    if leave.user.email:
        send_mail(
            "Your leave has been REJECTED",
            f"Your {leave.leave_type.name} leave from {leave.start_date} to {leave.end_date} has been rejected.",
            getattr(settings, "DEFAULT_FROM_EMAIL", None),
            [leave.user.email],
            fail_silently=True,
        )
    messages.info(request, "Leave rejected.")
    return redirect("core:approval_queue")


# -----------------------------------------------------------
# EMAIL-BASED ONE-CLICK APPROVAL/REJECTION
# -----------------------------------------------------------
@login_required
@role_required("APPROVER", "ADMIN")
def email_approve(request, pk, token):
    leave = get_object_or_404(LeaveApplication, pk=pk)
    if not leave.email_token or leave.email_token != token:
        return HttpResponseForbidden("Invalid or expired approval link.")

    leave.status = "APPROVED"
    leave.approver = request.user
    leave.decision_note = f"Approved via email by {request.user.get_full_name() or request.user.email}"
    leave.email_token = None  # consume token
    leave.save()

    if leave.user.email:
        send_mail(
            "Your leave has been APPROVED",
            f"Your {leave.leave_type.name} leave from {leave.start_date} to {leave.end_date} has been approved.",
            getattr(settings, "DEFAULT_FROM_EMAIL", None),
            [leave.user.email],
            fail_silently=True,
        )
    return render(request, "leave/email_success.html", {"action": "approved"})


@login_required
@role_required("APPROVER", "ADMIN")
def email_reject(request, pk, token):
    leave = get_object_or_404(LeaveApplication, pk=pk)
    if not leave.email_token or leave.email_token != token:
        return HttpResponseForbidden("Invalid or expired rejection link.")

    leave.status = "REJECTED"
    leave.approver = request.user
    leave.decision_note = f"Rejected via email by {request.user.get_full_name() or request.user.email}"
    leave.email_token = None  # consume token
    leave.save()

    if leave.user.email:
        send_mail(
            "Your leave has been REJECTED",
            f"Your {leave.leave_type.name} leave from {leave.start_date} to {leave.end_date} has been rejected.",
            getattr(settings, "DEFAULT_FROM_EMAIL", None),
            [leave.user.email],
            fail_silently=True,
        )
    return render(request, "leave/email_success.html", {"action": "rejected"})


# -----------------------------------------------------------
# DASHBOARD REPORT CSV (mirrors filters; Email column removed)
# -----------------------------------------------------------
@login_required
@role_required("APPROVER", "ADMIN")
def dashboard_report_csv(request):
    start_date = parse_date(request.GET.get("start_date") or "")
    end_date = parse_date(request.GET.get("end_date") or "")
    company_id = request.GET.get("company") or ""
    department_id = request.GET.get("department") or ""

    leave_types = LeaveType.objects.filter(active=True).order_by("name")
    lt_alloc = {lt.id: (lt.default_days or 0) for lt in leave_types}

    # Users filtered by company/department
    users_qs = User.objects.select_related("company", "department").order_by("email")
    if company_id:
        users_qs = users_qs.filter(company_id=company_id)
    if department_id:
        users_qs = users_qs.filter(department_id=department_id)
    users = list(users_qs)

    taken_map = {u.id: {lt.id: 0 for lt in leave_types} for u in users}

    qs = LeaveApplication.objects.select_related(
        "user", "user__company", "user__department", "leave_type"
    ).filter(status="APPROVED")

    if start_date:
        qs = qs.filter(end_date__gte=start_date)
    if end_date:
        qs = qs.filter(start_date__lte=end_date)
    if company_id:
        qs = qs.filter(user__company_id=company_id)
    if department_id:
        qs = qs.filter(user__department_id=department_id)

    for app in qs.iterator():
        if not app.user_id or not app.leave_type_id:
            continue

        days = _overlap_weekdays(app.start_date, app.end_date, start_date, end_date)
        if days <= 0:
            continue

        if app.user_id in taken_map and app.leave_type_id in taken_map[app.user_id]:
            taken_map[app.user_id][app.leave_type_id] += days

    # Build CSV (Email removed)
    import csv

    ts = timezone.now().strftime("%Y%m%d-%H%M%S")
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="dashboard_leave_report_{ts}.csv"'
    writer = csv.writer(resp)

    header = ["Employee", "Company", "Department"]
    for lt in leave_types:
        header.extend([f"{lt.name} - Allocated", f"{lt.name} - Taken", f"{lt.name} - Balance"])
    writer.writerow(header)

    for u in users:
        base = [
            (getattr(u, "get_full_name", lambda: "")() or u.email),
            getattr(u.company, "name", ""),
            getattr(u.department, "name", ""),
        ]
        cells = []
        for lt in leave_types:
            alloc = lt_alloc[lt.id]
            taken = taken_map[u.id][lt.id]
            balance = max(alloc - taken, 0)
            cells.extend([alloc, taken, balance])
        writer.writerow(base + cells)

    return resp


# -----------------------------------------------------------
# CURRENTLY ON LEAVE CSV (today only)
# -----------------------------------------------------------
@login_required
def current_on_leave_csv(request):
    today = timezone.now().date()
    qs = (
        LeaveApplication.objects.select_related("user", "leave_type")
        .filter(status="APPROVED", start_date__lte=today, end_date__gte=today)
        .order_by("start_date", "user__last_name", "user__first_name")
    )

    import csv

    ts = timezone.now().strftime("%Y%m%d-%H%M%S")
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="current_on_leave_{ts}.csv"'
    writer = csv.writer(resp)

    writer.writerow(["First name", "Last name", "Leave type", "Days", "Start date", "End date"])

    for leave in qs.iterator():
        days = (
            leave.days
            if leave.days is not None
            else count_weekdays(leave.start_date, leave.end_date, inclusive=True)
        )
        first_name = getattr(leave.user, "first_name", "") or ""
        last_name = getattr(leave.user, "last_name", "") or ""
        lt_name = getattr(leave.leave_type, "name", "") or ""
        writer.writerow([first_name, last_name, lt_name, days, leave.start_date, leave.end_date])

    return resp


# -----------------------------------------------------------
# CONFIGS (ADMIN)
# -----------------------------------------------------------
@login_required
@role_required("ADMIN")
def user_list(request):
    users = User.objects.select_related("company", "department").all().order_by("email")
    return render(request, "users/user_list.html", {"users": users})


@login_required
@role_required("ADMIN")
def user_create(request):
    if request.method == "POST":
        form = UserCreateForm(request.POST)
        if form.is_valid():
            user = form.save()
            messages.success(request, f"User {user.email} created successfully.")
            return redirect("core:user_list")
    else:
        form = UserCreateForm()
    return render(request, "users/user_create.html", {"form": form})


@login_required
@role_required("ADMIN")
def company_list(request):
    companies = Company.objects.all()
    return render(request, "configs/company_list.html", {"companies": companies})


@login_required
@role_required("ADMIN")
def company_create(request):
    if request.method == "POST":
        form = CompanyForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Company saved.")
            return redirect("core:company_list")
    else:
        form = CompanyForm()
    return render(request, "configs/company_form.html", {"form": form})


@login_required
@role_required("ADMIN")
def department_list(request):
    departments = Department.objects.select_related("company").all()
    return render(request, "configs/department_list.html", {"departments": departments})


@login_required
@role_required("ADMIN")
def department_create(request):
    if request.method == "POST":
        form = DepartmentForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Department saved.")
            return redirect("core:department_list")
    else:
        form = DepartmentForm()
    return render(request, "configs/department_form.html", {"form": form})


@login_required
@role_required("ADMIN")
def leave_type_list(request):
    leave_types = LeaveType.objects.all()
    return render(request, "configs/leave_type_list.html", {"leave_types": leave_types})


@login_required
@role_required("ADMIN")
def leave_type_create(request):
    if request.method == "POST":
        form = LeaveTypeForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Leave type saved.")
            return redirect("core:leave_type_list")
    else:
        form = LeaveTypeForm()
    return render(request, "configs/leave_type_form.html", {"form": form})