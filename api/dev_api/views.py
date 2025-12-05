from datetime import date as dt_date, timedelta
from django.db.models import Sum, Q
from django.db.models.functions import Coalesce
from django.db import transaction, IntegrityError
from django.conf import settings
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.contrib.auth.models import User
from django.core.mail import send_mail
from .models import EmailChangeToken
from rest_framework import status, generics, views, viewsets
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.generics import RetrieveAPIView
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from .models import Employee, Attendance, WorkType, PaidHoliday, EmployeeConfig, AttendanceStatus
from .serializers import EmployeeSerializer, AttendancesSerializer, AttendanceOutputSerializer, AttendanceBulkUpsertSerializer, PaidHolidaySerializer, PaidHolidayDecisionSerializer, AdminEmployeeCreateSerializer, EmployeeConfigSerializer, MeSerializer, ChangeEmailStartSerializer, ChangePasswordSerializer, ApproveBulkSerializer
from api.dev_api.authentication import RefreshJWTAuthentication
from api.dev_api.authentication import AccessJWTAuthentication
from rest_framework.exceptions import NotFound

def daterange(d1: dt_date, d2: dt_date):
    cur = d1
    while cur <= d2:
        yield cur
        cur += timedelta(days=1)

def _map_leave_type_to_work_type(leave_type: str) -> str:
    if leave_type == 'FULL':
        return WorkType.PAID
    if leave_type == 'AM':
        return WorkType.AM_OFF
    if leave_type == "PM":
        return WorkType.PM_OFF
    return WorkType.OFFICE

@transaction.atomic
def sync_attendance_for_paidHoliday(ph: PaidHoliday):
    wt = _map_leave_type_to_work_type(ph.leave_type)

    def upsert_one(day: dt_date, wt_code: str):
        obj = Attendance.objects.select_for_update().filter(
            employee_id=ph.employee_id, work_date=day
        ).first()
        fields = dict(
            work_type=wt_code,
            clock_in=None,
            clock_out=None,
            break_start=None,
            break_end=None,
            note=ph.reason or "",
        )
        if obj:
            for k, v in fields.items():
                setattr(obj, k, v)
            obj.full_clean()
            obj.save()
        else:
            Attendance.objects.create(
                employee_id=ph.employee_id,
                work_date=day,
                status="DRAFT",
                **fields,
            )

    if ph.leave_type =="FULL":
        for d in daterange(ph.start_date, ph.end_date):
            upsert_one(d, WorkType.PAID)
    elif ph.leave_type in ("AM", "PM"):
        upsert_one(ph.start_date, wt)

class EmployeeView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, format=None):
        print('aaaaaa')
        queryset = Employee.objects.all()
        serializer = EmployeeSerializer(queryset, many=True)
        return Response(serializer.data, status.HTTP_200_OK)

class LoginView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        serializer = TokenObtainPairSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        access = serializer.validated_data.get("access", None)
        refresh = serializer.validated_data.get("refresh", None)
        user = serializer.user
        if access:
            response = Response({"user_id": user.id,},status=status.HTTP_200_OK)
            max_age = settings.COOKIE_TIME

            response.set_cookie(
                'access',
                access,
                httponly=True,
                max_age=max_age,
            )
            response.set_cookie(
                'refresh',
                refresh,
                httponly=True,
                max_age=max_age,
            )
            return response

        return Response({'errMsg': 'ユーザーの認証に失敗しました'}, status=status.HTTP_401_UNAUTHORIZED)

class RetryView(APIView):
    authentication_classes = [RefreshJWTAuthentication]
    permission_classes = []

    def post(self, request):
        request.data['refresh'] = request.META.get('HTTP_REFRESH_TOKEN')
        serializer = TokenRefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        access = serializer.validated_data.get("access", None)
        refresh = serializer.validated_data.get("refresh", None)
        if access:
            response = Response(status=status.HTTP_200_OK)
            max_age = settings.COOKIE_TIME

            response.set_cookie(
                'access',
                access,
                httponly=True,
                max_age=max_age,
            )
            response.set_cookie(
                'refresh',
                refresh,
                httponly=True,
                max_age=max_age,
            )
            return response

        return Response({'errMsg': 'ユーザーの認証に失敗しました'}, status=status.HTTP_401_UNAUTHORIZED)

