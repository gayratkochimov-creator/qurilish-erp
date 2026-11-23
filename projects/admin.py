"""
projects/admin.py — Obyektlar (Project) va ish bo'limlari uchun admin.
"""
from django import forms
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.utils.html import format_html

from .models import (
    Firma, LimitChangeItem, LimitChangeRequest, LimitItem, MaterialRequest,
    MaterialRequestItem, Project, UserProfile, WeeklyRequest, WeeklyRequestItem,
    WorkSection,
)


@admin.register(Firma)
class FirmaAdmin(admin.ModelAdmin):
    list_display = ["name", "inn", "director", "phone", "obyektlar_soni"]
    search_fields = ["name", "inn", "director"]

    def has_delete_permission(self, request, obj=None):
        # Firma o'chsa obyektlari firmasiz qoladi — faqat ASOSIY admin (2026-11-23)
        return _asosiy_adminmi(request.user)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        from .roles import visible_firmas
        return visible_firmas(request.user, qs)

    @admin.display(description="Obyektlar")
    def obyektlar_soni(self, obj):
        return obj.projects.count()


def _money(value):
    return f"{value:,.2f}".replace(",", " ")


class FirmaScopedAdmin(admin.ModelAdmin):
    """Admin panelda ham izolyatsiya: superuser bo'lmagan staff faqat o'z
    doirasidagi (visible_projects) yozuvlarni ko'radi. project_lookup —
    modeldan Project'ga boradigan lookup yo'li ("pk"=modelning o'zi Project)."""

    project_lookup = "project"

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        from .roles import visible_projects
        return qs.filter(**{f"{self.project_lookup}__in": visible_projects(request.user)})


class WorkSectionInline(admin.TabularInline):
    model = WorkSection
    extra = 1
    fields = ["code", "name", "parent"]


@admin.register(Project)
class ProjectAdmin(FirmaScopedAdmin):
    project_lookup = "pk"
    inlines = [WorkSectionInline]
    list_display = [
        "code", "name", "firma", "status",
        "budget_total_display", "sarflangan_display",
        "qolgan_display", "limit_holati_badge",
    ]
    list_filter = ["status", "firma"]
    search_fields = ["code", "name"]
    autocomplete_fields = ["firma"]

    def has_delete_permission(self, request, obj=None):
        # Obyekt o'chsa limit, haftalik, to'lov, grafik — HAMMASI birga o'chadi. Faqat ASOSIY admin;
        # odatda o'chirish o'rniga holatini «yakunlangan»ga o'tkazish kerak (2026-11-23)
        return _asosiy_adminmi(request.user)

    def delete_view(self, request, object_id, extra_context=None):
        if self.has_delete_permission(request):
            messages.warning(request, "Diqqat: obyekt bilan birga uning limitlari, haftalik so'rovlari, "
                                      "to'lovlari va grafigi ham butunlay o'chadi. Odatda o'chirish o'rniga "
                                      "obyekt holatini o'zgartiring.")
        return super().delete_view(request, object_id, extra_context)
    readonly_fields = ["sarflangan_display", "qolgan_display", "limit_holati_badge", "created_at"]

    @admin.display(description="Umumiy limit")
    def budget_total_display(self, obj):
        if obj.budget_total <= 0:
            return "—"
        return _money(obj.budget_total)

    @admin.display(description="Sarflangan")
    def sarflangan_display(self, obj):
        return _money(obj.sarflangan())

    @admin.display(description="Qolgan")
    def qolgan_display(self, obj):
        if obj.budget_total <= 0:
            return "—"
        return _money(obj.qolgan())

    @admin.display(description="Limit holati")
    def limit_holati_badge(self, obj):
        holat = obj.limit_holati()
        ranglar = {"limitsiz": "#6c757d", "normal": "#198754", "limitga yaqin": "#fd7e14", "RUXSAT KERAK": "#dc3545"}
        rang = ranglar.get(holat, "#6c757d")
        return format_html('<b style="color:white; background:{}; padding:2px 8px; border-radius:6px; white-space:nowrap;">{}</b>', rang, holat)


