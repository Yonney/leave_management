# admin.py
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_date

from django.db.models import Sum

from .models import Company, Department, LeaveType, User, LeaveApplication

# -------------------------------------------------------------------
# Your existing ModelAdmins (UNCHANGED)
# -------------------------------------------------------------------
@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'active')
    search_fields = ('name', 'code')
    list_filter = ('active',)

@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'active')
    search_fields = ('name',)
    list_filter = ('company', 'active')

@admin.register(LeaveType)
class LeaveTypeAdmin(admin.ModelAdmin):
    list_display = ('name', 'default_days', 'active')
    search_fields = ('name',)
    list_filter = ('active',)

@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        ('Personal info', {'fields': ('first_name', 'last_name', 'email', 'company', 'department', 'role')}),
        ('Permissions', {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Important dates', {'fields': ('last_login', 'date_joined')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('username', 'email', 'password1', 'password2', 'first_name', 'last_name', 'role', 'company', 'department'),
        }),
    )
    list_display = ('email', 'username', 'first_name', 'last_name', 'role', 'is_staff')
    search_fields = ('email', 'first_name', 'last_name')
    ordering = ('email',)

@admin.register(LeaveApplication)
class LeaveApplicationAdmin(admin.ModelAdmin):
    list_display = ('user', 'leave_type', 'start_date', 'end_date', 'days', 'status', 'approver', 'created_at')
    list_filter = ('status', 'leave_type', 'created_at')
    search_fields = ('user__email', 'user__first_name', 'user__last_name')


# -------------------------------------------------------------------
# REPORT: Employee Leave Balances (HTML + CSV)
#   - Shows all employees
#   - For each LeaveType: Allocated(default_days), Taken(in range), Balance
#   - Date range filters (start_date, end_date)
#   - Correctly handles partial overlap by recomputing weekdays in-range
# -------------------------------------------------------------------
from datetime import date, timedelta

def count_weekdays(start_date: date, end_date: date, *, inclusive: bool = True) -> int:
    """
    Count weekdays (Mon–Fri) between start_date and end_date.
    - inclusive=True counts both start and end if they are weekdays.
    """
    if end_date < start_date:
        start_date, end_date = end_date, start_date

    if not inclusive:
        end_date = end_date - timedelta(days=1)

    if end_date < start_date:
        return 0

    total = (end_date - start_date).days + 1
    full_weeks, extra = divmod(total, 7)
    count = full_weeks * 5
    for i in range(extra):
        d = start_date + timedelta(days=i)
        if d.weekday() < 5:
            count += 1
    return count


def _overlap_weekdays(a_start: date, a_end: date, r_start: date | None, r_end: date | None) -> int:
    """
    Return the weekday count for the overlap between application [a_start, a_end] (inclusive)
    and report range [r_start, r_end] (inclusive). If a bound is None, it is unbounded.
    """
    # Open-ended report bounds default to app bounds
    eff_start = a_start if r_start is None else max(a_start, r_start)