class LogoutView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request, *args):
        response = Response(status=status.HTTP_200_OK)
        response.delete_cookie('access')
        response.delete_cookie('refresh')
        return response

class MeView(APIView):
    authentication_classes = [AccessJWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        return Response({
            "id": user.id,
            "username": user.username,
            "email": user.email,
        })

class EmployeeDetailView(RetrieveAPIView):
    authentication_classes = []
    permission_classes = []

    def get_object(self, pk):
        print("def___get_object")
        try:
            return Employee.objects.get(pk=pk)
        except Employee.DoesNotExist:
            raise NotFound
    def get(self, request, id=None, format=None):
        print("def___get")
        if id is None:
            queryset = Employee.objects.all()
            serializer = EmployeeSerializer(queryset, many=True)
        else:
            employee = self.get_object(id)
            serializer = EmployeeSerializer(employee)
        return Response(serializer.data, status.HTTP_200_OK)
    
    def post(self, request, id, format=None):
        serializer = EmployeeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status.HTTP_200_OK)

    def put(self, request, id, format=None):
        employee = self.get_object(id)
        serializer = EmployeeSerializer(instance=employee, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status.HTTP_200_OK)
    
class AttendancesView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, id: int, year: int, month: int, format=None):
        # 年月の妥当性チェック
        if not (1 <= month <= 12):
            return Response({"detail": "month は 1〜12 を指定してください。"},
                            status=status.HTTP_400_BAD_REQUEST)
        if year < 1900 or year > 2100:
            return Response({"detail": "year の値が不正です。"}, status=status.HTTP_400_BAD_REQUEST)

        # 当月開始と翌月開始（[start, next_start) で絞るのが安全）
        start = dt_date(year, month, 1)
        next_start = dt_date(year + (month == 12), (month % 12) + 1, 1)

        qs = (Attendance.objects.select_related("employee", "approver")
              .filter(employee_id=id, work_date__gte=start, work_date__lt=next_start)
              .order_by("work_date"))
        
        serializer = AttendanceOutputSerializer(qs, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    
class AttendanceBulkUpsertView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        mode = request.query_params.get('mode', 'best_effort')
        ser = AttendanceBulkUpsertSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        items = ser.validated_data['items']

        results = []
        created = updated = failed = 0

        def upsert_one(it: dict):
            obj = None
            if it.get('id'):
                obj = Attendance.objects.select_for_update().filter(id=it['id']).first()
            if obj is None:
                obj = Attendance.objects.select_for_update().filter(
                    employee_id=it['employee'], work_date=it['work_date']
                ).first()
            
            fields = ['status','work_type','clock_in','clock_out','break_start','break_end','note']
            if obj:
                for f in fields:
                    if f in it:
                        setattr(obj, f, it[f])
            else:
                obj = Attendance(
                    employee_id=it['employee'],
                    work_date=it['work_date'],
                    **{f: it.get(f) for f in fields}
                )
            
            obj.full_clean()
            obj.save()
            return obj, ('created' if obj._state.adding else 'updated')
    
        if mode == 'strict':
            with transaction.atomic():
                for idx, it in enumerate(items):
                    try:
                        obj, action = upsert_one(it)
                        created += action == 'created'
                        updated += action == 'updated'
                        results.append({"index": idx, "work_date": str(it["work_date"]), "id":obj.id, "result": action})
                    except Exception as e:
                        failed += 1
                        return Response({
                            "mode": "strict",
                            "summary": {"created": int(created), "updated": int(updated),"failed": int(failed)},
                            "items": results + [{
                                "index": idx, "work_date": str(it["work_date"]),
                                "id": None, "result": "failed", "message": str(getattr(e, "detail", e))
                            }]
                        }, status=status.HTTP_400_BAD_REQUEST)
        else:
            with transaction.atomic():
                for idx, it in enumerate(items):
                    sid = transaction.savepoint()
                    try:
                        obj, action = upsert_one(it)
                        if action == 'created': created += 1
                        else: updated += 1
                        results.append({
                            "index": idx, "work_date": str(it["work_date"]),
                            "id": obj.id, "result": action
                        })
                        transaction.savepoint_commit(sid)
                    except Exception as e:
                        failed += 1
                        transaction.savepoint_rollback(sid)
                        results.append({
                            "index": idx, "work_date": str(it["work_date"]),
                            "id": None, "result": "failed", "message": str(getattr(e, "detail", e))
                        })

        return Response({
            "mode": mode, 
            "summary": {"created": int(created), "updated": int(updated), "failed": int(failed)},
            "items": results
        }, status=status.HTTP_200_OK)
    
class PaidHolidayListView(APIView):
    print("PaidHolidayListView")
    authentication_classes = []
    permission_classes = []

    def get(self, request, *args, **kwargs):
        qs = PaidHoliday.objects.select_related("employee", "approver")
        emp_id = request.query_params.get("employee")
        if emp_id:
            qs = qs.filter(employee_id=emp_id)
        ordering = request.query_params.get("ordering") or "-requested_at"
        qs = qs.order_by(ordering)
        return Response(PaidHolidaySerializer(qs, many=True).data, status=status.HTTP_200_OK)


# 新規作成／更新（同一 employee+leave_date+leave_type があれば上書き）
class PaidHolidayApplyView(APIView):
    print("PaidHolidayApplyView")
    authentication_classes = []
    permission_classes = []

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        data = request.data
        # id指定 or (employee, date, type) で upsert
        obj = None
        if data.get("id"):
            obj = PaidHoliday.objects.select_for_update().filter(id=data["id"]).first()
        if obj is None and all(k in data for k in ("employee", "start_date", "end_date", "leave_type")):
            obj = PaidHoliday.objects.select_for_update().filter(
                employee_id=data["employee"],
                start_date=data["start_date"],
                end_date=data["end_date"],
                leave_type=data["leave_type"],
            ).first()

        if obj:
            ser = PaidHolidaySerializer(instance=obj, data=data, partial=True)
        else:
            ser = PaidHolidaySerializer(data=data)

        ser.is_valid(raise_exception=True)
        ph = ser.save()
        
        sync_attendance_for_paidHoliday(ph)

        return Response(PaidHolidaySerializer(ph).data, status=status.HTTP_200_OK)

class PaidHolidayMonthlyView(APIView):
    print("PaidHolidayMonthlyView")
    authentication_classes = []
    permission_classes = []

    def get(self, request, employee_id: int, year: int, month: int, *args, **kwargs):
        if not (1 <= month <= 12):
            return Response({"detail": "month は 1~12"}, status=status.HTTP_400_BAD_REQUEST)
        if year <1900 or year > 2100:
            return Response({"detail": "year の値が不正です"}, status=status.HTTP_400_BAD_REQUEST)
        
        start = dt_date(year, month, 1)
        next_start = dt_date(year + (month == 12), (month % 12) + 1, 1)

        qs = PaidHoliday.objects.filter(
            employee_id=employee_id,
            start_date__lt=next_start,
            end_date__gte=start,
        ).order_by("start_date", "id")

        ser = PaidHolidaySerializer(qs, many=True)
        return Response(ser.data, status=status.HTTP_200_OK)
    
    @transaction.atomic
    def post(self, request, employee_id: int, year: int, month: int, *args, **kwargs):
        data = request.data.copy()
        data["employee"] = employee_id
        ser = PaidHolidaySerializer(data=data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(PaidHolidaySerializer(obj).data, status=status.HTTP_201_CREATED)
    
class PaidHolidayDetailView(APIView):
    print("PaidHolidayDetailView")
    authentication_classes = []
    permission_classes = []

    def get_object(self, pk: int) -> PaidHoliday:
        try:
            return PaidHoliday.objects.get(pk=pk)
        except PaidHoliday.DoesNotExist:
            from rest_framework.exceptions import NotFound
            raise NotFound("対象が見つかりません")
        
    def get(self, request, pk: int, *args, **kwargs):
        obj = self.get_object(pk)
        ser = PaidHolidaySerializer(obj)
        return Response(ser.data, status=status.HTTP_200_OK)
    
    def put(self, request, pk: int, *args, **kwargs):
        obj = self.get_object(pk)
        ser = PaidHolidaySerializer(instance=obj, data=request.data)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=status.HTTP_200_OK)
    
    def patch(self, request, pk: int, *args, **kwargs):
        obj = self.get_object(pk)
        ser = PaidHolidaySerializer(instance=obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=status.HTTP_200_OK)
    
    def delete(self, request, pk: int, *args, **kwargs):
        obj = self.get_object(pk)
        obj.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    
class PaidHolidaySubmitView(APIView):
    print("PaidHolidaySubmitView")
    authentication_classes = []
    permission_classes = []

    def post(self, request, pk: int, *args, **kwargs):
        obj = PaidHoliday.objects.select_for_update().get(pk=pk)
        if obj.status not in ("DRAFT", "REJECTED"):
            return Response({"detail": "下書き/却下のみ申請できます。"}, status=status.HTTP_400_BAD_REQUEST)
        obj.status = "SUBMITTED"
        obj.save(update_fields=["status", "updated_at"])
        return Response(PaidHolidaySerializer(obj).data, status=status.HTTP_200_OK)
    
class PaidHolidayDecisionView(APIView):
    print("PaidHolidayDecisionView")
    authentication_classes = []
    permission_classes = []

    @transaction.atomic
    def post(self, request, pk: int, *args, **kwargs):
        obj = PaidHoliday.objects.select_for_update().get(pk=pk)
        ser = PaidHolidayDecisionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        action = ser.validated_data["action"]

        if action == "APPROVE":
            obj.status = "APPROVED"
            obj.approved_at = timezone.now()
        else:
            obj.status = "REJECTED"
            reason = ser.validated_data.get("reason")
            if reason:
                obj.reason = (obj.reason or "") + f"\n[却下理由] {reason}"

        approver_id = ser.validated_data.get("approver")
        if approver_id:
            obj.approver_id = approver_id

        obj.save()
        return Response(PaidHolidaySerializer(obj).data, status=status.HTTP_200_OK)
    
class AdminDashboardView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, *args, **kwargs):
        pending_paid = PaidHoliday.objects.filter(status="SUBMITTED").count()
        pending_att = Attendance.objects.filter(status="DRAFT").count()
        return Response({
            "pending_paid_holidays": pending_paid,
            "pending_attendances": pending_att,
        }, status=status.HTTP_200_OK)
    