@admin.register(WorkSection)
class WorkSectionAdmin(FirmaScopedAdmin):
    list_display = ["__str__", "project", "code", "parent"]
    list_filter = ["project"]
    search_fields = ["name", "code", "project__code", "project__name"]
    autocomplete_fields = ["project", "parent"]


class WeeklyRequestItemInline(admin.TabularInline):
    model = WeeklyRequestItem
    extra = 3
    autocomplete_fields = ["work_section"]
    fields = ["kind", "work_section", "name", "note", "unit", "quantity", "unit_price", "qator_summasi"]
    readonly_fields = ["qator_summasi"]

    # Zanjirga kirgan (qoralama bo'lmagan) haftalik qatorlari admin formasidan o'zgartirilmaydi —
    # limit nazorati va imzolar chetlab o'tilmasin (audit M2). Tahrir: jadval sahifasidagi ruxsat orqali.
    def _qulf(self, obj):
        return obj is not None and obj.pk and obj.status != "draft"

    def get_readonly_fields(self, request, obj=None):
        if self._qulf(obj):
            return list(self.fields)
        return super().get_readonly_fields(request, obj)

    def has_add_permission(self, request, obj=None):
        return False if self._qulf(obj) else super().has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False if self._qulf(obj) else super().has_delete_permission(request, obj)

    @admin.display(description="Qator summasi")
    def qator_summasi(self, obj):
        if obj and obj.pk:
            return _money(obj.total)
        return "-"


@admin.action(description="Tasdiqlash (limitdan ayirish)")
def action_approve(modeladmin, request, queryset):
    """Saytdagi tasdiqlash bilan BIR XIL nazorat: limitdan oshish tekshiruvi + audit iz.

    Oldin bu yerda oddiy queryset.update() bor edi — u auditsiz va tekshiruvsiz
    tasdiqlab, saytdagi qoidalarni chetlab o'tardi.
    """
    from django.utils import timezone

    from .views import _items_by_kind, _limit_oshish

    n, oshganlar = 0, []
    for req in queryset.filter(status=WeeklyRequest.Status.SUBMITTED):   # faqat zanjirdan o'tgan
        oshgan = _limit_oshish(req.limit or req.project.joriy_limit(), _items_by_kind(req.items.all()),
                               exclude_request_id=req.id)
        if oshgan:
            oshganlar.append(f"{req.project.code} ({req.week_start:%d.%m}): " + "; ".join(oshgan))
            continue
        req.status = WeeklyRequest.Status.APPROVED
        req.approved_by = request.user
        req.approved_at = timezone.now()
        req.pto_notified = False
        req.save(update_fields=["status", "approved_by", "approved_at", "pto_notified"])
        n += 1
    if n:
        messages.success(request, f"{n} ta so'rov tasdiqlandi.")
    if oshganlar:
        messages.error(
            request,
            "Limitdan oshgani uchun tasdiqlanmadi: " + " | ".join(oshganlar)
            + ". Baribir tasdiqlash kerak bo'lsa — saytdagi Tasdiqlar bo'limida "
            "«Limitdan oshsa ham tasdiqlash» tugmasini ishlating.",
        )


@admin.action(description="Tasdiqni bekor qilish (qoralamaga qaytarish)")
def action_to_draft(modeladmin, request, queryset):
    # TASDIQLANGAN so'rov bu yerdan qaytarilmaydi — saytdagi «PTOga qaytarish»
    # (Telegram tasdiqlash kodi bilan) orqali qaytariladi; aks holda kod
    # himoyasini admin panel aylanib o'tgan bo'lardi.
    tasdiqlangan = queryset.filter(status=WeeklyRequest.Status.APPROVED).count()
    n = (queryset.exclude(status=WeeklyRequest.Status.APPROVED)
         .update(status=WeeklyRequest.Status.DRAFT, approved_by=None, approved_at=None))
    if n:
        messages.success(request, f"{n} ta so'rov qoralamaga qaytarildi.")
    if tasdiqlangan:
        messages.error(request,
            f"{tasdiqlangan} ta TASDIQLANGAN so'rov qaytarilmadi — ular faqat saytdagi "
            "«PTOga qaytarish» (tasdiqlash kodi) orqali qaytariladi.")


