from django.urls import path
from . import views
from rest_framework_simplejwt.views import (
    TokenObtainPairView,
    TokenRefreshView,
)

urlpatterns = [
    path('token', TokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('token/refresh', TokenRefreshView.as_view(), name='token_refresh'),
    path('login', views.LoginView.as_view()),
    path('retry', views.RetryView.as_view()),
    path('employee', views.EmployeeView.as_view()),
    path('employee/<int:id>', views.EmployeeDetailView.as_view()),
    path('logout', views.LogoutView.as_view()),
    path('me', views.MeView.as_view(), name='me'),
    path('attendances/<int:id>/<int:year>/<int:month>', views.AttendancesView.as_view()),
    path('attendances/bulk_upsert', views.AttendanceBulkUpsertView.as_view()),
    path('paid_holidays', views.PaidHolidayListView.as_view(), name='paidholiday_list'),
    path('paid_holidays/apply', views.PaidHolidayApplyView.as_view(), name='paidholiday_apply'),
    path('paid_holidays/<int:employee_id>/<int:year>/<int:month>', views.PaidHolidayMonthlyView.as_view(),name="paid_holiday_monthly",),
    path('paid_holidays/<int:pk>', views.PaidHolidayDetailView.as_view(), name="paid_holiday_detail",),
    path('paid_holidays/<int:pk>/submit', views.PaidHolidaySubmitView.as_view(), name="paid_holiday_submit",),
    path('paid_holidays/<int:pk>/decision', views.PaidHolidayDecisionView.as_view(), name="paid_holiday_decision",),
    path('admin/dashboad', views.AdminDashboardView.as_view(), name='admin_dashboard'),
    path('admin/employees', views.EmployeeListCreateView.as_view(), name='admin_employees'),
    path('admin/employees/<int:pk>', views.EmployeeUpdateDeleteView.as_view(), name='admin_employees_detail'),
    path('admin/pending', views.AdminPendingView.as_view(), name='admin_pending'),
    path('admin/approve_bulk', views.AdminApproveBulkView.as_view(), name='admin_approve_bulk'),
    path('attendances/<int:pk>/approve', views.AttendanceApproveView.as_view(), name='attendance_approve'),
    path('paid_holidays/<int:pk>/decision', views.PaidHolidayDecisionView.as_view(), name='paid_decision'),
    path('config/<int:emp_id>', views.ConfigView.as_view(), name='config'),
    path('account/change_email/start', views.ChangeEmailStartView.as_view()),
    path('account/change_email/confirm', views.ChangeEmailConfirmView.as_view()),
    path('account/change_password', views.ChangePasswordView.as_view()),
    path('admin/send_welcome', views.AdminSendWelcome.as_view()),
]