class EmployeeListCreateView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):

        today = dt_date.today()

        if today.day == 1:
            with transaction.atomic():
                due = (Employee.objects.select_for_update().filter(
                        next_paid_leave_month__isnull=False,
                        next_paid_leave_days__gt=0,
                        next_paid_leave_month__year=today.year,
                        next_paid_leave_month__month=today.month,
                    ))
                for emp in due:
                    emp.paid_leave_days = (emp.paid_leave_days or 0) + (emp.next_paid_leave_days or 0)

                    next_y = emp.next_paid_leave_month.year + 1
                    next_m = emp.next_paid_leave_month.month
                    emp.next_paid_leave_month = dt_date(next_y, next_m, 1)
                    emp.save(update_fields=["paid_leave_days", "next_paid_leave_month"])

        start = dt_date(today.year, today.month, 1)
        next_start = dt_date(today.year + (today.month==12), (today.month%12)+1, 1)

        agg = (Attendance.objects.filter(work_date__gte=start, work_date__lt=next_start).values('employee_id').annotate(work=Coalesce(Sum('total_work_minutes'), 0), over=Coalesce(Sum('overtime_minutes'), 0)))
        work_map = {a['employee_id']: a["work"] for a in agg}
        over_map = {a['employee_id']: a["over"] for a in agg}

        pending_att = (Attendance.objects.filter(status__in=["DRAFT", "SUBMITTED"]).values("employee_id").annotate(cnt=Coalesce(Sum(0) + 0, 0)))
        from django.db.models import Count
        pending_att = (Attendance.objects.filter(status__in=["DRAFT", "SUBMITTED"]).values("employee_id").annotate(cnt=Count("id")))
        p_att_map = {a["employee_id"]: int(a["cnt"]) for a in pending_att}

        pending_paid = (PaidHoliday.objects.filter(status="SUBMITTED").values("employee_id").annotate(cnt=Count("id")))
        p_paid_map = {p["employee_id"]: int(p["cnt"]) for p in pending_paid}

        qs = Employee.objects.all().order_by("id")
        payload = EmployeeSerializer(qs, many=True).data

        for row in payload:
            eid = row['id']
            row['month_work_minutes'] = int(work_map.get(eid, 0))
            row['month_overtime_minutes'] = int(over_map.get(eid, 0))
            row['pending_attendances'] = p_att_map.get(eid, 0)
            row['pending_paid_holidays'] = p_paid_map.get(eid, 0)

        return Response(payload, status=200)
    
    def post(self, request):
        ser = AdminEmployeeCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(EmployeeSerializer(obj).data, status=201)
    