@admin.action(description="Tasdiqlash (limitni o'zgartirish)")
def action_approve_limit(modeladmin, request, queryset):
    n = 0
    for req in queryset.filter(status=LimitChangeRequest.Status.PENDING):
        req.approve(request.user)
        n += 1
    if n:
        messages.success(request, f"{n} ta so'rov tasdiqlandi, limit o'zgartirildi.")


@admin.action(description="Rad etish")
def action_reject_limit(modeladmin, request, queryset):
    # Rad etish SABAB talab qiladi (PTO nima uchunligini bilishi kerak).
    # Admin bulk amalida sabab kiritib bo'lmaydi — saytdagi oqimga yo'naltiramiz.
    messages.error(
        request,
        "Rad etish uchun sabab yozish shart. Saytdagi «Limitlar → Tasdiqlar» "
        "bo'limida «Rad etish sababi» maydonini to'ldirib rad eting.",
    )


@admin.register(LimitItem)
class LimitItemAdmin(FirmaScopedAdmin):
    """Umumiy limit tarkibi — FAQAT KO'RISH. Tahrirlash saytda qilinadi
    (PTO kiritadi, admin tasdiqlaydi) — admin panel orqali bu nazoratni
    chetlab o'tib bo'lmasligi kerak."""

    list_display = ["project", "kind", "name", "unit", "quantity", "narx", "summa",
                    "note", "created_at", "updated_at"]
    list_filter = ["kind", "project"]
    search_fields = ["name", "project__code", "project__name"]

    @admin.display(description="Narxi")
    def narx(self, obj):
        return _money(obj.unit_price)

    @admin.display(description="Summa")
    def summa(self, obj):
        return _money(obj.total)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class LimitChangeItemInline(admin.TabularInline):
    """So'rovdagi taklif qatorlari — faqat ko'rish uchun."""
    model = LimitChangeItem
    extra = 0
    can_delete = False
    readonly_fields = ["kind", "name", "note", "unit", "quantity", "unit_price", "summa"]
    fields = readonly_fields

    @admin.display(description="Summa")
    def summa(self, obj):
        if obj and obj.pk:
            return _money(obj.total)
        return "-"

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(LimitChangeRequest)
class LimitChangeRequestAdmin(FirmaScopedAdmin):
    list_display = ["project", "yangi_material", "yangi_ish", "yangi_mashina", "yangi_jami", "status", "requested_by", "created_at"]
    list_filter = ["status", "project"]
    search_fields = ["project__code", "project__name"]
    # status — faqat harakatlar (tasdiqlash/rad) va zanjir orqali o'zgaradi (audit M2)
    readonly_fields = ["status", "old_material", "old_labor", "old_machinery", "requested_by", "created_at",
                       "decided_by", "decided_at", "decision_note"]
    inlines = [LimitChangeItemInline]
    actions = [action_approve_limit, action_reject_limit]

    @admin.display(description="Yangi material")
    def yangi_material(self, obj):
        return _money(obj.new_material)

    @admin.display(description="Yangi ish haqi")
    def yangi_ish(self, obj):
        return _money(obj.new_labor)

    @admin.display(description="Yangi mashina")
    def yangi_mashina(self, obj):
        return _money(obj.new_machinery)

    @admin.display(description="Yangi jami")
    def yangi_jami(self, obj):
        return _money(obj.new_total)


@admin.register(WeeklyRequest)
class WeeklyRequestAdmin(FirmaScopedAdmin):
    inlines = [WeeklyRequestItemInline]
    list_display = ["id", "project", "week_start", "week_end", "number", "jami_summa", "status",
                    "created_by", "approved_by", "approved_at"]
    list_filter = ["status", "project"]
    search_fields = ["number", "project__code", "project__name"]
    date_hierarchy = "week_start"
    autocomplete_fields = ["project"]
    # status — faqat harakatlar (Tasdiqlash / Qoralamaga) va zanjir orqali o'zgaradi (audit M2)
    readonly_fields = ["status", "created_by", "created_at", "approved_by", "approved_at"]
    actions = [action_approve, action_to_draft]

    @admin.display(description="Jami summa")
    def jami_summa(self, obj):
        return _money(obj.jami)


