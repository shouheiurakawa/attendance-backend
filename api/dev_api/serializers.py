from datetime import time, datetime, date
from rest_framework import serializers

from .models import Employee, Attendance, PaidHoliday, EmployeeConfig

JP_TO_EN = {'-': 'UNSET', '保存済み': 'DRAFT', '承認済み': 'APPROVED'}
EN_TO_JP = {v:k for k, v in JP_TO_EN.items()}

EN_TO_JP_STATUS = {
    "DRAFT": "下書き",
    "SUBMITTED": "申請中",
    "APPROVED": "承認済み",
    "REJECTED": "却下",
}
JP_TO_EN_STATUS = {v: k for k, v in EN_TO_JP_STATUS.items()}

EN_TO_JP_TYPE = {
    "FULL": "全休",
    "AM": "午前半休",
    "PM": "午後半休",
}
JP_TO_EN_TYPE = {v: k for k, v in EN_TO_JP_TYPE.items()}

def calc_years_of_service(joined_date: date) -> int:
    if not joined_date:
        return 0
    today = date.today()
    years = today.year - joined_date.year
    if (today.month, today.day) < (joined_date.month, joined_date.day):
        years -= 1
    return max(years, 0)

class EmployeeSerializer(serializers.ModelSerializer):
    years_of_service = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = '__all__'

    def get_years_of_service(self, obj):
        return calc_years_of_service(obj.joined_date)

class AttendancesSerializer(serializers.ModelSerializer):
    class Meta:
        model = Attendance
        fields = '__all__'

def _parse_time(s: str | None):
    if s is None:
        return None
    s = s.strip()
    if not s:
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            continue
    raise serializers.ValidationError(f"Invalid time format: {s!r}. Use HH:MM or HH:MM:SS")

class AttendanceOutputSerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()

    class Meta:
        model = Attendance
        fields = '__all__'

    def get_status(self, obj):
        return EN_TO_JP.get(obj.status, obj.status)
    
class AttendanceItemSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True)
    employee = serializers.IntegerField()
    work_date = serializers.DateField()
    status = serializers.CharField()
    work_type = serializers.ChoiceField(choices=['OFFICE','REMOTE', 'HOLIDAY', 'PAID', 'AM_OFF', 'PM_OFF'])
    clock_in = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    clock_out = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    break_start = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    break_end = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    note = serializers.CharField(required=False, allow_blank=True, default='')

    def validate_status(self, value):
        return JP_TO_EN.get(value, value)
    
    def validate(self, attrs):
        for key in ("clock_in", "clock_out", "break_start", "break_end"):
            attrs[key] = _parse_time(attrs.get(key))
        return attrs

class AttendanceBulkUpsertSerializer(serializers.Serializer):
    items = AttendanceItemSerializer(many=True)

class PaidHolidaySerializer(serializers.ModelSerializer):

    class Meta:
        model = PaidHoliday
        fields = "__all__"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["status_label"] = EN_TO_JP_STATUS.get(data["status"], data["status"])
        data["leave_type_label"] = EN_TO_JP_TYPE.get(data["leave_type"], data["leave_type"])
        return data
    
    def validate(self, attrs):
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        leave_type = attrs.get("leave_type", getattr(self.instance, "leave_type", None))

        if start and end and start > end:
            raise serializers.ValidationError("start_date は end_date 以下にしてください。")
    
        if leave_type in ("AM", "PM") and start and end and start != end:
            raise serializers.ValidationError("半休(AM/PM)は単日のみ申請可能です。")
        
        return attrs
    
class PaidHolidayDecisionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["APPROVE", "REJECT"])
    approver = serializers.IntegerField(required=False, allow_null=True)
    reason = serializers.CharField(required=False, allow_blank=True)

class AdminEmployeeCreateSerializer(serializers.ModelSerializer):

    years_of_service = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Employee
        fields = [
            "id", "name", "joined_date", "department", "position",
            "employee_number", "paid_leave_days",
            "is_admin", "is_active",
            "next_paid_leave_month", "next_paid_leave_days",
            "years_of_service"
        ]
    
    def get_years_of_service(self, obj):
        return calc_years_of_service(obj.joined_date)

    def validate(self, attrs):
        attrs.setdefault('joined_date', date.today())
        return attrs
    
    def create(self, validated_data):
        validated_data.pop("years_of_service", None)
        return super().create(validated_data)
    
class EmployeeConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeConfig
        fields = (
            "id", "employee",
            "normal_clock_in", "normal_clock_out", "normal_break_start", "normal_break_end",
            "custom_clock_in", "custom_clock_out", "custom_break_start", "custom_break_end",
            "normal_work_type","custom_work_type", "work_pattern", "theme",
        )
        extra_kwargs = {
            "employee": {"read_only": True},
        }

    def validate(self, attrs):
        def check(ci, co, bs, be, prefix):
            if ci and co and not (ci < co):
                raise serializers.ValidationError({f"{prefix}_clock_out": "退勤は出勤より後にしてください"})
            if (bs and not be) or (be and not bs):
                raise serializers.ValidationError({f"{prefix}_break_end": "休憩は開始・終了をセットで入力してください"})
            if bs and be and not (bs < be):
                raise serializers.ValidationError({f"{prefix}_break_end": "休憩終了は休憩開始より後にしてください"})
            if ci and co and bs and be and not (ci <= bs < be <= co):
                raise serializers.ValidationError({f"{prefix}_break_start": "休憩は勤務時間内に収めてください"})
        check(attrs.get("normal_clock_in"), attrs.get("normal_clock_out"),
              attrs.get("normal_break_start"), attrs.get("normal_break_end"), "normal")
        check(attrs.get("custom_clock_in"), attrs.get("custom_clock_out"),
              attrs.get("custom_break_start"), attrs.get("custom_break_end"), "custom")
        return attrs
    
class MeSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=64)

class ChangeEmailStartSerializer(serializers.Serializer):
    new_email = serializers.EmailField()
    current_password = serializers.CharField()

class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField()
    new_password = serializers.CharField()

    def validate_new_password(self, v):
        return v
    
class ApproveBulkSerializer(serializers.Serializer):
    employee_id = serializers.IntegerField(required=True)
    year = serializers.IntegerField(required=True, min_value=2000, max_value=2100)
    month = serializers.IntegerField(required=True, min_value=1, max_value=12)
    ids = serializers.ListField(
        child=serializers.IntegerField(), allow_empty=False
    )