class EmployeeUpdateDeleteView(APIView):
    authentication_classes = []
    permission_classes = []

    def get_object(self, pk:int)->Employee:
        return Employee.objects.get(pk=pk)
    
    def put(self, request,pk:int):
        obj = self.get_object(pk)
        ser = EmployeeSerializer(instance=obj, data=request.data)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=200)
    
    def patch(self, request, pk:int):
        obj = self.get_object(pk)
        ser = EmployeeSerializer(instance=obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=200)

    def delete(self, request, pk:int):
        obj = self.get_object(pk)
        obj.delete()
        return Response(status=204)

class AttendanceApproveView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request, pk:int):
        obj = Attendance.objects.select_for_update().get(pk=pk)
        obj.status = "APPROVED"
        obj.approved_at = timezone.now()
        obj.save(update_fields=["status", "approved_at", "updated_at"])
        return Response(AttendanceOutputSerializer(obj).data, status=200)
    
class AdminPendingView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, *args, **kwargs):
        emp_id = request.query_params.get('employee')
        if not emp_id:
            return Response({"detail": "employee が必要です"}, status=400)
        
        try:
            me = Employee.objects.get(pk=emp_id)
        except Employee.DoesNotExist:
            return Response({"detail": "社員が見つかりません"}, status=404)
        
        if not me.is_admin:
            return Response({"detail": "権限がありません"}, status=403)
        
        target_id = request.query_params.get('target')
        paid_qs = PaidHoliday.objects.select_related('employee').filter(status='SUBMITTED', employee_id=target_id).order_by('-requested_at')
        att_qs = Attendance.objects.select_related('employee').filter(status='DRAFT', employee_id=target_id).order_by('-work_date')

        return Response({
            "paid_holidays": PaidHolidaySerializer(paid_qs, many=True).data,
            "attendances": AttendancesSerializer(att_qs, many=True).data,
            "pending_paid_holidays": paid_qs.count(),
            "pending_attendances": att_qs.count(),
        }, status=200)