# ---- Foydalanuvchini firmaga biriktirish (login yaratganda) ----
class UserProfileForm(forms.ModelForm):
    """Obyektlar FAQAT profil firmasidan bo'lsin — boshqa firma obyekti biriktirilsa xato."""
    class Meta:
        model = UserProfile
        fields = ["role", "firma", "projects", "prov_asosiy"]

    def clean(self):
        data = super().clean()
        firma = data.get("firma")
        if data.get("role") and data.get("role") != "prov" and not firma:
            raise forms.ValidationError(
                "Lavozim tanlangan — FIRMA ham tanlanishi shart (firma izolyatsiyasi shunga tayanadi).")
        begona = [p for p in (data.get("projects") or []) if firma and p.firma_id != firma.pk]
        if begona:
            raise forms.ValidationError(
                "Boshqa firmaning obyekti biriktirilmoqda: "
                + ", ".join(f"{p.name} ({p.firma})" for p in begona)
                + f". Foydalanuvchi firmasi — {firma}; faqat shu firma obyektlarini tanlang.")
        return data


class UserProfileInline(admin.StackedInline):
    model = UserProfile
    form = UserProfileForm
    can_delete = False
    fk_name = "user"
    verbose_name = "Lavozim va biriktirish"
    verbose_name_plural = "Lavozim va biriktirish (Direktor→firma; PTO/Prorab→obyektlar)"
    fields = ["role", "firma", "projects", "prov_asosiy"]
    autocomplete_fields = ["firma"]
    filter_horizontal = ["projects"]


def _asosiy_adminmi(user):
    """ASOSIY admin — settings.ASOSIY_ADMIN_LOGIN dagi superuser."""
    from .roles import is_asosiy_admin
    return is_asosiy_admin(user)


class TelegramFiltr(admin.SimpleListFilter):
    title = "Telegram"
    parameter_name = "tg"

    def lookups(self, request, model_admin):
        return (("ha", "Ulangan"), ("yoq", "Ulanmagan"))

    def queryset(self, request, queryset):
        if self.value() == "ha":
            return queryset.exclude(profile__telegram_chat_id="").filter(profile__isnull=False)
        if self.value() == "yoq":
            from django.db.models import Q
            return queryset.filter(Q(profile__isnull=True) | Q(profile__telegram_chat_id=""))
        return queryset


