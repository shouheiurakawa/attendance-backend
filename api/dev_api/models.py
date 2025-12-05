from __future__ import annotations
from django.db import models
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from datetime import timedelta

class Department(models.TextChoices):
    HR = 'HR', '人事部'
    SALES = 'SALES', '営業部'
    DEV = 'DEV', '開発部'
    GENERAL = 'GEN', '総務部'
    SES = 'SES', 'SES事業部'

class Employee(models.Model):
    name = models.CharField("氏名", max_length=100)
    email = models.EmailField("メールアドレス", unique=True, null=True, blank=True)
    joined_date = models.DateField("入社年月")
    department = models.CharField("所属", max_length=10, choices=Department.choices, default=Department.GENERAL)
    position = models.CharField("役職", max_length=100, default="スタッフ")
    employee_number = models.IntegerField(null=True, blank=True)
    paid_leave_days = models.IntegerField("有休日数", default=10)
    next_paid_leave_month = models.DateField(null=True, blank=True)
    is_admin = models.BooleanField("管理者", default=False)
    is_active = models.BooleanField("有効", default=True)
    next_paid_leave_month = models.DateField(null=True, blank=True)
    next_paid_leave_days = models.PositiveIntegerField("次回有給付与日数", default=0)

    def __str__(self):
        return f"{self.name}（{self.get_department_display()}）"

class AttendanceStatus(models.TextChoices):
    UNSET   = 'UNSET', '未設定'
    DRAFT   = 'DRAFT', '保存中'
    APPROVED= 'APPROVED', '承認済み'

class WorkType(models.TextChoices):
    OFFICE  = 'OFFICE', '出社'
    HOLIDAY = 'HOLIDAY', '休日'
    REMOTE  = 'REMOTE', '在宅'
    PAID    = 'PAID', '有給休暇'
    AM_OFF  = 'AM_OFF', '午前休'
    PM_OFF  = 'PM_OFF', '午後休'

class LeaveType(models.TextChoices):
    FULL = 'FULL', '全休'
    AM   = 'AM',   '午前休'
    PM   = 'PM',   '午後休'

class WorkPattern(models.TextChoices):
    NORMAL = "NORMAL", "通常勤務"
    CUSTOM = "CUSTOM", "カスタム勤務"
    FLEX = "FLEX", "フレックス"
    REMOTE = "REMOTE", "リモート"