class AdminApproveBulkView(APIView):
    authentication_classes =[]
    permission_classes = []

    def post(self, request, *args, **kwargs):
        emp_id = request.query_params.get('employee') or request.data.get('employee')
        if not emp_id:
            return Response({"detail": "employeeを指定してください"}, status=400)
        
        me = Employee.objects.filter(pk=emp_id, is_admin=True).first()
        if not me:
            return Response({"detail": "権限がありません"}, status=403)
        
        att_ids = request.data.get('attendance_ids', []) or []
        paid_ids = request.data.get('paid_holiday_ids', []) or []

        for pid in paid_ids:
            try:
                p = PaidHoliday.objects.select_for_update().get(pk=pid)
                if p.status == 'SUBMITTED':
                    p.status = 'APPROVED'
                    p.approved_at = timezone.now()
                    p.approver = me
                    p.save(update_fields=['status', 'approved_at', 'approver', 'updated_at'])
            except PaidHoliday.DoesNotExist:
                continue
            
        for aid in att_ids:
            try:
                a = Attendance.objects.select_for_update().get(pk=aid)
                if a.status in ('SUBMITTED', 'DRAFT'):
                    a.status = 'APPROVED'
                    a.approved_at = timezone.now()
                    a.save(update_fields=['status', 'approved_at', 'updated_at'])
            except Attendance.DoesNotExist:
                continue

        return Response({"detail": "ok"}, status=200)

class ConfigView(APIView):
    authentication_classes = []
    permission_classes = []

    def get_obj(self, emp_id:int):
        cfg, _ = EmployeeConfig.objects.get_or_create(employee_id=emp_id)
        return cfg
    
    def get(self, request, emp_id: int):
        return Response(EmployeeConfigSerializer(self.get_obj(emp_id)).data, 200)
    
    def put(self, request, emp_id:int):
        cfg = self.get_obj(emp_id)
        ser = EmployeeConfigSerializer(instance=cfg, data={**request.data, "employee": emp_id}, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, 200)
    