class UserAdmin(DjangoUserAdmin):
    inlines = [UserProfileInline]
    list_display = ("username", "toliq_ism", "lavozim", "firma_nomi", "is_active", "telegram_belgi",
                    "last_login", "sifatida_kirish_tugma", "faoliyat_tugma")
    list_filter = ("is_active", "profile__role", TelegramFiltr, "is_superuser")
    list_select_related = ("profile", "profile__firma")
    # «Guruhlar» va alohida huquqlar lavozimdan AVTOMATIK qo'yiladi (UserProfile.sync_groups) —
    # qo'lda o'zgartirish chalkashlik keltirardi, formadan olib tashlandi (2026-11-23)
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Shaxsiy ma'lumot", {"fields": ("first_name", "last_name", "email")}),
        ("Huquqlar", {"fields": ("is_active", "is_staff", "is_superuser")}),
        ("Sanalar", {"fields": ("last_login", "date_joined")}),
    )
    readonly_fields = ("last_login", "date_joined")

    @admin.display(description="F.I.Sh.")
    def toliq_ism(self, obj):
        return obj.get_full_name() or "—"

    @admin.display(description="Lavozim")
    def lavozim(self, obj):
        if obj.is_superuser:
            return "Admin"
        prof = getattr(obj, "profile", None)
        return (prof.get_role_display() if prof and prof.role else "") or "—"

    @admin.display(description="Telegram", boolean=True)
    def telegram_belgi(self, obj):
        prof = getattr(obj, "profile", None)
        return bool(prof and (prof.telegram_chat_id or "").strip())

    # Eslatma: login/parol jonli tekshiruvi (admin_userform.js) endi jazzmin
    # "custom_js" orqali BARCHA admin sahifalariga ulanadi (settings.py) —
    # shu jumladan «Parolni o'zgartirish» sahifasiga ham.

    def has_delete_permission(self, request, obj=None):
        # Xodimni O'CHIRISH — faqat ASOSIY admin
        return _asosiy_adminmi(request.user)

    def get_actions(self, request):
        # Ro'yxatdagi ommaviy o'chirish ham faqat asosiy adminda
        actions = super().get_actions(request)
        if not _asosiy_adminmi(request.user):
            actions.pop("delete_selected", None)
        return actions

    def get_readonly_fields(self, request, obj=None):
        # Admin1/Admin2: faollikni o'chira olmaydi (chiqarib yuborish) va
        # admin darajasini bera/olib qo'ya olmaydi — bular faqat ASOSIY adminda
        ro = list(super().get_readonly_fields(request, obj))
        if not _asosiy_adminmi(request.user):
            ro += ["is_active", "is_staff", "is_superuser"]
            # XAVFSIZLIK (2026-10-22): boshqa superuser'ning LOGINI ham o'zgarmaydi — aks holda
            # «admin» loginini o'ziga ko'chirib asosiy admin bo'lib olish mumkin edi
            if obj is not None and obj.is_superuser and obj.pk != request.user.pk:
                ro += ["username", "first_name", "last_name", "email"]
        return ro

    def save_model(self, request, obj, form, change):
        from django.conf import settings as _s
        asosiy = getattr(_s, "ASOSIY_ADMIN_LOGIN", "admin")
        eski_login = type(obj).objects.filter(pk=obj.pk).values_list("username", flat=True).first() if change else None
        if not _asosiy_adminmi(request.user) and obj.username == asosiy and eski_login != asosiy:
            # faqat asosiy admin «admin» loginini bera oladi
            raise PermissionDenied(f"«{asosiy}» loginini faqat asosiy admin beradi.")
        eski_faol = type(obj).objects.filter(pk=obj.pk).values_list("is_active", flat=True).first() if change else None
        super().save_model(request, obj, form, change)
        # «Active» o'zgardimi — profil inline'i saqlangandan KEYIN qo'llanadi (save_related),
        # aks holda inline eski telegram_chat_id ni qaytarib yozib qo'yardi
        request._faol_ozgardi = bool(change and eski_faol is not None and eski_faol != obj.is_active)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        # «Active» belgisi adminkada olib tashlansa — «Xodimlar» sahifasidagi «Bo'shatish» bilan bir xil:
        # Telegram uziladi, sana yoziladi; qayta qo'yilsa — bo'shatish izi tozalanadi (2026-11-23)
        if not getattr(request, "_faol_ozgardi", False):
            return
        from django.utils import timezone
        from .models import TelegramBindState
        obj = form.instance
        prof, _ = UserProfile.objects.get_or_create(user=obj)
        if not obj.is_active:
            prof.telegram_chat_id = ""
            prof.bosh_sana = timezone.now()
            prof.bosh_sabab = prof.bosh_sabab or "Adminkada nofaol qilindi"
            TelegramBindState.objects.filter(pending_user=obj).update(pending_user=None)
            messages.info(request, f"«{obj.username}» nofaol: Telegram bog'lanishi uzildi, sana yozildi.")
        else:
            prof.bosh_sana, prof.bosh_sabab = None, ""
        prof.save(update_fields=["telegram_chat_id", "bosh_sana", "bosh_sabab"])

    def user_change_password(self, request, id, form_url=""):
        # Boshqa superuser'ning parolini faqat ASOSIY admin o'zgartiradi
        from django.core.exceptions import PermissionDenied as _PD
        maqsad = self.get_object(request, id)
        if maqsad is not None and maqsad.is_superuser and maqsad.pk != request.user.pk \
                and not _asosiy_adminmi(request.user):
            raise _PD("Boshqa adminning parolini faqat asosiy admin o'zgartiradi.")
        return super().user_change_password(request, id, form_url)

    def get_queryset(self, request):
        # Foydalanuvchilarni faqat superuser boshqaradi; boshqa staff — faqat o'zini ko'radi
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(pk=request.user.pk)

    @admin.display(description="Firma")
    def firma_nomi(self, obj):
        prof = getattr(obj, "profile", None)
        return prof.firma if prof and prof.firma_id else "—"

    @admin.display(description="Faoliyat")
    def faoliyat_tugma(self, obj):
        """Xodim (bo'shatilgan ham) tizimga nima kiritgani — faqat admin ko'radi."""
        return format_html('<a class="button" href="/xodim/{}/faoliyat/" title="Limit, haftalik, to\'lov, so\'rovlar">📋 Faoliyat</a>', obj.pk)

    @admin.display(description="Tekshirish")
    def sifatida_kirish_tugma(self, obj):
        """Admin xodim ko'zi bilan tizimni tekshiradi (parolsiz kirish)."""
        if obj.is_superuser or not obj.is_active:
            return "—"
        return format_html(
            '<a class="button" href="/sifatida-kirish/{}/" '
            'onclick="return confirm(\'«{}» sifatida kirasizmi?\');">👤 Sifatida kirish</a>',
            obj.pk, obj.username)