class Attendance(models.Model):
    employee = models.ForeignKey('Employee', on_delete=models.CASCADE, related_name='attendances')
    work_date = models.DateField(db_index=True)
    status = models.CharField(max_length=16, choices=AttendanceStatus.choices, default=AttendanceStatus.UNSET, db_index=True)
    work_type = models.CharField(max_length=16, choices=WorkType.choices, default=WorkType.OFFICE, db_index=True)

    clock_in = models.TimeField(null=True, blank=True)
    clock_out = models.TimeField(null=True, blank=True)
    break_start = models.TimeField(null=True, blank=True)
    break_end = models.TimeField(null=True, blank=True)

    # あると便利な項目
    note = models.TextField(blank=True, default='')
    approver = models.ForeignKey('Employee', on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_attendances')
    approved_at = models.DateTimeField(null=True, blank=True)

    # 集計のための冗長カラム（API 応答高速化など）
    total_work_minutes = models.PositiveIntegerField(default=0)  # 勤務実績（分）
    break_minutes = models.PositiveIntegerField(default=0)       # 休憩（分）
    overtime_minutes = models.PositiveIntegerField(default=0)    # 残業（分）

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (('employee', 'work_date'),)
        indexes = [
            models.Index(fields=['employee', 'work_date']),
            models.Index(fields=['status']),
            models.Index(fields=['work_type']),
        ]
        ordering = ['-work_date', 'employee_id']

    def __str__(self):
        return f'{self.work_date} {self.employee_id} {self.get_work_type_display()}'

    def clean(self):
        # 勤務形態ごとの必須・禁止チェック
        if self.work_type in {WorkType.HOLIDAY, WorkType.PAID}:
            # 休日・有給は打刻がない前提
            if any([self.clock_in, self.clock_out, self.break_start, self.break_end]):
                raise ValidationError('休日・有給のときは出退勤や休憩の時刻を設定できません。')
        else:
            # 出社/在宅/午前休/午後休 は基本時刻が必要
            if bool(self.clock_in) ^ bool(self.clock_out):
                raise ValidationError('出勤時刻と退勤時刻は両方入力してください。')
            # 時系列整合性
            if self.clock_in and self.clock_out and self.clock_in >= self.clock_out:
                raise ValidationError('退勤時刻は出勤時刻より後である必要があります。')
            if bool(self.break_start) ^ bool(self.break_end):
                raise ValidationError('休憩開始/終了は両方入力してください（または両方空）。')
            if self.break_start and self.break_end:
                if not (self.clock_in and self.clock_out):
                    raise ValidationError('休憩を設定する場合は出勤/退勤も必要です。')
                if not (self.clock_in <= self.break_start < self.break_end <= self.clock_out):
                    raise ValidationError('休憩は出勤〜退勤の範囲内、かつ開始 < 終了である必要があります。')

        # 承認済みの整合性（必要に応じて緩和/強化）
        if self.status == AttendanceStatus.APPROVED and not self.approved_at:
            raise ValidationError('承認済みのときは承認日時を設定してください。')

    def save(self, *args, **kwargs):
        # 分の自動計算（必要に応じて午前休/午後休の既定値を入れてもOK）
        def _minutes(t1, t2):
            from datetime import datetime, date
            # 同日内計算（夜勤は別仕様に）
            dt1 = datetime.combine(date.today(), t1)
            dt2 = datetime.combine(date.today(), t2)
            return int((dt2 - dt1).total_seconds() // 60)

        work = 0
        brk = 0
        if self.clock_in and self.clock_out:
            work = _minutes(self.clock_in, self.clock_out)
        if self.break_start and self.break_end:
            brk = _minutes(self.break_start, self.break_end)

        # 休日・有給は 0 分
        if self.work_type in {WorkType.HOLIDAY, WorkType.PAID}:
            work = 0
            brk = 0

        self.break_minutes = max(brk, 0)
        net = max(work - brk, 0)
        self.total_work_minutes = net

        # シンプルな残業算出（法定・所定は別テーブル/設定に持たせるのが本来）
        STANDARD_MIN = 8 * 60
        self.overtime_minutes = max(net - STANDARD_MIN, 0)

        super().save(*args, **kwargs)

"""
class PaidLeave(models.Model):
    employee = models.ForeignKey('Employee', on_delete=models.CASCADE, related_name='paid_leaves')
    leave_date = models.DateField(db_index=True)
    leave_type = models.CharField(max_length=8, choices=LeaveType.choices, db_index=True)
    status = models.CharField(max_length=16, choices=AttendanceStatus.choices, default=AttendanceStatus.UNSET, db_index=True)

    reason = models.CharField(max_length=255, blank=True, default='')
    approver = models.ForeignKey('Employee', on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_leaves')
    approved_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(auto_now_add=True)  # 申請日時

    # 拡張用：期間休（将来マルチデイ対応したくなったら start/end を使う）
    # start_date = models.DateField(null=True, blank=True)
    # end_date   = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (('employee', 'leave_date', 'leave_type'),)
        indexes = [
            models.Index(fields=['employee', 'leave_date']),
            models.Index(fields=['status']),
            models.Index(fields=['leave_type']),
        ]
        ordering = ['-leave_date', 'employee_id']

    def __str__(self):
        return f'{self.leave_date} {self.employee_id} {self.get_leave_type_display()}'

    def clean(self):
        if self.status == AttendanceStatus.APPROVED and not self.approved_at:
            raise ValidationError('承認済みのときは承認日時を設定してください。')

class PaidLeave(models.Model):
    class LeaveType(models.TextChoices):
        FULL = "FULL", "全日"
        AM = "AM", "午前半休"
        PM = "PM", "午後半休"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "保存済み"
        APPLIED = "APPLIED", "申請中"
        APPROVED = "APPROVED", "承認済み"
        REJECTED = "REJECTED", "差し戻し"
    
    employee = models.ForeignKey("Employee", on_delete=models.CASCADE)
    approver = models.ForeignKey("Employee", on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_paid_leaves")
    leave_date = models.DateField()
    leave_type = models.CharField(max_length=8, choices=LeaveType.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    reason = models.CharField(max_length=255, default="", blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dev_api_paidleave"
        constraints = [
            models.UniqueConstraint(
                fields = ["employee", "leave_date", "leave_type"],
                name = "dev_api_paidleave_employee_id_leave_date_l_f7b3a70f_uniq",
            )
        ]
        indexes = [
            models.Index(fields=["leave_date"]),
            models.Index(fields=["leave_type"]),
            models.Index(fields=["status"]),
            models.Index(fields=["employee", "leave_date"]),
        ]
    
    def __dtr__(self):
        return f"{self.employee_id} {self.leave_date} {self.leave_type} {self.status}"
"""

class PaidHoliday(models.Model):
    class LeaveType(models.TextChoices):
        FULL = "FULL", "全日"
        AM = "AM", "午前半休"
        PM = "PM", "午後半休"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "保存済み"
        SUBMITTED = "SUBMITTED", "申請中"
        APPROVED = "APPROVED", "承認済み"
        REJECTED = "REJECTED", "差し戻し"

    employee = models.ForeignKey('Employee', on_delete=models.CASCADE, related_name='paid_holidays')
    approver = models.ForeignKey('Employee', on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_paid_holidays')

    # 期間型（単日の場合は start_date=end_date）
    start_date = models.DateField(db_index=True)
    end_date = models.DateField(db_index=True)

    leave_type = models.CharField(max_length=8, choices=LeaveType.choices, default=LeaveType.FULL, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)

    reason = models.CharField(max_length=255, default="", blank=True)

    requested_at = models.DateTimeField(auto_now_add=True)  # 申請日時
    approved_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dev_paid_holiday"
        ordering = ["-start_date", "-id"]
        constraints = [
            # 同一社員・同一日・同一種別の重複を防ぎたい場合（start=end のときに効く）
            models.UniqueConstraint(
                fields=["employee", "start_date", "end_date", "leave_type"],
                name="uniq_paid_holiday_employee_range_type",
            ),
        ]
        indexes = [
            models.Index(fields=["employee", "start_date"]),
            models.Index(fields=["employee", "end_date"]),
            models.Index(fields=["status"]),
            models.Index(fields=["leave_type"]),
        ]

    def __str__(self):
        return f"PaidHoliday(emp={self.employee_id}, {self.start_date}~{self.end_date}, {self.leave_type}, {self.status})"

class EmployeeConfig(models.Model):
    THEME_CHOICES = [
        ("normal", "Normal"),("choco", "Choco"), ("matcha", "Matcha"),("noritama", "Noritama"), ("gomasio", "Gomasio"),
    ]
    employee = models.OneToOneField(Employee, on_delete=models.CASCADE, related_name="config")

    normal_clock_in = models.TimeField(null=True, blank=True)
    normal_clock_out = models.TimeField(null=True, blank=True)
    normal_break_start = models.TimeField(null=True, blank=True)
    normal_break_end = models.TimeField(null=True, blank=True)

    custom_clock_in = models.TimeField(null=True, blank=True)
    custom_clock_out = models.TimeField(null=True, blank=True)
    custom_break_start = models.TimeField(null=True, blank=True)
    custom_break_end = models.TimeField(null=True, blank=True)
    work_pattern = models.CharField(
        max_length=16,
        choices=WorkPattern.choices,
        default=WorkPattern.NORMAL,
    )
    normal_work_type = models.CharField(
        max_length = 16,
        choices = [(WorkType.OFFICE, "出社"), (WorkType.REMOTE, "在宅勤務")],
        default = WorkType.OFFICE,
    )
    custom_work_type = models.CharField(
        max_length = 16,
        choices = [(WorkType.OFFICE, "出社"), (WorkType.REMOTE, "在宅勤務")],
        default = WorkType.OFFICE,
    )

    theme = models.CharField(max_length=16, choices=THEME_CHOICES, default="normal")

class EmailChangeToken(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="email_change_tokens",
    )
    new_email = models.EmailField()
    token = models.CharField(max_length=64, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dev_api_email_change_token"
        indexes = [
            models.Index(fields=["token"]),
            models.Index(fields=["user", "created_at"]),
        ]
    
    def __str__(self):
        return f"EmailChangeToken(user={self.user_id}, new_email={self.new_email})"
    
    @property
    def id_expired(self) -> bool:
        return self.created_at < timezone.now() - timedelta(hours=24)