class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request):
        ser = MeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        request.user.name = ser.validated_data['name']
        request.user.save(update_fields=['name'])
        return Response({"ok": True})
    
class ChangeEmailStartView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        ser = ChangeEmailStartSerializer(data=request.data)
        ser.is_valid(raise_exception=True)

        user = request.user

        if not user.check_password(ser.validated_data['current_password']):
            return Response({"detail": "現在のパスワードが正しくありません"}, status=400)
        
        token = get_random_string(48)
        EmailChangeToken.objects.create(user=user, new_email=ser.validated_data['new_email'], token=token)

        return Response({"ok": True})
    
class ChangeEmailConfirmView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        token = request.data.get('token')
        rec = EmailChangeToken.objects.filter(token=token).first()
        if not rec:
            return Response({"detail": "トークンが不正です"}, status=400)
        user = rec.user
        user.email = rec.new_email
        user.save(update_fields=['email'])
        rec.delete()
        return Response({"ok": True})
    
class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        ser = ChangePasswordSerializer(ata=request.data)
        ser.is_valid(raise_exception=True)
        user = request.user

        if not user.check_password(ser.validated_data['current_password']):
            return Response({"detail": "現在のパスワードが正しくありません"}, status=400)
        
        user.set_password(ser.validated_data['new_password'])
        user.save()

        resp = Response({"ok": True})
        resp.delete_cookie('access')
        resp.delete_cookie('refresh')
        return resp
    
class IsAdminPermission(IsAuthenticated):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and getattr(request.user, 'is_admin', False)
    
class ApproveBulkView(APIView):
    permission_classes = [IsAdminPermission]

    def post(self, request):
        ser = ApproveBulkSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        employee_id = ser.validated_data["employee_id"]
        year = ser.validated_data["year"]
        month = ser.validated_data["month"]
        ids = ser.validated_data["ids"]

        from datetime import date
        from calendar import monthrange
        start = date(year, month, 1)
        end = date(year, month, monthrange(year, month)[1])

        if not Employee.objects.filter(id=employee_id).exists():
            return Response({"detail": "emplyee not found"}, status=400)
        
        with transaction.atomic():
            qs = (Attendance.objects
                  .select_for_update()
                  .filter(employee_id=employee_id,
                          work_date__gte=start,
                          work_date__lte=end,
                          id__in=ids))
            now = timezone.now()
            updated = 0
            for a in qs:
                a.status = AttendanceStatus.APPROVED
                a.approved_at = now
                a.save(update_fields=["status", "approved_at", "updated_at"])
                updated += 1

        return Response({"updated": updated}, status=200)
    
class AdminSendWelcome(APIView):
    permission_classes = [IsAdminUser]

    def post(self,request):
        emp_id = request.data.get('employee')
        if not emp_id:
            return Response({"detail": "employee is requered"}, status=400)
        
        try:
            emp = Employee.objects.get(pk=emp_id, is_active=True)
        except Employee.DoesNotExist:
            return Response({"detail": "Employee not found"}, status=404)
        
        username = emp.email
        temp_password = get_random_string(12)

        user, created = User.objects.get_or_create(
            username=username,
            defaults={"email": emp.email, "first_name": emp.name}
        )

        user.email = emp.email
        user.first_name = emp.name
        user.set_password(temp_password)
        user.is_active = True
        user.save()

        frontend_base = getattr(settings, "FRONTEND_BASE_URL", "http://localhost:3000")
        login_url = f"{frontend_base}/login"

        subject = "【勤怠管理】アカウントのご案内"
        body = (
            f"{emp.name} 様\n\n"
            "勤怠管理システムへのアカウントを作成しました。\n\n"
            f"ログインURL：{login_url}\n"
            f"ユーザー名（メール）：{emp.email}\n"
            f"初期パスワード：{temp_password}\n\n"
            "※初回ログイン後はパスワードを変更してください。\n"
        )

        send_mail(
            subject,
            body,
            getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@example.com"),
            [emp.email],
            fail_silently=False,
        )
        return Response({"ok": True})