User = get_user_model()
admin.site.unregister(User)
admin.site.register(User, UserAdmin)


class MaterialRequestItemInline(admin.TabularInline):
    model = MaterialRequestItem
    extra = 0
    fields = ["name", "unit", "quantity", "note"]


@admin.register(MaterialRequest)
class MaterialRequestAdmin(FirmaScopedAdmin):
    list_display = ["id", "project", "created_by", "status", "created_at", "decided_by", "decided_at"]
    list_filter = ["status", "project"]
    search_fields = ["project__code", "project__name"]
    readonly_fields = ["status", "created_by", "created_at", "decided_by", "decided_at"]
    inlines = [MaterialRequestItemInline]


# ---------------------------------------------------------------------------
# ADMIN PANEL — FAQAT SUPERUSER (asosiy admin) uchun.
# Xodim (staff) belgisi bo'lsa ham superuser bo'lmasa kira olmaydi.
# Adminka logini ham umumiy /login/ sahifasi orqali o'tadi — shunda
# Telegram 2FA (agar admin bog'lagan bo'lsa) adminkani ham himoya qiladi.
# ---------------------------------------------------------------------------
from urllib.parse import urlencode

from django.shortcuts import redirect


def _admin_ruxsat(request):
    return bool(request.user.is_active and request.user.is_superuser)


def _admin_login_redirect(request, extra_context=None):
    nxt = request.GET.get("next") or "/admin/"
    return redirect("/login/?" + urlencode({"next": nxt}))


admin.site.has_permission = _admin_ruxsat
admin.site.login = _admin_login_redirect


# ---------------------------------------------------------------------------
# AMALLAR JURNALI (2026-11-23): adminkada va «Xodimlar» sahifasida kim, qachon, nimani
# qo'shdi/o'zgartirdi/o'chirdi. Faqat ko'rish — yozuvni hech kim tahrirlay/o'chira olmaydi.
# ---------------------------------------------------------------------------
from django.contrib.admin.models import LogEntry  # noqa: E402


@admin.register(LogEntry)
class LogEntryAdmin(admin.ModelAdmin):
    list_display = ["action_time", "user", "amal", "content_type", "object_repr", "izoh"]
    list_filter = ["action_flag", "user", "content_type"]
    search_fields = ["object_repr", "change_message", "user__username"]
    date_hierarchy = "action_time"
    list_select_related = ["user", "content_type"]

    @admin.display(description="Amal", ordering="action_flag")
    def amal(self, obj):
        return {1: "➕ Qo'shdi", 2: "✏️ O'zgartirdi", 3: "🗑 O'chirdi"}.get(obj.action_flag, "—")

    @admin.display(description="Tafsilot")
    def izoh(self, obj):
        return obj.get_change_message()

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


LogEntry._meta.verbose_name = "Amal"
LogEntry._meta.verbose_name_plural = "Amallar jurnali"

