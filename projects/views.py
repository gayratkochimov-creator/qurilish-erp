import datetime
import io
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from django.db.models import Prefetch, Sum

from .models import (_LINE_TOTAL, Firma, GrafikRow, LimitChangeItem,
                     LimitChangeRequest, LimitItem, Project, WeeklyRequest,
                     WeeklyRequestItem, limit_qatorlarini_qolla, tolovli_limit_qatori, sync_limit_items, hafta_qatorlarini_qayta_nomla)
from .roles import (
    can_access_project, is_admin, is_director, is_prorab, is_pto,
    visible_firmas, visible_projects,
)


from .xl import formulalar, xl_saqla  # noqa: E402 — Excel formula himoyasi


def _to_dec(v):
    """Excel katagidan Decimal (bo'sh/xato bo'lsa None)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    s = str(v).strip().replace(" ", "").replace(" ", "").replace(",", ".")
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _money(value):
    return f"{value:,.0f}".replace(",", " ")


def _firma_yoki_403(request, project):
    """Obyekt foydalanuvchining firmasiga tegishli bo'lmasa 403 (firma izolyatsiyasi)."""
    if not can_access_project(request.user, project):
        raise PermissionDenied("Бу объект сизга бириктирилмаган ёки бошқа фирмага тегишли.")
    return project

# eslatma: _qty pastda (bitta joyda) aniqlangan — oldin shu yerda dublikat bor edi


KIND_NOMI = {"material": "Material", "labor": "Ish haqi", "machinery": "Mashina chasti",
             "other": "Ko'zda tutilmagan xarajatlar", "avans": "Avans"}
KINDS = ("material", "labor", "machinery", "other")          # limit BYUDJETI toifalari
KIND_QISQA = {"material": "Материал", "labor": "Иш ҳақи", "machinery": "Машина ч.", "other": "Кўзда т."}
KIND_KIRILL = {"material": "Материал", "labor": "Иш ҳақи", "machinery": "Машина части",
               "other": "Кўзда тутилмаган", "avans": "Аванс"}                # Excel «Тури» устуни
KINDS_ALL = KINDS + ("avans",)                               # + avans (byudjetga kirmaydi, haftalikda bor)
AVANS_BLOK = "Аванс (умумий лимитга кирмайди)"

# Tasdiqlash zanjirida «jarayonda» statuslar:
# snab (snabjeniye ko'rigida) -> pto2 (PTO xulosasida) -> dir -> adm
LIM_JARAYON = ["snab", "pto2", "dir", "prov", "adm"]
# PAKET O'CHIQ (2026-12-11, foydalanuvchi: «ҳафталикда занжир алоҳида бўлсин, олдингидай»): haftalik umumiy
# limitga bog'lanmaydi — har biri o'z zanjirida mustaqil. Saqlash bitta (limit + haftalik qoralamasi birga).
PAKET_YOQ = True


def _limit_tasdiq_holati(lim):
    """Haftalikni keyingi bosqichga YUBORISH sharti (foydalanuvchi qarori, 2026-11-26):
    umumiy limit TO'LIQ tasdiqlangan bo'lishi kerak. Aks holda haftalik faqat qoralama
    bo'lib saqlanadi. (True, "") yoki (False, sabab)."""
    if lim is None:
        return True, ""
    if lim.requests.filter(status__in=LIM_JARAYON).exists():
        return False, "Умумий лимит ўзгариши ҳали тасдиқ занжирида"
    if not lim.items.exists() and (lim.project.budget_total or Decimal("0")) <= 0:
        return False, "Умумий лимит ҳали тасдиқланмаган"
    return True, ""


def _provlar():
    """Barcha faol proverchiklar (firmalararo — har qanday firma obyektini tekshiradi)."""
    from django.contrib.auth import get_user_model
    return list(get_user_model().objects.filter(is_active=True, is_superuser=False, profile__role="prov")
                .order_by("username"))


def _prov_bor(firma=None):
    """Tizimda proverchik bormi? Bo'lsa zanjir: direktor -> proverchik -> admin
    (proverchik firmaga bog'lanmagan — har qanday obyektni tekshiradi)."""
    return bool(_provlar())


def _provlarga_xabar(request, matn):
    """Hamma proverchikka tizim banneri + Telegram (yuboruvchining o'ziga emas).
    Qaytaradi: xabar matni qo'shimchasi."""
    nomlar, tg_n = [], 0
    for u in _provlar():
        if u.pk == request.user.pk:
            continue
        _, tg = _lj_xabar_yubor(matn, u, request.user)
        nomlar.append(u.username)
        tg_n += 1 if tg else 0
    if not nomlar:
        return ""
    return f" Proverchik(lar)ga Telegram: {', '.join(nomlar)}" + (f" ({tg_n} ta yuborildi)." if tg_n else " (bot bog'lanmagan).")


def _snab_bor(p):
    """Obyektga snabjeniye xodimi biriktirilganmi?"""
    from .models import UserProfile
    return UserProfile.objects.filter(role="snab", projects=p).exists()


def _limit_boshlangich(p):
    """Yangi limit so'rovining boshlang'ich bosqichi:
    DOIM snabjeniye (2026-12-11, foydalanuvchi: «имзоламаса кейинги этапга ўтмасин»): xodim biriktirilmagan
    bo'lsa ham bosqich o'tkazib yuborilmaydi — so'rov kutib turadi, admin biriktiradi yoki o'zi imzolaydi."""
    return "snab"


def _limit_yubor_xabar(status):
    return ("Limit snabjeniye ko'rigiga yuborildi. Zanjir: snabjeniye → PTO xulosasi → direktor → admin."
            if status == "snab" else
            "Limit direktor tasdig'iga yuborildi. Direktor, so'ng admin tasdiqlagach kuchga kiradi.")


def _lj_url(lim, **params):
    """Limit jadvali manzili — RAQAMLI limit bilan (?limit=N&...)."""
    url = reverse("limit_jadval", args=[lim.project_id]) + f"?limit={lim.raqam}"
    for k, v in params.items():
        url += f"&{k}={v}"
    return url


def _lj_joriy(p, request):
    """?limit=<raqam> ko'rsatilgan limit; bo'lmasa obyektning joriy (oxirgi) limiti."""
    r = (request.GET.get("limit") or "").strip()
    if r.isdigit():
        lim = p.limitlar.filter(raqam=int(r)).first()
        if lim is not None:
            return lim
    return p.joriy_limit()


def _items_by_kind(items):
    """Qatorlarni kategoriya bo'yicha yig'ish: {kind: summa}."""
    d = {k: Decimal("0.00") for k in KINDS}
    for it in items:
        k = it.kind if it.kind in d else "material"
        d[k] += (it.quantity or Decimal("0")) * (it.unit_price or Decimal("0"))
    return d


def _limit_oshish(lim, qoshimcha, exclude_request_id=None):
    """Berilgan qatorlar limitdan oshadimi?

    `qoshimcha` — {kind: summa}. Tasdiqlangan sarf hisobga olinadi
    (`exclude_request_id` berilsa, o'sha so'rov sarfdan chiqariladi — qayta
    tasdiqlashda o'zini ikki marta sanamaslik uchun).
    Ro'yxat qaytaradi: har bir oshgan kategoriya bo'yicha tushuntirish.
    Limiti 0 bo'lgan (belgilanmagan) kategoriya tekshirilmaydi.
    """
    qs = WeeklyRequestItem.objects.filter(
        request__limit=lim,
        request__status=WeeklyRequest.Status.APPROVED,
    )
    if exclude_request_id:
        qs = qs.exclude(request_id=exclude_request_id)
    sarf = {k: Decimal("0.00") for k in KINDS}
    for r in qs.values("kind").annotate(s=Sum(_LINE_TOTAL)):
        if r["kind"] in sarf:
            sarf[r["kind"]] = r["s"] or Decimal("0.00")

    # Shu RAQAMLI limitning tur bo'yicha summasi (qatorlardan); qatorsiz eski limitda —
    # obyekt darajasidagi raqam
    chek = {k: Decimal("0.00") for k in KINDS}
    for r in lim.items.values("kind").annotate(s=Sum(_LINE_TOTAL)):
        if r["kind"] in chek:
            chek[r["kind"]] = r["s"] or Decimal("0.00")
    if not any(chek.values()) and lim.raqam == 1:
        project = lim.project
        chek = {"material": project.limit_material or Decimal("0.00"),
                "labor": project.limit_labor or Decimal("0.00"),
                "machinery": project.limit_machinery or Decimal("0.00"),
                "other": project.limit_other or Decimal("0.00")}
    oshgan = []
    for k in KINDS:
        so_ralgan = qoshimcha.get(k, Decimal("0.00"))
        if so_ralgan <= 0 or chek[k] <= 0:
            continue
        qoldiq = chek[k] - sarf[k]
        if so_ralgan > qoldiq:
            oshgan.append(
                f"{KIND_NOMI[k]}: qoldiq {_money(max(qoldiq, Decimal('0')))}, "
                f"so'ralmoqda {_money(so_ralgan)} "
                f"(oshadi: {_money(so_ralgan - qoldiq)})"
            )
    return oshgan


def _hafta_sana_xatosi(lim, ws, we, exclude_id=None):
    """Haftalik so'rov sanalarini tekshiradi. Xato bo'lsa matn, bo'lmasa None qaytaradi."""
    if we < ws:
        return (f"Hafta oxiri ({we:%d.%m.%Y}) hafta boshidan ({ws:%d.%m.%Y}) oldin bo'lishi mumkin emas.")
    if (we - ws).days > 31:
        return (f"Davr juda uzun ({(we - ws).days + 1} kun). Haftalik so'rov 31 kundan oshmasin.")
    qs = lim.weekly_requests.filter(week_start=ws, week_end=we)
    if exclude_id:
        qs = qs.exclude(id=exclude_id)
    if qs.exists():
        return (f"Bu obyektda {ws:%d.%m.%Y} — {we:%d.%m.%Y} davri uchun so'rov allaqachon mavjud. "
                f"Mavjudini tahrirlang yoki boshqa davr tanlang.")
    return None


def _limitga_yangi_materiallar(req):
    """Haftalik so'rovdagi, umumiy limitda YO'Q materiallarni umumiy limitga qo'shadi.

    Miqdor = 0 → limit SUMMASI oshmaydi, material faqat loyiha ro'yxatiga kiradi.
    Shu sabab `recompute_limits()` CHAQIRILMAYDI: tarkibi bo'sh, lekin limiti
    raqamli kiritilgan obyektlarda u limitni nolga tushirib yuborardi.
    Qo'shilgan nomlar ro'yxatini qaytaradi.
    """
    lim = req.limit or req.project.joriy_limit()
    p = lim.project
    # Kalit — nom + BLOK + tur: boshqa blok/blokchada shu nom bo'lsa ham bu blokda yo'q → qo'shiladi
    mavjud = {_lj_key(li.name, li.bolim, li.kind) for li in lim.items.all()}
    yangi, korilgan = [], set()
    for it in req.items.all():
        nom = (it.name or "").strip()
        kalit = _lj_key(nom, it.bolim, it.kind)
        if not nom or kalit in mavjud or kalit in korilgan:
            continue
        korilgan.add(kalit)
        yangi.append(LimitItem(
            project=p, limit=lim, kind=it.kind, name=nom, unit=it.unit or "",
            quantity=Decimal("0"), unit_price=it.unit_price or Decimal("0"),
            bolim=(it.bolim or "").strip()[:200],   # bo'lim qoldig'i to'g'ri yurishi uchun
        ))
    if yangi:
        LimitItem.objects.bulk_create(yangi)
    return [li.name for li in yangi]


RANGLAR = {
    "limitsiz": "#8a8d90",
    "normal": "#107e3e",
    "limitga yaqin": "#e9730c",
    "RUXSAT KERAK": "#bb0000",
}

HOLAT_CLASS = {
    "normal": "ok",
    "limitga yaqin": "warn",
    "RUXSAT KERAK": "bad",
    "limitsiz": "",
}


def _holat(limit, sarf):
    """Limit holatini bir joyda aniqlash (model bilan bir xil mantiq)."""
    if limit <= 0:
        return "limitsiz"
    if sarf > limit:
        return "RUXSAT KERAK"
    if sarf / limit >= Decimal("0.9"):
        return "limitga yaqin"
    return "normal"


# Haftalik narx umumiy limit narxidan shuncha FOIZdan ko'p farq qilsa — qator
# «narx o'zgargan» sanaladi: PTO izoh yozishi shart, tasdiqlovchiga farq ko'rinadi
NARX_FARQ_FOIZ = Decimal("5")


def _narx_farq_foiz(limit_narx, narx):
    """Narx farqi foizda (limit narxiga nisbatan). Limit narxi 0 bo'lsa — 0."""
    if not limit_narx or limit_narx <= 0:
        return Decimal("0")
    return ((narx - limit_narx) / limit_narx * 100).quantize(Decimal("0.1"))


def _nom_kalit(kind, name):
    return (kind, (name or "").strip().lower())


def _joriy_narxlar(p):
    """Har QATOR (nom + blok + tur) uchun JORIY narx — shu qatorning ENG OXIRGI tasdiqlangan haftalik
    narxi. {_lj_key: narx}. Boshqa blok/blokchadagi shu nomning narxi olinmaydi (2026-11-17).
    Hali so'ralmagan qatorlar ro'yxatda bo'lmaydi (limit narxi qoladi)."""
    joriy = {}
    qs = (WeeklyRequestItem.objects
          .filter(request__project=p, request__status=WeeklyRequest.Status.APPROVED)
          .order_by("request__week_start", "request_id", "id")
          .values_list("kind", "name", "bolim", "unit_price"))
    for kind, name, bolim, narx in qs:
        joriy[_lj_key(name, bolim, kind)] = narx     # oxirgisi g'olib
    return joriy


def _narx_tahlil(p):
    """REJA — BAJARILGAN — QOLGAN — NARX FARQI (nom+bo'lim kesimida).

    Limit MIQDOR bilan nazorat qilinadi, pul JORIY narx bilan hisoblanadi:
      bajarilgan  = tasdiqlangan haftaliklar (haqiqiy summa → o'rtacha narx)
      qolgan      = (limit miqdori − bajarilgan miqdor) × JORIY narx  (prognoz)
      joriy narx  = shu nomdagi eng oxirgi tasdiqlangan haftalik narxi,
                    hali so'ralmagan bo'lsa — limit narxi
      narx farqi  = bajarilgan + qolgan prognozi − limit summasi
                    (faqat NARX ta'siri; miqdor oshishi bunga kirmaydi —
                     u avvalgidek «qoldi: manfiy» / «oshgan» bilan ko'rsatiladi)
    Qaytaradi: (qatorlar {kalit: {...}}, toifa jami {kind: {...}}, umumiy {...})
    kalit = nom|bo'lim (kichik harf) — bolim_qoldiq bilan bir xil.
    """
    joriy_map = _joriy_narxlar(p)
    qat = {}
    # Limitda YO'Q (nom+bo'lim mos kelmagan) tasdiqlangan qatorlar — toifa jamiga
    # kiradi, aks holda «joriy narxda kerak» sarflangandan kam chiqib qoladi
    yoq = {k: Decimal("0") for k in KINDS}
    for li in p.limit_items.all().order_by("id"):
        k = _lj_key(li.name, li.bolim, li.kind)
        d = qat.get(k)
        if d is None:
            d = qat[k] = {
                "kind": li.kind, "name": li.name, "bolim": li.bolim, "unit": li.unit,
                "limit_qty": Decimal("0"), "limit_sum": Decimal("0"),
                "limit_price": li.unit_price or Decimal("0"),
                "fakt_qty": Decimal("0"), "fakt_sum": Decimal("0"),
            }
        d["limit_qty"] += li.quantity
        d["limit_sum"] += li.total
        d["fakt_qty"] += li.boshlangich_qty or 0
        d["fakt_sum"] += li.boshlangich_sum or 0
    for wi in (WeeklyRequestItem.objects
               .filter(request__project=p, request__status=WeeklyRequest.Status.APPROVED)):
        k = _lj_key(wi.name, wi.bolim, wi.kind)
        d = qat.get(k)
        if d is None:
            yoq[wi.kind if wi.kind in yoq else "material"] += wi.total
            continue
        d["fakt_qty"] += wi.quantity
        d["fakt_sum"] += wi.total

    kat = {k: {"limit_sum": Decimal("0"), "fakt_sum": yoq[k],
               "prognoz": Decimal("0"), "farq": Decimal("0"), "ozgargan": 0}
           for k in KINDS}
    for d in qat.values():
        # bir nom bir necha qatorda turli narxda bo'lsa — o'rtacha limit narxi
        # (tiyingacha yaxlitlangan BITTA qiymat hamma hisobda ishlatiladi)
        if d["limit_qty"] > 0:
            d["limit_price"] = (d["limit_sum"] / d["limit_qty"]).quantize(Decimal("0.01"))
        lp = d["limit_price"]
        d["joriy"] = joriy_map.get(_lj_key(d["name"], d["bolim"], d["kind"]), lp)
        d["fakt_avg"] = ((d["fakt_sum"] / d["fakt_qty"]).quantize(Decimal("0.01"))
                         if d["fakt_qty"] > 0 else Decimal("0"))
        d["qolgan_qty"] = d["limit_qty"] - d["fakt_qty"]
        qolgan = max(d["qolgan_qty"], Decimal("0"))
        # prognoz: qolgan (manfiy bo'lsa 0) × joriy narx
        d["prognoz"] = (qolgan * d["joriy"]).quantize(Decimal("0.01"))
        # narx farqi: sarflangan qism (haqiqiy − limit narxida) + kutilayotgan qism
        d["farq_sarf"] = (d["fakt_sum"] - d["fakt_qty"] * lp).quantize(Decimal("0.01"))
        d["farq_kut"] = (qolgan * (d["joriy"] - lp)).quantize(Decimal("0.01"))
        d["farq"] = d["farq_sarf"] + d["farq_kut"]
        d["farq_foiz"] = _narx_farq_foiz(lp, d["joriy"])
        d["narx_ozgargan"] = d["joriy"] != lp
        kk = kat[d["kind"]] if d["kind"] in kat else kat["material"]
        kk["limit_sum"] += d["limit_sum"]
        kk["fakt_sum"] += d["fakt_sum"]
        kk["prognoz"] += d["prognoz"]
        kk["farq"] += d["farq"]
        if d["narx_ozgargan"]:
            kk["ozgargan"] += 1
    umum = {n: sum((kat[k][n] for k in KINDS), Decimal("0"))
            for n in ("limit_sum", "fakt_sum", "prognoz", "farq")}
    umum["ozgargan"] = sum(kat[k]["ozgargan"] for k in KINDS)
    umum["yoq"] = sum(yoq.values(), Decimal("0"))   # limitda yo'q qatorlar summasi
    # Ishlarni JORIY narxda tugatish uchun jami kerak bo'ladigan pul
    umum["kerak"] = umum["fakt_sum"] + umum["prognoz"]
    return qat, kat, umum


def _farq_str(v):
    """Narx farqi matni: +1 200 000 / −300 000 / — (nol)."""
    if not v:
        return "—"
    return ("+" if v > 0 else "−") + _money(abs(v))


@login_required
def sarf_tafsilot(request):
    """Dashboard «Haftalik sarf dinamikasi» ustuni bosilganda (2026-12-01, foydalanuvchi: «ноябр учун
    босганда нима учун ишлаган, қанча ишлаган — прораб сўровига ўхшаган кўринишда»).
    ?hafta=YYYY-MM-DD (hafta boshi) yoki ?oy=YYYY-MM; ?firma=<id>. Faqat TASDIQLANGAN haftalik qatorlar."""
    import datetime as _dt

    from django.http import HttpResponseBadRequest
    from django.template.loader import render_to_string
    qs = WeeklyRequestItem.objects.filter(request__status="approved",
                                          request__project__in=visible_projects(request.user))
    firma_id = request.GET.get("firma") or ""
    if firma_id.isdigit():
        qs = qs.filter(request__project__firma_id=firma_id)
    OYLAR = ["Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun", "Iyul", "Avgust", "Sentabr", "Oktabr",
             "Noyabr", "Dekabr"]
    try:
        if request.GET.get("oy"):
            y, m = (int(x) for x in request.GET["oy"].split("-")[:2])
            qs = qs.filter(request__week_start__year=y, request__week_start__month=m)
            sarlavha = f"{OYLAR[m - 1]} {y}"
        else:
            d = _dt.date.fromisoformat(request.GET.get("hafta") or "")
            qs = qs.filter(request__week_start=d)
            sarlavha = f"{d:%d.%m} – {d + _dt.timedelta(days=6):%d.%m.%Y}"
    except (ValueError, IndexError):
        return HttpResponseBadRequest("davr noto'g'ri")
    CHEK = 3000
    items = list(qs.select_related("request__project", "request__limit")
                   .order_by("request__week_start", "request__project__code", "request_id", "id")[:CHEK + 1])
    kesildi = len(items) > CHEK
    items = items[:CHEK]
    toifa = {k: Decimal("0") for k in ("material", "labor", "machinery", "other", "avans")}
    qatorlar, jami = [], Decimal("0")
    for it in items:
        w = it.request
        s = (it.quantity * it.unit_price).quantize(Decimal("0.01"))
        jami += s
        toifa[it.kind] = toifa.get(it.kind, Decimal("0")) + s
        url = reverse("limit_jadval", args=[w.project_id]) + (
            f"?limit={w.limit.raqam if w.limit_id else 1}&korinish=amaldagi&hafta={w.pk}")
        qatorlar.append({"sana": f"{w.week_start:%d.%m}–{w.week_end:%d.%m}", "url": url,
                         "obyekt": w.project.code, "obyekt_nomi": w.project.name,
                         "kind": it.kind, "turi": KIND_NOMI.get(it.kind, it.kind).replace(" xarajatlar", ""),
                         "nomi": it.name, "bolim": it.bolim, "izoh": it.note, "birlik": it.unit,
                         "miqdor": _qty(it.quantity), "narx": _money(it.unit_price), "summa": _money(s)})
    toifalar = [{"nom": KIND_NOMI[k].replace(" xarajatlar", ""), "summa": _money(v)}
                for k, v in toifa.items() if v or k != "avans"]
    html = render_to_string("projects/_sarf_tafsilot.html", {
        "sarlavha": sarlavha, "qatorlar": qatorlar, "soni": len(qatorlar), "kesildi": kesildi,
        "toifalar": toifalar, "jami": _money(jami)}, request=request)
    from django.http import HttpResponse
    return HttpResponse(html)


@login_required
def dashboard(request):
    firma_id = request.GET.get("firma") or ""
    if not firma_id.isdigit():      # noto'g'ri qiymat 500 bermasin
        firma_id = ""
    obyektlar = visible_projects(request.user).order_by("code")
    if firma_id:
        obyektlar = obyektlar.filter(firma_id=firma_id)
    qatorlar = []
    jami_limit = Decimal("0.00")
    jami_mat = Decimal("0.00")
    jami_lab = Decimal("0.00")
    jami_mach = Decimal("0.00")
    jami_oth = Decimal("0.00")
    from .models import obyekt_yigindilar
    _Y = obyekt_yigindilar(obyektlar)
    for p in obyektlar:
        split = _Y[p.pk]["kind"]
        mat, lab, mach, oth = split["material"], split["labor"], split["machinery"], split["other"]
        sarf = mat + lab + mach + oth
        limit = p.budget_total or Decimal("0.00")
        holat = _holat(limit, sarf)
        foiz = float(sarf) / float(limit) * 100 if limit else 0
        jami_limit += limit
        jami_mat += mat
        jami_lab += lab
        jami_mach += mach
        jami_oth += oth
        qatorlar.append({
            "obj": p,
            "limit_str": _money(limit),
            "sarf_str": _money(sarf),
            "mat_str": _money(mat),
            "lab_str": _money(lab),
            "mach_str": _money(mach),
            "oth_str": _money(oth),
            "qoldiq_str": _money(limit - sarf),
            "holat": holat,
            "rang": RANGLAR.get(holat, "#6c757d"),
            "holat_class": HOLAT_CLASS.get(holat, ""),
            "foiz": round(foiz),
            "foiz_bar": min(round(foiz), 100),
        })
    jami_sarf = jami_mat + jami_lab + jami_mach + jami_oth

    from django.db.models import DecimalField, ExpressionWrapper, F, Sum
    _LT = ExpressionWrapper(F("quantity") * F("unit_price"),
                            output_field=DecimalField(max_digits=20, decimal_places=2))

    _lq = visible_projects(request.user)
    if firma_id:
        _lq = _lq.filter(firma_id=firma_id)
    la = _lq.aggregate(m=Sum("limit_material"), l=Sum("limit_labor"),
                       k=Sum("limit_machinery"), o=Sum("limit_other"))
    lim_mat = la["m"] or Decimal("0")
    lim_lab = la["l"] or Decimal("0")
    lim_mach = la["k"] or Decimal("0")
    lim_oth = la["o"] or Decimal("0")

    def _pct(part, whole):
        return round(float(part) / float(whole) * 100) if whole else 0

    foiz_used = _pct(jami_sarf, jami_limit)
    foiz_bar = min(foiz_used, 100)

    tot = jami_limit or Decimal("1")
    c1 = float(lim_mat) / float(tot) * 100
    c2 = c1 + float(lim_lab) / float(tot) * 100
    c3 = c2 + float(lim_mach) / float(tot) * 100
    donut = ("conic-gradient(#0a6ed1 0 %.2f%%, #5899da %.2f%% %.2f%%, "
             "#89c3f0 %.2f%% %.2f%%, #c7d9ee %.2f%% 100%%)"
             % (c1, c1, c2, c2, c3, c3))

    kategoriyalar = [
        {"nom": "Material", "rang": "#2a78d6", "limit_str": _money(lim_mat), "sarf_str": _money(jami_mat),
         "pct": _pct(jami_mat, lim_mat), "bar": min(_pct(jami_mat, lim_mat), 100)},
        {"nom": "Ish haqi", "rang": "#eb6834", "limit_str": _money(lim_lab), "sarf_str": _money(jami_lab),
         "pct": _pct(jami_lab, lim_lab), "bar": min(_pct(jami_lab, lim_lab), 100)},
        {"nom": "Mashina chasti", "rang": "#1baf7a", "limit_str": _money(lim_mach), "sarf_str": _money(jami_mach),
         "pct": _pct(jami_mach, lim_mach), "bar": min(_pct(jami_mach, lim_mach), 100)},
        {"nom": "Ko'zda tutilmagan", "rang": "#eda100", "limit_str": _money(lim_oth), "sarf_str": _money(jami_oth),
         "pct": _pct(jami_oth, lim_oth), "bar": min(_pct(jami_oth, lim_oth), 100)},
    ]

    # haftalik sarf grafigi (tasdiqlangan)
    _cq = WeeklyRequestItem.objects.filter(
        request__status="approved", request__project__in=visible_projects(request.user))
    if firma_id:
        _cq = _cq.filter(request__project__firma_id=firma_id)
    crows = list(
        _cq.values("request__week_start").annotate(s=Sum(_LT)).order_by("request__week_start")
    )
    W, H = 640, 170
    pts, labels = [], []
    if crows:
        vals = [float(r["s"] or 0) for r in crows]
        labels = [r["request__week_start"].strftime("%d.%m") for r in crows]
        mx = max(vals) or 1
        n = len(vals)
        for i, v in enumerate(vals):
            x = (i / max(n - 1, 1)) * W
            y = H - (v / mx) * (H - 26) - 10
            pts.append((round(x, 1), round(y, 1)))
        if n == 1:
            pts = [(0, pts[0][1]), (W, pts[0][1])]
            labels = [labels[0], labels[0]]
    line_pts = " ".join(f"{x},{y}" for x, y in pts)
    area_pts = (f"0,{H} " + line_pts + f" {W},{H}") if pts else ""

    # amaliy ko'rsatkichlar (jiddiy nazorat)
    from .models import Firma, LimitChangeRequest
    oshgan = sum(1 for q in qatorlar if q["holat"] == "RUXSAT KERAK")
    yaqin = sum(1 for q in qatorlar if q["holat"] == "limitga yaqin")
    limitli = sum(1 for q in qatorlar if q["obj"].budget_total > 0)
    _pq = LimitChangeRequest.objects.filter(
        status__in=LIM_JARAYON, project__in=visible_projects(request.user))
    if firma_id:
        _pq = _pq.filter(project__firma_id=firma_id)
    pending_count = _pq.count()
    qolgan_foiz = max(0, 100 - foiz_used)

    # Chart.js uchun raqamli ma'lumot
    cat_values = [float(lim_mat), float(lim_lab), float(lim_mach), float(lim_oth)]
    # Halqa: tur bo'yicha SARF + qolgan (kulrang) = umumiy limit — markazdagi «N% ishlatilgan» bilan mos
    cat_sarf = [float(jami_mat), float(jami_lab), float(jami_mach), float(jami_oth)]
    cat_qolgan = max(float(jami_limit) - sum(cat_sarf), 0.0)
    # Haftalar UZLUKSIZ: sarf bo'lmagan hafta 0 bilan to'ldiriladi (vaqt o'qi siqilmasin, 2026-11-22)
    import datetime as _dt
    _hafta = []
    for r_ in crows:
        ws_ = r_["request__week_start"]
        if _hafta:
            cur = _hafta[-1][0] + _dt.timedelta(days=7)
            if (ws_ - cur).days <= 7 * 52:
                while (ws_ - cur).days >= 7:
                    _hafta.append((cur, 0.0))
                    cur += _dt.timedelta(days=7)
        _hafta.append((ws_, float(r_["s"] or 0)))
    wk_labels = [d.strftime("%d.%m") for d, _ in _hafta]
    wk_values = [v for _, v in _hafta]
    wk_tips = [f"{d:%d.%m} – {d + _dt.timedelta(days=6):%d.%m.%Y}" for d, _ in _hafta]
    wk_months = [d.strftime("%Y-%m") for d, _ in _hafta]
    wk_iso = [d.isoformat() for d, _ in _hafta]          # ustun bosilganda — tafsilot (sarf_tafsilot)
    wk_rows = [{"sana": t, "summa": _money(v)} for t, v in zip(wk_tips, wk_values)]

    _tab = request.GET.get("tab")
    if _tab == "tasdiqlar" and request.user.is_superuser:
        active_tab = "tasdiqlar"
    else:
        active_tab = "korish"
    # Tasdiqlar tabi: DIREKTOR o'z navbatini (dir) ko'radi, ADMIN o'z navbatini (adm/submitted).
    # Superuser ikkalasini ham ko'radi (avval direktor navbati).
    from .roles import is_director
    from .roles import is_snab as _is_snab_f
    # Direktor navbati: haqiqiy direktor YOKI ASOSIY admin (admin1/2 emas)
    from .roles import is_asosiy_admin as _asosiy_f
    _dir = (is_director(request.user) and not request.user.is_superuser)         or _asosiy_f(request.user)
    _adm = is_admin(request.user)
    _snb = _is_snab_f(request.user)
    _pto_f = is_pto(request.user)
    from .roles import is_prov as _is_prov_f, is_asosiy_prov
    _prv = _is_prov_f(request.user)
    tas_lim, tas_wk, tas_lim2, tas_wk2 = [], [], [], []
    tas_lim_s, tas_lim_p2, tas_lim_pr = [], [], []
    tas_wk_s, tas_wk_p2, tas_wk_pr = [], [], []
    # TEZLIK (2026-11-29): barcha kerakli bosqichlar BITTA chaqiruvda, keyin holat bo'yicha ajratiladi
    _kerak = ([("prov")] if (_prv or _adm) else []) + (["dir"] if (_dir or _adm) else []) + (["adm"] if _adm else [])         + (["snab"] if (_snb or _adm) else []) + (["pto2"] if _pto_f else [])
    _tl, _tw = _tasdiqlar_data(_kerak, user=request.user) if _kerak else ([], [])

    def _ajrat(st):
        if st not in _kerak:
            return [], []
        ws = "submitted" if st == "adm" else st
        return ([x for x in _tl if x["obj"].status == st], [x for x in _tw if x["obj"].status == ws])
    tas_lim_pr, tas_wk_pr = _ajrat("prov")
    tas_lim, tas_wk = _ajrat("dir")
    tas_lim2, tas_wk2 = _ajrat("adm")
    tas_lim_s, tas_wk_s = _ajrat("snab")
    tas_lim_p2, tas_wk_p2 = _ajrat("pto2")
    # Grafik tasdiqlash navbatlari (limit zanjiriga o'xshash)
    from .models import GrafikTasdiq, GrafikKunlik
    graf_dir, graf_adm, graf_prov = [], [], []
    _vp = visible_projects(request.user)
    if _dir:
        graf_dir = list(GrafikTasdiq.objects.filter(
            status="dir", project__in=_vp
        ).select_related("project", "yubordi"))
    if _prv or _adm:
        graf_prov = list(GrafikTasdiq.objects.filter(
            status="prov", project__in=_vp
        ).select_related("project", "yubordi", "director_by"))
    if _adm:
        graf_adm = list(GrafikTasdiq.objects.filter(
            status="adm", project__in=_vp
        ).select_related("project", "yubordi", "director_by", "prov_by"))
    # Grafik KUNLIK hisobotlari (2026-12-02): prorab -> PTO -> direktor -> proverchik -> admin

    def _kun(st):
        return list(GrafikKunlik.objects.filter(status=st, project__in=_vp)
                    .select_related("project", "kiritdi").order_by("sana"))
    _pto_haq = _pto_f and not request.user.is_superuser
    kun_pto = _kun("pto") if (_pto_haq or _asosiy_f(request.user)) else []
    kun_dir = _kun("dir") if _dir else []
    kun_prov = _kun("prov") if (_prv or _adm) else []
    kun_adm = _kun("adm") if _adm else []
    tas_show = _dir or _adm or _snb or _prv or bool(tas_lim_p2) or bool(tas_wk_p2) or bool(kun_pto)
    from django.utils import timezone as _tz
    _h = _tz.localtime().hour
    greeting = "Xayrli tong" if _h < 12 else ("Xayrli kun" if _h < 18 else "Xayrli kech")

    kontekst = {
        "is_pto": is_pto(request.user),
        "active_tab": active_tab,
        "tas_lim": tas_lim, "tas_wk": tas_wk,          # direktor navbati
        "tas_lim2": tas_lim2, "tas_wk2": tas_wk2,      # admin navbati
        "tas_lim_s": tas_lim_s,                        # snabjeniye navbati
        "tas_lim_p2": tas_lim_p2,                      # PTO xulosasi navbati
        "tas_lim_pr": tas_lim_pr,                      # proverchik navbati
        "tas_wk_s": tas_wk_s, "tas_wk_p2": tas_wk_p2, "tas_wk_pr": tas_wk_pr,   # haftalik zanjir navbatlari
        "is_director": _dir, "is_snab": _snb, "is_prov": _prv, "tas_show": tas_show,
        "prov_asosiy": is_asosiy_prov(request.user),
        "tas_adm": _adm,                               # admin — istalgan bosqichdan orqaga qaytaradi
        "graf_dir": graf_dir, "graf_adm": graf_adm,    # grafik tasdiqlash navbatlari
        "graf_prov": graf_prov,
        "kun_pto": kun_pto, "kun_dir": kun_dir, "kun_prov": kun_prov, "kun_adm": kun_adm,
        # ADMIN uchun (2026-11-26, foydalanuvchi talabi): «Tasdiqlar»da faqat ADMINga kelganlar sanaladi va
        # ko'rinadi; boshqa bosqichdagilar (snab/PTO/direktor/proverchik) — yashirin, tugma bilan ochiladi
        "tas_count": ((len(tas_lim2) + len(tas_wk2) + len(graf_adm) + len(kun_adm)) if _adm else
                      (len(tas_lim) + len(tas_wk) + len(tas_lim2) + len(tas_wk2)
                       + len(tas_lim_s) + len(tas_lim_p2) + len(tas_lim_pr) + len(graf_dir) + len(graf_adm)
                       + len(tas_wk_s) + len(tas_wk_p2) + len(tas_wk_pr)
                       + len(graf_prov) + len(kun_pto) + len(kun_dir) + len(kun_prov))),
        "tas_boshqa": (len(tas_lim) + len(tas_wk) + len(graf_dir) + len(tas_lim_s) + len(tas_wk_s)
                       + len(tas_lim_p2) + len(tas_wk_p2) + len(tas_lim_pr) + len(tas_wk_pr)
                       + len(graf_prov) + len(kun_pto) + len(kun_dir) + len(kun_prov)),
        "greeting": greeting,
        "qatorlar": qatorlar,
        "cat_values": cat_values,
        "cat_sarf": cat_sarf,
        "cat_qolgan": cat_qolgan,
        "wk_labels": wk_labels,
        "wk_values": wk_values,
        "wk_tips": wk_tips,
        "wk_months": wk_months,
        "wk_iso": wk_iso,
        "firma_id": firma_id,
        "wk_rows": wk_rows,
        "wk_limit": float(jami_limit),
        "jami_limit_str": _money(jami_limit),
        "jami_sarf_str": _money(jami_sarf),
        "jami_mat_str": _money(jami_mat),
        "jami_lab_str": _money(jami_lab),
        "jami_mach_str": _money(jami_mach),
        "jami_oth_str": _money(jami_oth),
        "jami_qoldiq_str": _money(jami_limit - jami_sarf),
        "soni": len(qatorlar),
        "foiz_used": foiz_used,
        "foiz_bar": foiz_bar,
        "qolgan_foiz": qolgan_foiz,
        "donut": donut,
        "kategoriyalar": kategoriyalar,
        "line_pts": line_pts,
        "area_pts": area_pts,
        "chart_w": W,
        "chart_h": H,
        "chart_labels": labels,
        "obyektlar_soni": len(qatorlar),
        "firmalar_soni": 1 if firma_id else visible_firmas(request.user).count(),
        "limitli": limitli,
        "oshgan": oshgan,
        "yaqin": yaqin,
        "pending_count": pending_count,
        "firmalar": visible_firmas(request.user).order_by("name"),
        "sel_firma": firma_id,
    }
    return render(request, "projects/dashboard.html", kontekst)


@login_required
def firmalar(request):
    """Obyektlar — tablar: «Hammasi» + har bir firma alohida."""
    firmalar_data = []
    all_objs = []
    tot_limit = Decimal("0")
    tot_sarf = Decimal("0")
    from .models import obyekt_yigindilar as _oy
    _Yf = _oy(visible_projects(request.user))
    for f in visible_firmas(request.user).order_by("name"):
        objs = []
        f_limit = Decimal("0")
        f_sarf = Decimal("0")
        for pr in visible_projects(request.user).filter(firma=f).order_by("code"):
            bt = pr.budget_total
            srf = _Yf.get(pr.pk, {}).get("sarf", Decimal("0"))
            f_limit += bt
            f_sarf += srf
            foiz = round(float(srf) / float(bt) * 100) if bt else 0
            row = {
                "obj": pr,
                "firma_name": f.name,
                "status": pr.get_status_display(),
                "status_key": pr.status,
                "location": pr.location or "",
                "start": pr.start_date,
                "end": pr.end_date,
                "has_limit": bt > 0,
                "limit_str": _money(bt),
                "sarf_str": _money(srf),
                "qoldiq_str": _money(bt - srf),
                "foiz": foiz,
                "bar": min(foiz, 100),
                "rang": "#ba1a1a" if foiz > 100 else ("#b45309" if foiz >= 90 else "#2563eb"),
            }
            objs.append(row)
            all_objs.append(row)
        tot_limit += f_limit
        tot_sarf += f_sarf
        firmalar_data.append({
            "obj": f,
            "objects": objs,
            "count": len(objs),
            "limit_str": _money(f_limit),
            "sarf_str": _money(f_sarf),
            "qoldiq_str": _money(f_limit - f_sarf),
            "foiz": round(float(f_sarf) / float(f_limit) * 100) if f_limit else 0,
        })
    hammasi = {
        "objects": all_objs,
        "count": len(all_objs),
        "limit_str": _money(tot_limit),
        "sarf_str": _money(tot_sarf),
        "qoldiq_str": _money(tot_limit - tot_sarf),
    }
    return render(request, "projects/firmalar.html", {
        "firmalar": firmalar_data,
        "hammasi": hammasi,
        "soni": len(firmalar_data),
    })


def _qty(x):
    """Miqdorni chiroyli format qilish (3 xonagacha, ortiqcha nol tashlanadi)."""
    x = Decimal(x or 0)
    s = f"{x:,.3f}".replace(",", " ")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


@login_required
def m29(request):
    """M-29 — material sarfining reja-fakt tahlili.

    Reja  = tasdiqlangan haftalik so'rovlardagi material qatorlari.
    Fakt  = ombordan chiqim (rasxod) — StockMovement OUT.
    Material nomi + o'lchov birligi bo'yicha birlashtiriladi.
    """
    from django.db.models import DecimalField, ExpressionWrapper, F, Sum
    from ombor.models import StockMovement

    _LT = ExpressionWrapper(F("quantity") * F("unit_price"),
                            output_field=DecimalField(max_digits=20, decimal_places=2))

    firma_id = request.GET.get("firma") or ""
    obj_id = request.GET.get("obyekt") or ""
    d1 = request.GET.get("d1") or ""
    d2 = request.GET.get("d2") or ""

    projs = visible_projects(request.user).order_by("code")
    if firma_id:
        projs = projs.filter(firma_id=firma_id)

    # --- REJA: tasdiqlangan haftalik material qatorlari ---
    reja_q = WeeklyRequestItem.objects.filter(
        request__status=WeeklyRequest.Status.APPROVED,
        kind=WeeklyRequestItem.Kind.MATERIAL,
        request__project__in=visible_projects(request.user),
    )
    if firma_id:
        reja_q = reja_q.filter(request__project__firma_id=firma_id)
    if obj_id:
        reja_q = reja_q.filter(request__project_id=obj_id)
    if d1:
        reja_q = reja_q.filter(request__week_start__gte=d1)
    if d2:
        reja_q = reja_q.filter(request__week_start__lte=d2)
    reja_rows = reja_q.values("name", "unit").annotate(qty=Sum("quantity"), summa=Sum(_LT))

    # --- FAKT: ombor chiqimi (OUT — miqdor/summa manfiy ishorali) ---
    fakt_q = StockMovement.objects.filter(
        direction=StockMovement.OUT, project__in=visible_projects(request.user))
    if firma_id:
        fakt_q = fakt_q.filter(project__firma_id=firma_id)
    if obj_id:
        fakt_q = fakt_q.filter(project_id=obj_id)
    if d1:
        fakt_q = fakt_q.filter(date__gte=d1)
    if d2:
        fakt_q = fakt_q.filter(date__lte=d2)
    fakt_rows = fakt_q.values("material__name", "material__unit").annotate(
        qty=Sum("quantity"), summa=Sum("total_cost"))

    def _key(n, u):
        return ((n or "").strip().lower(), (u or "").strip().lower())

    data = {}

    def _slot(name, unit):
        k = _key(name, unit)
        if k not in data:
            data[k] = {"name": name or "—", "unit": unit or "—",
                       "reja_qty": Decimal("0"), "reja_sum": Decimal("0"),
                       "fakt_qty": Decimal("0"), "fakt_sum": Decimal("0")}
        return data[k]

    for r in reja_rows:
        s = _slot(r["name"], r["unit"])
        s["reja_qty"] += r["qty"] or Decimal("0")
        s["reja_sum"] += r["summa"] or Decimal("0")
    for r in fakt_rows:
        s = _slot(r["material__name"], r["material__unit"])
        s["fakt_qty"] += abs(r["qty"] or Decimal("0"))
        s["fakt_sum"] += abs(r["summa"] or Decimal("0"))

    rows = []
    t_reja = Decimal("0")
    t_fakt = Decimal("0")
    n_perer = 0
    n_ekon = 0
    n_sarfsiz = 0
    for k in sorted(data.keys()):
        d = data[k]
        farq = d["fakt_sum"] - d["reja_sum"]
        # holat_kod — jadvaldagi belgi: bad (qizil) / ok (yashil) / "" (neytral)
        if d["reja_sum"] == 0 and d["fakt_sum"] > 0:
            holat, rang, kod = "Rejasiz sarf", "#b91c1c", "bad"
            n_perer += 1
        elif farq > 0:
            holat, rang, kod = "Pererasxod", "#b91c1c", "bad"
            n_perer += 1
        elif d["fakt_sum"] == 0 and d["fakt_qty"] == 0:
            # 2026-12-15 (foydalanuvchi): fakt hali yo'q — bu tejash emas, «Sarf yo'q» (neytral)
            holat, rang, kod = "Sarf yo'q", "#64748b", ""
            n_sarfsiz += 1
        elif farq < 0:
            holat, rang, kod = "Ekonomiya", "#15803d", "ok"
            n_ekon += 1
        else:
            holat, rang, kod = "Norma", "#64748b", ""
        t_reja += d["reja_sum"]
        t_fakt += d["fakt_sum"]
        rows.append({
            "name": d["name"],
            "unit": d["unit"],
            "reja_qty": _qty(d["reja_qty"]),
            "reja_sum": _money(d["reja_sum"]),
            "fakt_qty": _qty(d["fakt_qty"]),
            "fakt_sum": _money(d["fakt_sum"]),
            "farq_sum": _money(abs(farq)),
            "farq_neg": farq < 0,
            "farq_zero": farq == 0,
            "holat": holat,
            "holat_kod": kod,
            "rang": rang,
        })

    farq_jami = t_fakt - t_reja
    sel_obj = projs.filter(id=obj_id).first() if obj_id else None

    kontekst = {
        "rows": rows,
        "soni": len(rows),
        "reja_jami": _money(t_reja),
        "fakt_jami": _money(t_fakt),
        "farq_jami": _money(abs(farq_jami)),
        "farq_neg": farq_jami < 0,
        "farq_zero": farq_jami == 0,
        "n_perer": n_perer,
        "n_ekon": n_ekon,
        "n_sarfsiz": n_sarfsiz,
        "firmalar": visible_firmas(request.user).order_by("name"),
        "obyektlar": projs,
        "sel_firma": firma_id,
        "sel_obj": obj_id,
        "sel_obj_name": (f"{sel_obj.code} — {sel_obj.name}") if sel_obj else "",
        "d1": d1,
        "d2": d2,
    }
    return render(request, "projects/m29.html", kontekst)


@login_required
def virtual_ofis(request):
    """Virtual ofis — har biri o'z vazifasiga ega avtomat agentlar.
    Har agent ERP ma'lumotini skanerlaydi va vazifalar/ogohlantirishlar chiqaradi."""
    from django.utils import timezone
    from django.urls import reverse as _rev
    from ombor.models import StockBalance
    today = timezone.localdate()

    agents = []

    def _u_obj(pid):
        return _rev("project_detail", args=[pid])

    # 1) Limit nazoratchisi
    tasks = []
    from .models import obyekt_yigindilar as _oy2
    _vp0 = visible_projects(request.user)
    _Ya = _oy2(_vp0)
    for p in _vp0.select_related("firma"):
        lim = p.budget_total
        if lim <= 0:
            continue
        sarf = _Ya[p.pk]["sarf"]
        if sarf > lim:
            tasks.append({"text": f"{p.code} — {p.name}: limitdan oshgan ({_money(sarf)} / {_money(lim)})",
                          "level": "bad", "url": _u_obj(p.id)})
        elif float(sarf) / float(lim) >= 0.9:
            tasks.append({"text": f"{p.code} — {p.name}: limitga yaqin ({round(float(sarf)/float(lim)*100)}%)",
                          "level": "warn", "url": _u_obj(p.id)})
    agents.append({"name": "Limit nazoratchisi", "role": "Obyekt limitlarini kuzatadi",
                   "av": "L", "tasks": tasks})

    # 2) Tasdiq kotibi
    tasks = []
    _vp = visible_projects(request.user)
    lc = LimitChangeRequest.objects.filter(status__in=LIM_JARAYON, project__in=_vp).count()
    wc = WeeklyRequest.objects.filter(status__in=WK_JARAYON, project__in=_vp).count()
    if lc:
        tasks.append({"text": f"{lc} ta limit o'zgartirish so'rovi tasdiq kutmoqda",
                      "level": "warn", "url": _rev("tasdiqlar")})
    if wc:
        tasks.append({"text": f"{wc} ta haftalik so'rov tasdiq kutmoqda",
                      "level": "warn", "url": _rev("tasdiqlar")})
    agents.append({"name": "Tasdiq kotibi", "role": "Tasdiq kutayotgan so'rovlarni yig'adi",
                   "av": "T", "tasks": tasks})

    # 3) Ombor nazoratchisi
    tasks = []
    low = (StockBalance.objects.select_related("material", "warehouse")
           .filter(quantity__lte=0))
    if not request.user.is_superuser:
        low = low.filter(warehouse__project__in=visible_projects(request.user))
    low = low.order_by("warehouse__name")[:30]
    for b in low:
        tasks.append({"text": f"{b.material.name} — {b.warehouse.kod_nom}: qoldiq {_qty(b.quantity)} (tugagan)",
                      "level": "bad", "url": _rev("ombor")})
    agents.append({"name": "Ombor nazoratchisi", "role": "Tugagan/kam material qoldiqlarini topadi",
                   "av": "O", "tasks": tasks})

    # 4) Muddat agenti
    tasks = []
    for p in visible_projects(request.user).filter(status="active").exclude(end_date__isnull=True):
        if p.end_date < today:
            tasks.append({"text": f"{p.code} — {p.name}: muddati o'tgan ({p.end_date:%d.%m.%Y})",
                          "level": "bad", "url": _u_obj(p.id)})
        elif (p.end_date - today).days <= 14:
            tasks.append({"text": f"{p.code} — {p.name}: {(p.end_date - today).days} kun qoldi ({p.end_date:%d.%m.%Y})",
                          "level": "warn", "url": _u_obj(p.id)})
    agents.append({"name": "Muddat agenti", "role": "Obyekt muddatlarini nazorat qiladi",
                   "av": "M", "tasks": tasks})

    # 5) Sarf tahlilchisi (kategoriya bo'yicha pererasxod)
    tasks = []
    KAT = [("Material", "limit_material", "material"), ("Ish haqi", "limit_labor", "labor"),
           ("Mashina chasti", "limit_machinery", "machinery"),
           ("Ko'zda tutilmagan", "limit_other", "other")]
    for p in _vp0:
        if p.budget_total <= 0:
            continue
        split = _Ya[p.pk]["kind"]
        for nom, lf, key in KAT:
            klim = getattr(p, lf) or Decimal("0")
            ksarf = split[key]
            if klim > 0 and ksarf > klim:
                tasks.append({"text": f"{p.code}: «{nom}» pererasxod ({_money(ksarf)} / {_money(klim)})",
                              "level": "bad", "url": _u_obj(p.id)})
    agents.append({"name": "Sarf tahlilchisi", "role": "Kategoriya bo'yicha pererasxodni aniqlaydi",
                   "av": "S", "tasks": tasks})

    # umumiy holat
    for a in agents:
        a["count"] = len(a["tasks"])
        a["bad"] = sum(1 for t in a["tasks"] if t["level"] == "bad")
        a["ok"] = a["count"] == 0
    jami_vazifa = sum(a["count"] for a in agents)
    band_agent = sum(1 for a in agents if a["count"] > 0)

    return render(request, "projects/virtual_ofis.html", {
        "agents": agents, "jami_vazifa": jami_vazifa,
        "band_agent": band_agent, "agent_soni": len(agents),
    })


def _hafta_jadval_guruhlar(w, lim_cache, fakt_cache):
    """Bitta haftalik so'rov uchun limit-jadval ko'rinishi:
    UMUMIY | BAJARILGAN | QOLGAN | shu hafta — bo'limlab, blok yakunlari bilan.
    lim_cache/fakt_cache — loyiha bo'yicha keshlangan xaritalar (ko'p so'rovda tez)."""
    pid = w.limit_id or w.project_id
    if pid not in lim_cache:
        lk = {}
        for li in (w.limit.items.all() if w.limit_id else w.project.limit_items.all()):
            k = _lj_key(li.name, li.bolim, li.kind)
            d = lk.setdefault(k, {"qty": Decimal("0"), "sum": Decimal("0"),
                                  "price": li.unit_price})
            d["qty"] += li.quantity - (li.boshlangich_qty or 0)
            d["sum"] += li.total
        lim_cache[pid] = lk
        fk_ = {}
        for fi in WeeklyRequestItem.objects.filter(
                **({"request__limit_id": pid} if w.limit_id else {"request__project_id": pid}),
                request__status="approved"):
            k = _lj_key(fi.name, fi.bolim, fi.kind)
            d = fk_.setdefault(k, {"qty": Decimal("0"), "sum": Decimal("0")})
            d["qty"] += fi.quantity
            d["sum"] += fi.total
        fakt_cache[pid] = fk_
    lk, fkm = lim_cache[pid], fakt_cache[pid]
    kor, gr, tartib = set(), {}, []
    u_j = f_j = w_j = Decimal("0")
    for it in w.items.all():
        k = _lj_key(it.name, it.bolim, it.kind)
        l = lk.get(k)
        f = fkm.get(k, {"qty": Decimal("0"), "sum": Decimal("0")})
        split = k in kor
        kor.add(k)
        kal = (it.bolim or "").strip()
        if kal not in gr:
            gr[kal] = {"bolim": kal, "rows": [], "u": Decimal("0"),
                       "f": Decimal("0"), "w": Decimal("0")}
            tartib.append(kal)
        g = gr[kal]
        row = {
            "name": it.name, "izoh": it.note, "unit": it.unit or "—",
            "split": split, "lim_bor": l is not None,
            "u_qty": _qty(l["qty"]) if l and not split else "",
            "u_price": _money(l["price"]) if l and not split else "",
            "u_sum": _money(l["sum"]) if l and not split else "",
            "f_qty": _qty(f["qty"]) if l and not split else "",
            "f_sum": _money(f["sum"]) if l and not split else "",
            "q_qty": _qty(l["qty"] - f["qty"]) if l and not split else "",
            "q_sum": _money(l["sum"] - f["sum"]) if l and not split else "",
            "w_qty": _qty(it.quantity), "w_price": _money(it.unit_price),
            "w_sum": _money(it.total),
        }
        g["rows"].append(row)
        u0 = l["sum"] if l and not split else Decimal("0")
        f0 = f["sum"] if l and not split else Decimal("0")
        g["u"] += u0; g["f"] += f0; g["w"] += it.total
        u_j += u0; f_j += f0; w_j += it.total
    groups = []
    for kal in tartib:
        g = gr[kal]
        groups.append({"bolim": kal, "rows": g["rows"],
                       "u_str": _money(g["u"]), "f_str": _money(g["f"]),
                       "q_str": _money(g["u"] - g["f"]), "w_str": _money(g["w"])})
    return {"groups": groups, "u_jami_str": _money(u_j), "f_jami_str": _money(f_j),
            "q_jami_str": _money(u_j - f_j), "w_jami_str": _money(w_j)}


@login_required
def haftalik_tarix(request):
    """Tasdiqdan o'tgan (eski) haftalik limitlar tarixi — filtr bilan ko'rish."""
    firma_id = request.GET.get("firma") or ""
    obj_id = request.GET.get("obyekt") or ""
    d1 = request.GET.get("d1") or ""
    d2 = request.GET.get("d2") or ""
    holat = request.GET.get("holat") or "approved"  # approved / submitted / draft / all

    projs = visible_projects(request.user).order_by("code")
    if firma_id:
        projs = projs.filter(firma_id=firma_id)

    qs = WeeklyRequest.objects.filter(
        project__in=visible_projects(request.user)).select_related(
        "project", "project__firma", "limit", "created_by", "approved_by").prefetch_related("items")
    if holat in ("approved", "submitted", "draft"):
        qs = qs.filter(status=holat)
    elif holat == "jarayon":
        qs = qs.filter(status__in=WK_JARAYON)
    if firma_id:
        qs = qs.filter(project__firma_id=firma_id)
    if obj_id:
        qs = qs.filter(project_id=obj_id)
    if d1:
        qs = qs.filter(week_start__gte=d1)
    if d2:
        qs = qs.filter(week_start__lte=d2)
    qs = qs.order_by("-week_start", "-id")

    rows = []
    t_jami = Decimal("0")
    lim_cache, fakt_cache = {}, {}
    ws_ = list(qs[:200])
    # TEZLIK (2026-11-29): har limit uchun 2 ta so'rov o'rniga — barcha limitlar qatorlari va
    # tasdiqlangan (bajarilgan) qatorlari 2 ta so'rovda oldindan keshga
    _lids = {w.limit_id for w in ws_ if w.limit_id}
    if _lids:
        for lid in _lids:
            lim_cache[lid], fakt_cache[lid] = {}, {}
        for li in LimitItem.objects.filter(limit_id__in=_lids).order_by("id"):
            d = lim_cache[li.limit_id].setdefault(_lj_key(li.name, li.bolim, li.kind),
                                                  {"qty": Decimal("0"), "sum": Decimal("0"), "price": li.unit_price})
            d["qty"] += li.quantity - (li.boshlangich_qty or 0)
            d["sum"] += li.total
        for lid, nm, bo, kd, q, pr in (WeeklyRequestItem.objects
                                       .filter(request__limit_id__in=_lids, request__status="approved")
                                       .values_list("request__limit_id", "name", "bolim", "kind", "quantity", "unit_price")):
            d = fakt_cache[lid].setdefault(_lj_key(nm, bo, kd), {"qty": Decimal("0"), "sum": Decimal("0")})
            d["qty"] += q
            d["sum"] += (q * pr).quantize(Decimal("0.01"))
    for w in ws_:
        s = {k: Decimal("0") for k in KINDS}
        cnt = 0
        for it in w.items.all():
            s[it.kind] = s.get(it.kind, Decimal("0")) + it.total
            cnt += 1
        jami = sum(s.values(), Decimal("0"))      # avans ham haftalik jamiga kiradi
        t_jami += jami
        rows.append({
            "detal": _hafta_jadval_guruhlar(w, lim_cache, fakt_cache),
            "id": w.id, "obj": w.project,
            "firma": w.project.firma.name if w.project.firma_id else "—",
            "week_start": w.week_start, "week_end": w.week_end, "number": w.number,
            "note": w.note,
            "kiritdi": w.created_by.username if w.created_by_id else "—",
            "kiritilgan": w.created_at,
            "tasdiqladi": w.approved_by.username if w.approved_by_id else "",
            "tasdiq_sana": w.approved_at,
            "is_approved": w.status == "approved",
            "mat_str": _money(s["material"]), "lab_str": _money(s["labor"]),
            "mach_str": _money(s["machinery"]), "oth_str": _money(s["other"]),
            "avans_str": _money(s.get("avans", Decimal("0"))),
            "jami_str": _money(jami), "soni": cnt,
        })

    sel_obj = projs.filter(id=obj_id).first() if obj_id else None
    kontekst = {
        "rows": rows, "soni": len(rows), "jami_str": _money(t_jami),
        "firmalar": visible_firmas(request.user).order_by("name"), "obyektlar": projs,
        "sel_firma": firma_id, "sel_obj": obj_id,
        "sel_obj_name": (f"{sel_obj.code} — {sel_obj.name}") if sel_obj else "",
        "d1": d1, "d2": d2, "holat": holat,
    }
    return render(request, "projects/haftalik_tarix.html", kontekst)


@login_required
def project_detail(request, pk):
    """Obyekt sahifasi — ESKI (Sirdaryo) qolip o'chirildi: hamma obyekt uchun yagona
    «Ал-Мотрудий» limit jadvali ochiladi. URL nomi saqlangan (eski havolalar, redirectlar)."""
    _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    return redirect("limit_jadval", pk=pk)


@login_required
def limit_narx_yangilash(request, pk):
    """Narx o'zgarganda umumiy limitni JORIY narxda yangilash so'rovi.

    Miqdorlar o'zgarmaydi — faqat narxi o'zgargan qatorlarning narxi oxirgi
    tasdiqlangan haftalik narxiga ko'tariladi/tushiriladi. Odatdagi zanjirdan
    o'tadi (snab → PTO2 → direktor → admin); admin bo'lsa to'g'ridan-to'g'ri.
    Narx hech qachon AVTOMATIK o'zgarmaydi — bu tasdiqlash zanjirini chetlab o'tish bo'lardi.
    """
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    lim = _lj_joriy(p, request)
    if not is_pto(request.user):
        raise PermissionDenied("Limit so'rovini faqat PTO yuboradi.")
    if request.method != "POST":
        return redirect("project_detail", pk=pk)
    if lim.requests.filter(status__in=LIM_JARAYON).exists():
        messages.error(request, "Tasdiq kutilayotgan so'rov bor — yangi so'rov yuborib bo'lmaydi.")
        return redirect("project_detail", pk=pk)

    joriy = _joriy_narxlar(p)
    items, ozgardi, sums = [], [], {k: Decimal("0") for k in KINDS}
    for li in lim.items.all().order_by("id"):
        narx = joriy.get(_lj_key(li.name, li.bolim, li.kind), li.unit_price)
        if narx != li.unit_price:
            ozgardi.append(f"{li.name} {_money(li.unit_price)} → {_money(narx)}")
        items.append({"kind": li.kind, "name": li.name, "unit": li.unit,
                      "quantity": li.quantity, "unit_price": narx, "note": li.note,
                      "bolim": li.bolim, "masul": li.masul,
                      "boshlangich_qty": li.boshlangich_qty, "boshlangich_sum": li.boshlangich_sum,
                      "tafsilot": li.tafsilot or [], "asl_id": li.id})
        if li.kind in sums:
            sums[li.kind] += (li.quantity * narx).quantize(Decimal("0.01"))
    if not ozgardi:
        messages.info(request, "Narxi o'zgargan qator yo'q — limit joriy narxlarda.")
        return redirect("project_detail", pk=pk)

    reason = ("Narx o'zgarishi (joriy narxda yangilash): " + "; ".join(ozgardi))[:255]
    if is_admin(request.user):
        with transaction.atomic():
            limit_qatorlarini_qolla(lim, items)   # ID bo'yicha — boshlang'ich/sana saqlanadi
            p.recompute_limits()
        messages.success(request, f"Limit joriy narxda yangilandi (admin). Umumiy limit: {_money(p.budget_total)}. "
                                  f"O'zgargan: {len(ozgardi)} qator.")
    else:
        _st = _limit_boshlangich(p)
        with transaction.atomic():
            req = LimitChangeRequest.objects.create(
                project=p, limit=lim,
                old_material=p.limit_material, old_labor=p.limit_labor,
                old_machinery=p.limit_machinery, old_other=p.limit_other,
                new_material=sums["material"], new_labor=sums["labor"],
                new_machinery=sums["machinery"], new_other=sums["other"],
                reason=reason, requested_by=request.user, status=_st,
            )
            LimitChangeItem.objects.bulk_create([LimitChangeItem(request=req, **it) for it in items])   # asl_id/boshlang'ich bilan
        messages.success(request, f"{len(ozgardi)} qator narxi joriy narxga yangilanib so'rov yuborildi. "
                                  + _limit_yubor_xabar(_st))
    return redirect("project_detail", pk=pk)


def _qayt_kod_yubor(request, tur, pk, obj_nomi, sabab, matn=None):
    """PTOga qaytarish uchun 6 xonali tasdiqlash kodini Telegramga yuboradi.
    Kod sessiyada saqlanadi (10 daqiqa, 3 urinish)."""
    import secrets
    import time
    kod = "".join(str(secrets.randbelow(10)) for _ in range(6))
    request.session["qayt_kod"] = {"kod": kod, "tur": tur, "pk": pk,
                                   "sabab": sabab, "ts": time.time(), "urin": 0}
    from .auth2fa import admin_chatlar, tg_send
    prof = getattr(request.user, "profile", None)
    chat = (getattr(prof, "telegram_chat_id", "") or "") if prof else ""
    chats = [chat] if chat else list(admin_chatlar())
    matn = (f"🔐 Tasdiqlash kodi: {kod}\n"
            + (matn or f"{obj_nomi} — {tur}ni PTOga qaytarish.") + "\n"
            f"So'radi: {request.user.username}. Kod 10 daqiqa amal qiladi.")
    yubordi = False
    for c in chats:
        try:
            if tg_send(c, matn, timeout=8, urinish=2):   # foydalanuvchi kutib turibdi — uzoq osilmasin
                yubordi = True
        except Exception:
            pass
    return yubordi


def _qayt_kod_tekshir(request, tur, pk, kod):
    """Sessiyadagi kod bilan solishtiradi. (sabab, xato) qaytaradi."""
    import time
    d = request.session.get("qayt_kod") or {}
    if d.get("tur") != tur or d.get("pk") != pk:
        return None, "Kod so'ralmagan — jarayonni qaytadan boshlang."
    if time.time() - d.get("ts", 0) > 600:
        request.session.pop("qayt_kod", None)
        return None, "Kod muddati o'tdi (10 daqiqa) — qaytadan boshlang."
    if d.get("urin", 0) >= 3:
        request.session.pop("qayt_kod", None)
        return None, "3 marta xato kiritildi — qaytadan boshlang."
    import secrets as _sec
    if not _sec.compare_digest(kod, d.get("kod", "")):
        d["urin"] = d.get("urin", 0) + 1
        request.session["qayt_kod"] = d
        return None, "Kod noto'g'ri — Telegramdagi kodni tekshirib qayta kiriting."
    sabab = d.get("sabab", "")
    request.session.pop("qayt_kod", None)
    return sabab, ""


@login_required
def limit_return_pto(request, pk):
    """ADMIN tasdiqlangan limitni PTOga QAYTARADI (kamchilik topilganda) —
    Telegram tasdiqlash KODI bilan. Joriy limit tarkibidan «PTO xulosasi»
    bosqichida yangi so'rov ochiladi; amaldagi limit yangi tasdiqqacha o'zgarmaydi."""
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    lim = _lj_joriy(p, request)
    if not is_admin(request.user):
        raise PermissionDenied("Limitni faqat admin qaytaradi.")
    if request.method != "POST":
        return redirect("project_detail", pk=pk)
    if lim.requests.filter(status__in=LIM_JARAYON).exists():
        messages.error(request, "Bu obyektda tasdiq kutilayotgan so'rov bor — avval uni yakunlang.")
        return redirect("project_detail", pk=pk)
    items = list(lim.items.all().order_by("id"))
    if not items:
        messages.error(request, "Limit tarkibi bo'sh — qaytaradigan narsa yo'q.")
        return redirect("project_detail", pk=pk)

    kod = (request.POST.get("kod") or "").strip()
    if not kod:
        # 1-bosqich: sabab keldi -> kod yuborib, tasdiqlash sahifasini ochamiz
        sabab = (request.POST.get("sabab") or "").strip()
        if not sabab:
            messages.error(request, "Qaytarish sababini (kamchilikni) yozing.")
            return redirect("project_detail", pk=pk)
        if not _qayt_kod_yubor(request, "limit", pk, f"{p.code} — {p.name}", sabab):
            messages.error(request, "Telegramga kod yuborib bo'lmadi — bot bog'lanishini tekshiring.")
            return redirect("project_detail", pk=pk)
        return render(request, "projects/qaytarish_kod.html", {
            "sarlavha": "Umumiy limitni PTOga qaytarish",
            "obj_nomi": f"{p.code} — {p.name}", "sabab": sabab,
            "action_url": reverse("limit_return_pto", args=[pk]),
            "bekor_url": reverse("project_detail", args=[pk]),
            "bosqich": "kod",
        })

    # 2-bosqich: kod tekshiriladi
    sabab, xato = _qayt_kod_tekshir(request, "limit", pk, kod)
    if xato:
        messages.error(request, xato)
        if "qaytadan" in xato:
            return redirect("project_detail", pk=pk)
        return render(request, "projects/qaytarish_kod.html", {
            "sarlavha": "Umumiy limitni PTOga qaytarish",
            "obj_nomi": f"{p.code} — {p.name}", "sabab": request.POST.get("sabab", ""),
            "action_url": reverse("limit_return_pto", args=[pk]),
            "bekor_url": reverse("project_detail", args=[pk]),
            "bosqich": "kod",
        })
    with transaction.atomic():
        req = LimitChangeRequest.objects.create(
            project=p, limit=lim,
            old_material=p.limit_material, old_labor=p.limit_labor,
            old_machinery=p.limit_machinery, old_other=p.limit_other,
            new_material=p.limit_material, new_labor=p.limit_labor,
            new_machinery=p.limit_machinery, new_other=p.limit_other,
            reason=(f"ADMIN QAYTARDI (kamchilik): {sabab}")[:500],
            requested_by=request.user, status="pto2",
        )
        LimitChangeItem.objects.bulk_create([
            LimitChangeItem(request=req, kind=it.kind, name=it.name, unit=it.unit,
                            quantity=it.quantity, unit_price=it.unit_price,
                            note=it.note, bolim=it.bolim, masul=it.masul,
                            asl=it, boshlangich_qty=it.boshlangich_qty, boshlangich_sum=it.boshlangich_sum,
                            tafsilot=it.tafsilot or [])
            for it in items
        ])
    messages.success(request,
        "Limit PTOga qaytarildi — PTO «Tasdiqlar»da tahrirlab, direktorga qayta yuboradi.")
    return redirect("project_detail", pk=pk)


@login_required
def weekly_return_pto(request, pk):
    """ADMIN tasdiqlangan HAFTALIK so'rovni PTOga qaytaradi — xuddi limit kabi:
    sabab + Telegram tasdiqlash kodi. So'rov qoralamaga qaytadi, limit tiklanadi."""
    req = get_object_or_404(WeeklyRequest.objects.select_related("project"), pk=pk)
    p = _firma_yoki_403(request, req.project)
    if not is_admin(request.user):
        raise PermissionDenied("Haftalikni faqat admin qaytaradi.")
    if req.status != WeeklyRequest.Status.APPROVED:
        messages.error(request, "Faqat tasdiqlangan haftalik so'rov qaytariladi.")
        return redirect("project_detail", pk=p.pk)
    # To'lov yozilgan so'rov qaytarilmaydi — berilgan pul hisobdan yo'qolib qolmasin
    from .models import Moliya as _M
    if _M.objects.filter(item__request=req).exists():
        messages.error(request, "Bu haftalikka to'lovlar yozilgan — PTOga qaytarib bo'lmaydi. "
                                "Avval moliya masalasini buxgalter bilan hal qiling.")
        return redirect("project_detail", pk=p.pk)
    nomi = f"{p.code} «{p.name}» — {req.week_start:%d.%m.%Y} haftalik"

    if request.method != "POST":
        return render(request, "projects/qaytarish_kod.html", {
            "sarlavha": "Haftalik so'rovni PTOga qaytarish",
            "obj_nomi": nomi, "sabab": "",
            "action_url": reverse("weekly_return_pto", args=[pk]),
            "bekor_url": reverse("project_detail", args=[p.pk]),
            "bosqich": "sabab",
        })

    kod = (request.POST.get("kod") or "").strip()
    if not kod:
        sabab = (request.POST.get("sabab") or "").strip()
        if not sabab:
            messages.error(request, "Qaytarish sababini (kamchilikni) yozing.")
            return redirect("weekly_return_pto", pk=pk)
        if not _qayt_kod_yubor(request, "haftalik", pk, nomi, sabab):
            messages.error(request, "Telegramga kod yuborib bo'lmadi — bot bog'lanishini tekshiring.")
            return redirect("project_detail", pk=p.pk)
        return render(request, "projects/qaytarish_kod.html", {
            "sarlavha": "Haftalik so'rovni PTOga qaytarish",
            "obj_nomi": nomi, "sabab": sabab,
            "action_url": reverse("weekly_return_pto", args=[pk]),
            "bekor_url": reverse("project_detail", args=[p.pk]),
            "bosqich": "kod",
        })

    sabab, xato = _qayt_kod_tekshir(request, "haftalik", pk, kod)
    if xato:
        messages.error(request, xato)
        if "qaytadan" in xato:
            return redirect("project_detail", pk=p.pk)
        return render(request, "projects/qaytarish_kod.html", {
            "sarlavha": "Haftalik so'rovni PTOga qaytarish",
            "obj_nomi": nomi, "sabab": request.POST.get("sabab", ""),
            "action_url": reverse("weekly_return_pto", args=[pk]),
            "bekor_url": reverse("project_detail", args=[p.pk]),
            "bosqich": "kod",
        })
    req.status = WeeklyRequest.Status.DRAFT
    req.approved_by = None
    req.approved_at = None
    req.reject_note = (f"ADMIN QAYTARDI (kamchilik): {sabab}")[:500]
    req.pto_notified = True
    req.save(update_fields=["status", "approved_by", "approved_at", "reject_note", "pto_notified"])
    messages.success(request,
        "Haftalik so'rov PTOga qaytarildi (qoralama) — limit tiklandi, PTO tahrirlab qayta yuboradi.")
    return redirect("project_detail", pk=p.pk)


def _tasdiqlar_data(status="dir", user=None):
    """Tasdiqlash markazi ma'lumoti: limit o'zgarishlari + haftalik so'rovlar.
    status='dir' — direktor navbati; status='adm' (limit) / 'submitted' (haftalik) — admin navbati.
    user berilsa — faqat o'sha foydalanuvchi firmasidagi so'rovlar (admin=hammasi)."""
    # status — bitta holat yoki holatlar ro'yxati (dashboard hammasini BITTA chaqiruvda oladi, 2026-11-29)
    _sts = [status] if isinstance(status, str) else list(status)
    _wk_sts = ["submitted" if x == "adm" else x for x in _sts]
    _proj_qs = visible_projects(user) if user is not None else None
    lreqs = LimitChangeRequest.objects.filter(status__in=_sts)
    if _proj_qs is not None:
        lreqs = lreqs.filter(project__in=_proj_qs)
    lreqs = (lreqs.select_related("project", "project__firma", "limit", "requested_by", "director_by",
                                  "snab_by", "pto2_by", "prov_by", "decided_by", "edited_by")
             .prefetch_related("proposed_items", "limit__items",
                               Prefetch("paket_haftalar", to_attr="_paket_wk",   # PAKET (2026-12-10)
                                        queryset=WeeklyRequest.objects.exclude(status__in=["draft", "approved"])))
             .order_by("-created_at"))
    LI_CLS = {"material": "mat", "labor": "lab", "machinery": "mach", "other": "oth", "avans": "av"}
    wreqs = WeeklyRequest.objects.filter(status__in=_wk_sts)
    if _proj_qs is not None:
        wreqs = wreqs.filter(project__in=_proj_qs)
    wreqs = list(wreqs.select_related("project", "project__firma", "limit", "created_by", "director_by",
                                      "snab_by", "pto2_by", "prov_by", "approved_by", "edited_by")
                 .prefetch_related("items", "limit__items").order_by("-week_start"))
    lreqs = list(lreqs)
    # TEZLIK (2026-11-29): har karta uchun alohida so'rov o'rniga — barcha limitlarning
    # tasdiqlangan (bajarilgan) qatorlari BITTA so'rovda: {limit_id: {kalit: {qty, sum}}}
    fakt_lim = {}
    _lids = {x.limit_id for x in lreqs} | {x.limit_id for x in wreqs}
    if _lids:
        for lid, nm, bo, kd, q, pr in (WeeklyRequestItem.objects
                                       .filter(request__limit_id__in=_lids, request__status="approved")
                                       .values_list("request__limit_id", "name", "bolim", "kind", "quantity", "unit_price")):
            d = fakt_lim.setdefault(lid, {}).setdefault(_lj_key(nm, bo, kd), {"qty": Decimal("0"), "sum": Decimal("0")})
            d["qty"] += q
            d["sum"] += (q * pr).quantize(Decimal("0.01"))   # WeeklyRequestItem.total bilan bir xil
    lim_list = []
    for r in lreqs:
        # Joriy tarkib bilan solishtirish — tasdiqlashdagi juftlash bilan BIR XIL tartibda,
        # shunda «yangi» / «o'zgargan» belgilari haqiqatga mos bo'ladi
        from collections import defaultdict, deque
        joriy = defaultdict(deque)
        for li in sorted(r.limit.items.all(), key=lambda x: x.id):   # prefetch'dan (order_by yangi so'rov ochardi)
            joriy[_lj_key(li.name, li.bolim, li.kind)].append(li)
        items = []
        for it in r.proposed_items.all():
            kalit = _lj_key(it.name, it.bolim, it.kind)
            navbat = joriy.get(kalit)
            eski = navbat.popleft() if navbat else None
            if eski is None:
                holat, eski_str = "yangi", ""
            elif (eski.quantity != it.quantity or eski.unit_price != it.unit_price
                  or eski.unit != it.unit or eski.note != it.note):
                holat = "ozgargan"
                eski_str = f"Oldin: {_qty(eski.quantity)} × {_money(eski.unit_price)} = {_money(eski.total)}"
            else:
                holat, eski_str = "", ""
            items.append({
                "id": it.id, "kind": it.kind,
                "kind_disp": it.get_kind_display(), "cls": LI_CLS.get(it.kind, "mat"),
                "name": it.name, "unit": it.unit or "—",
                "qty_str": _qty(it.quantity), "price_str": _money(it.unit_price),
                "sum_str": _money(it.total), "izoh": it.note,
                "bolim": it.bolim, "masul": it.masul,
                "holat": holat, "eski_str": eski_str,
                "sana": it.created_at or r.created_at,
                "_qty": it.quantity, "_price": it.unit_price, "_sum": it.total,
            })
        # Limit jadvali ko'rinishi: TAKLIF (umumiy) | BAJARILGAN | QOLGAN, bo'limlab
        lfakt = fakt_lim.get(r.limit_id, {})
        lkor = set()
        for it_ in items:
            k = _lj_key(it_["name"], it_["bolim"], it_["kind"])
            fk = lfakt.get(k, {"qty": Decimal("0"), "sum": Decimal("0")})
            birinchi = k not in lkor
            lkor.add(k)
            it_["f_qty"] = _qty(fk["qty"]) if birinchi else ""
            it_["f_sum"] = _money(fk["sum"]) if birinchi else ""
            it_["q_qty"] = _qty(it_["_qty"] - (fk["qty"] if birinchi else Decimal("0")))
            it_["q_sum"] = _money(it_["_sum"] - (fk["sum"] if birinchi else Decimal("0")))
            it_["_f"] = fk["sum"] if birinchi else Decimal("0")
        lgr, lgr_tartib = {}, []
        for it_ in items:
            kal = (it_["bolim"] or "").strip()
            if kal not in lgr:
                lgr[kal] = {"bolim": kal, "masul": it_["masul"], "rows": [],
                            "u": Decimal("0"), "f": Decimal("0")}
                lgr_tartib.append(kal)
            g_ = lgr[kal]
            if not g_["masul"] and it_["masul"]:
                g_["masul"] = it_["masul"]
            g_["rows"].append(it_)
            g_["u"] += it_["_sum"]; g_["f"] += it_["_f"]
        lgroups = []
        lu_j = lf_j = Decimal("0")
        # 2026-12-03 (tezlik + «faqat yangilari ko'rinsin»): tasdiqlangan limitga qo'shimcha so'rovda
        # kartada faqat YANGI/O'ZGARGAN qatorlar; o'zgarmaganlari (yuzlab) chizilmaydi — jadvalda ko'riladi
        farq_faqat = bool(r.limit and any(1 for _ in r.limit.items.all()))
        yashirin = 0
        for kal in lgr_tartib:
            g_ = lgr[kal]
            lu_j += g_["u"]; lf_j += g_["f"]
            qrows = g_["rows"]
            if farq_faqat:
                qrows = [x for x in qrows if x["holat"]]
                yashirin += len(g_["rows"]) - len(qrows)
                if not qrows:
                    continue
            lgroups.append({"bolim": kal, "masul": g_["masul"], "rows": qrows,
                            "u_str": _money(g_["u"]), "f_str": _money(g_["f"]),
                            "q_str": _money(g_["u"] - g_["f"])})
        lim_list.append({
            "obj": r,
            # PTO xulosasida «Snabga qaytarish» — snabjeniye imzolamagan bo'lsa ham, obyektga snab biriktirilgan
            # bo'lsa ko'rinadi (2026-11-27: admin to'g'ri PTOga qaytargan so'rovni PTO snabga qaytara olmadi)
            "snab_bor": True,   # snab bosqichi o'tkazib yuborilmaydi (2026-12-11) — doim qaytarsa bo'ladi
            "old_str": _money(r.old_total), "new_str": _money(r.new_total),
            "cats": [
                ("Material", _money(r.old_material), _money(r.new_material)),
                ("Ish haqi", _money(r.old_labor), _money(r.new_labor)),
                ("Mashina chasti", _money(r.old_machinery), _money(r.new_machinery)),
                ("Ko'zda tutilmagan", _money(r.old_other), _money(r.new_other)),
            ],
            "items": items, "groups": lgroups, "farq_faqat": farq_faqat, "yashirin": yashirin,
            "jadval_url": _lj_url(r.limit) if r.limit else "",
            "paket_wk": None if PAKET_YOQ else (r._paket_wk or [None])[0],   # PAKET (2026-12-10): birga yuradigan haftalik
            "u_jami_str": _money(lu_j), "f_jami_str": _money(lf_j),
            "q_jami_str": _money(lu_j - lf_j),
        })
    wk_list = []
    for w in wreqs:
        # Qatorlar — umumiy limit tarkibi bilan solishtiriladi.
        # «YANGI» = umumiy limitda yo'q (tasdiqlangach avtomatik qo'shiladi),
        # «BOSHQA NARX» = limitdagi narxdan farq qiladi.
        limit_map = {}
        for li in w.limit.items.all():
            limit_map.setdefault(_lj_key(li.name, li.bolim, li.kind), li)
        # Limit jadvali ustunlari uchun: (nom|bo'lim) -> umumiy / bajarilgan / qolgan
        lim_key = {}
        for li in w.limit.items.all():
            k = _lj_key(li.name, li.bolim, li.kind)
            d = lim_key.setdefault(k, {"qty": Decimal("0"), "sum": Decimal("0"),
                                       "price": li.unit_price})
            d["qty"] += li.quantity - (li.boshlangich_qty or 0)
            d["sum"] += li.total
        fakt_key = fakt_lim.get(w.limit_id, {})
        witems = []
        kor_key = set()
        narx_farq, narx_soni = Decimal("0"), 0   # so'rov bo'yicha narx farqi jami
        for it in w.items.all():
            li = limit_map.get(_lj_key(it.name, it.bolim, it.kind))
            farq_str, foiz_str = "", ""
            if li is None:
                holat, eski_str = "yangi", "Umumiy limitda yo'q — tasdiqlangach ro'yxatga qo'shiladi"
            elif li.unit_price != it.unit_price:
                holat = "ozgargan"
                farq = ((it.unit_price - li.unit_price) * it.quantity).quantize(Decimal("0.01"))
                foiz = _narx_farq_foiz(li.unit_price, it.unit_price)
                narx_farq += farq
                narx_soni += 1
                farq_str = _farq_str(farq)
                foiz_str = f"{'+' if foiz > 0 else ''}{foiz}%"
                eski_str = (f"Umumiy limitdagi narx: {_money(li.unit_price)} · farq {farq_str}"
                            + (f" ({foiz_str})" if li.unit_price else ""))
            else:
                holat, eski_str = "", ""
            k = _lj_key(it.name, it.bolim, it.kind)
            lk = lim_key.get(k)
            fk = fakt_key.get(k, {"qty": Decimal("0"), "sum": Decimal("0")})
            split = k in kor_key            # bir xil nom+bo'lim 2-marta (narx bo'lingan)
            kor_key.add(k)
            witems.append({
                "id": it.id,
                "kind_disp": it.get_kind_display(), "cls": LI_CLS.get(it.kind, "mat"),
                "name": it.name, "unit": it.unit or "—",
                "qty_str": _qty(it.quantity), "price_str": _money(it.unit_price),
                "sum_str": _money(it.total), "izoh": it.note,
                "bolim": it.bolim, "masul": "",
                "holat": holat, "eski_str": eski_str,
                "farq_str": farq_str, "foiz_str": foiz_str,
                "limit_narx_str": _money(li.unit_price) if li is not None else "",
                "sana": it.created_at or w.created_at,
                # Limit jadvali ustunlari (split qatorda takrorlanmaydi)
                "split": split, "lim_bor": lk is not None,
                "u_qty": _qty(lk["qty"]) if lk and not split else "",
                "u_price": _money(lk["price"]) if lk and not split else "",
                "u_sum": _money(lk["sum"]) if lk and not split else "",
                "f_qty": _qty(fk["qty"]) if lk and not split else "",
                "f_sum": _money(fk["sum"]) if lk and not split else "",
                "q_qty": _qty(lk["qty"] - fk["qty"]) if lk and not split else "",
                "q_sum": _money(lk["sum"] - fk["sum"]) if lk and not split else "",
                "_u": lk["sum"] if lk and not split else Decimal("0"),
                "_f": fk["sum"] if lk and not split else Decimal("0"),
                "_w": it.total,
            })
        # Bo'limlarga guruhlash (birinchi uchragan tartibda) + blok yakunlari
        wgr, wgr_tartib = {}, []
        for r_ in witems:
            kal = (r_["bolim"] or "").strip()
            if kal not in wgr:
                wgr[kal] = {"bolim": kal, "rows": [], "u": Decimal("0"),
                            "f": Decimal("0"), "w": Decimal("0")}
                wgr_tartib.append(kal)
            g_ = wgr[kal]
            g_["rows"].append(r_)
            g_["u"] += r_["_u"]; g_["f"] += r_["_f"]; g_["w"] += r_["_w"]
        wgroups = []
        u_j = f_j = w_j = Decimal("0")
        for kal in wgr_tartib:
            g_ = wgr[kal]
            u_j += g_["u"]; f_j += g_["f"]; w_j += g_["w"]
            wgroups.append({"bolim": kal, "rows": g_["rows"],
                            "u_str": _money(g_["u"]), "f_str": _money(g_["f"]),
                            "q_str": _money(g_["u"] - g_["f"]), "w_str": _money(g_["w"])})
        wk_list.append({
            "obj": w,
            "paket": bool(w.paket_limit_id) and not PAKET_YOQ,
            "jami_str": _money(sum((it.total for it in w.items.all()), Decimal("0.00"))),
            "soni": len(w.items.all()),
            "items": witems, "groups": wgroups,
            "u_jami_str": _money(u_j), "f_jami_str": _money(f_j),
            "q_jami_str": _money(u_j - f_j),
            # Direktor/admin tasdiqlashdan oldin narx farqini ko'rsin
            "narx_farq_str": _farq_str(narx_farq), "narx_farq_pos": narx_farq > 0,
            "narx_soni": narx_soni,
            # Admin tasdiqlashdan OLDIN limitdan oshishini ko'rsin
            "oshgan": _limit_oshish(w.limit, _items_by_kind(w.items.all()),
                                    exclude_request_id=w.id),
        })
    # ALOHIDA KARTALAR (2026-12-11, foydalanuvchi: «эски ҳолат қайтаринг»): limit va birga yuradigan haftalik — ikki karta
    return lim_list, wk_list


@login_required
def tasdiqlar(request):
    """Asosiy admin uchun tasdiqlash markazi (endi asosan «Limitlar» tab ichida)."""
    if not is_admin(request.user):
        raise PermissionDenied("Faqat asosiy admin.")
    lim_list, wk_list = _tasdiqlar_data("adm", user=request.user)   # faqat ADMIN bosqichi (2026-11-26)
    return render(request, "projects/tasdiqlar.html", {"lim_list": lim_list, "wk_list": wk_list})


def _kim(u):
    """Imzo uchun ko'rinadigan ism: «Ism Familiya (login)» — bir bosqichda ikki xodim (masalan ikki
    direktor) bo'lsa kim tasdiqlagani aniq bilinsin (2026-11-27)."""
    if u is None:
        return ""
    t = (u.get_full_name() or "").strip()
    return f"{t} ({u.username})" if t else u.username


def _bosqich_hamkasblar(req, status):
    """Shu bosqichda ishlay oladigan BARCHA faol xodimlar: snabjeniye va PTO (qoralama / PTO xulosasi) —
    obyektga biriktirilganlar, direktor — firmadagilar. Boshqa bosqichlar — bo'sh ro'yxat."""
    from django.contrib.auth import get_user_model
    qs = get_user_model().objects.filter(is_active=True, is_superuser=False)
    if status in ("draft", "pto2"):
        return list(qs.filter(profile__role="pto", profile__projects=req.project).order_by("username"))
    if status == "snab":
        return list(qs.filter(profile__role="snab", profile__projects=req.project).order_by("username"))
    if status == "dir":
        return list(qs.filter(profile__role="director", profile__firma=req.project.firma).order_by("username"))
    return []


def _tz_now():
    from django.utils import timezone as _tz
    return _tz.now()


def _lim_token(lim):
    """Amaldagi limit qatorlari holati belgisi: qator qo'shilsa/o'zgarsa/o'chirilsa yoki ruxsat
    o'zgarsa — o'zgaradi. Brauzerdagi saqlanmagan tahrir boshqa xodim o'zgarishidan eskirganini bildiradi."""
    from django.db.models import Count, Max, Q
    a = lim.items.aggregate(n=Count("id"), m=Max("id"), u=Max("updated_at"),
                            r=Count("id", filter=Q(tahrir_ruxsat=True)))
    return f"{a['n']}|{a['m']}|{a['u'].isoformat() if a['u'] else ''}|{a['r']}|{int(lim.tahrir_ruxsat)}"


def _wk_draft_token(draft):
    """Haftalik QORALAMA holati belgisi: har saqlashda qatorlar qayta yaratiladi (yangi id) —
    belgi o'zgaradi. Qoralama yo'q — «yoq»."""
    if draft is None:
        return "yoq"
    import hashlib
    ids = ",".join(str(i) for i in sorted(it.pk for it in draft.items.all()))
    return hashlib.md5(f"{draft.pk}|{draft.week_start}|{draft.week_end}|{ids}".encode()).hexdigest()[:16]


def _faol(u):
    """Bo'shatilgan (is_active=False) xodim bosqich egasi bo'lmaydi — None (2026-10-22):
    uning o'rniga obyektga biriktirilgan faol xodim davom ettiradi."""
    return u if (u is not None and u.is_active) else None


def _taklif_farq_soni(req, lim):
    """Tasdiqlangan limitga nisbatan taklifdagi TASDIQLANMAGAN o'zgarishlar soni (2026-12-03):
    yangi / o'zgargan / o'chiriladigan qatorlar. Bog'lash — asl_id bo'yicha (tasdiqdagi kabi)."""
    if req is None or lim is None:
        return None
    joriy = {li.pk: li for li in lim.items.all()}
    if not joriy:
        return None
    yangi = ozg = 0
    t_asl = set()
    for it in req.proposed_items.all():
        j = joriy.get(it.asl_id)
        if j is None:
            yangi += 1
            continue
        t_asl.add(j.pk)
        if ((j.quantity, j.unit_price) != (it.quantity, it.unit_price)
                or _lj_key(j.name, j.bolim, j.kind) != _lj_key(it.name, it.bolim, it.kind)):
            ozg += 1
    from .models import Moliya
    qolgan = [pk0 for pk0 in joriy if pk0 not in t_asl]
    tolovli = set(Moliya.objects.filter(limit_item_id__in=qolgan, bekor=False)
                  .values_list("limit_item_id", flat=True)) if qolgan else set()   # bitta so'rov (N+1 emas)
    ochir = sum(1 for pk0 in qolgan if pk0 not in tolovli)
    return {"yangi": yangi, "ozg": ozg, "ochir": ochir, "jami": yangi + ozg + ochir}


def _lim_qoralamaga_qaytar(request, req, sabab):
    from django.utils import timezone
    qayt = (redirect(_lj_url(req.limit or req.project.joriy_limit())) if request.POST.get("next") == "jadval"
            else redirect(reverse("dashboard") + "?tab=tasdiqlar"))
    # 2026-12-11: snabjeniye ham o'z bosqichidan PTO qoralamasiga qaytaradi (oldingi bosqich — PTO)
    from .roles import is_snab as _is_snab_q
    from .roles import is_asosiy_prov as _asos_prov_q
    # 2026-12-19: asosiy proverchik ham o'z bosqichidan PTO qoralamasiga qaytaradi (adminga o'tgach — yo'q)
    if not (is_admin(request.user) or (req.status == "snab" and _is_snab_q(request.user))
            or (req.status == "prov" and _asos_prov_q(request.user))):
        raise PermissionDenied("1-bosqichga (qoralamaga) admin, snabjeniye yoki proverchik (o'z bosqichida) qaytaradi.")
    if req.status not in LIM_JARAYON:
        messages.error(request, "So'rov zanjirda emas — qaytarib bo'lmaydi.")
        return qayt
    lim = req.limit or req.project.joriy_limit()
    if lim is not None and lim.requests.filter(status="draft").exclude(pk=req.pk).exists():
        messages.error(request, "Bu limitda boshqa qoralama bor — avval uni o'chiring yoki yuboring.")
        return qayt
    sabab = sabab or "сабаб кўрсатилмаган"
    req.status = "draft"
    for f in ("snab", "pto2", "director", "prov"):
        setattr(req, f + "_by", None)
        setattr(req, f + "_at", None)
    req.decision_note = f"↩ 1-BOSQICHGA QAYTARILDI ({request.user.username}): {sabab}"[:500]
    req.edited_by = request.user
    req.edited_at = timezone.now()
    req.save(update_fields=["status", "snab_by", "snab_at", "pto2_by", "pto2_at", "director_by", "director_at",
                            "prov_by", "prov_at", "decision_note", "edited_by", "edited_at"])
    oluvchi = _limit_bosqich_egasi(req, "pto2")
    tg = False
    if oluvchi is not None and oluvchi.pk != request.user.pk:
        _link = request.build_absolute_uri(_lj_url(lim)) if lim else ""
        _, tg = _lj_xabar_yubor(
            f"↩ «{req.project.name}» limit so'rovi sizga 1-BOSQICHGA (qoralama) QAYTARILDI "
            f"({request.user.username}). Sabab: {sabab}\n"
            f"Tuzatib, «Лимитни юбориш» bilan qayta yuboring — zanjir boshidan o'tadi: {_link}",
            oluvchi, request.user)
    messages.info(request, f"↩ So'rov 1-bosqichga (PTO qoralamasi) qaytarildi (sabab: {sabab})."
                           + (f" {oluvchi.username}ga xabar yuborildi"
                              + (" (Telegram yuborildi)." if tg else " (Telegram bog'lanmagan).")
                              if oluvchi is not None else ""))
    return qayt


def _limit_bosqich_egasi(req, status):
    """Limit so'rovining shu bosqichida javob beradigan foydalanuvchi: avval shu
    so'rovda o'sha bosqichni bajargan odam (faol bo'lsa), bo'lmasa obyekt/firmaga biriktirilgani."""
    from django.contrib.auth import get_user_model
    U = get_user_model()
    p = req.project
    if status == "snab":
        return _faol(req.snab_by) or (U.objects.filter(is_active=True, profile__projects=p, profile__role="snab")
                                      .order_by("username").first())
    if status == "pto2":
        return _faol(req.pto2_by) or _faol(req.requested_by) or (
            U.objects.filter(is_active=True, profile__projects=p, profile__role="pto").order_by("username").first())
    if status == "dir":
        return _faol(req.director_by) or (U.objects.filter(is_active=True, profile__firma=p.firma, profile__role="director")
                                          .order_by("username").first())
    if status == "prov":
        pr_ = _provlar()
        return _faol(req.prov_by) or (pr_[0] if pr_ else None)
    return None


LIM_BOSQICH_NOMI = {"snab": "Снабжения", "pto2": "ПТО хулосаси", "dir": "Директор", "prov": "Проверчик", "adm": "Админ"}


def _lim_qaytgan_joy(req):
    """Orqaga qaytarilgan so'rov qaysi bosqichga qayta yuboriladi (joriy bosqichdan KEYINGI bo'lsa)."""
    q = req.qaytargan_bosqich or ""
    if q in LIM_JARAYON and req.status in LIM_JARAYON and LIM_JARAYON.index(q) > LIM_JARAYON.index(req.status) + 1:
        return q
    return None


def _lim_bosqich_egasimi(u, req):
    """Joriy bosqich egasi (oldinga yuborish huquqi bilan bir xil)."""
    from .roles import is_snab, is_asosiy_prov, is_asosiy_admin
    st = req.status
    return bool(is_admin(u)
                or (st == "snab" and is_snab(u))
                or (st == "pto2" and is_pto(u))
                or (st == "dir" and ((is_director(u) and not u.is_superuser) or is_asosiy_admin(u)))
                or (st == "prov" and is_asosiy_prov(u)))


@login_required
def _limit_request_action_asl(request, pk):
    """Limit o'zgartirish so'rovini tasdiqlash / rad etish (admin)."""
    req = get_object_or_404(LimitChangeRequest, pk=pk)
    _firma_yoki_403(request, req.project)
    # «ack» — so'rov EGASI xabarni yopadi (admin bo'lishi shart emas)
    if request.method == "POST" and request.POST.get("action") == "ack":
        if req.requested_by_id == request.user.id:
            req.pto_notified = True
            req.save(update_fields=["pto_notified"])
        return redirect("project_detail", pk=req.project_id)
    from .roles import is_asosiy_admin, is_asosiy_prov, is_director, is_pto, is_snab
    S = LimitChangeRequest.Status
    from .roles import is_prov
    if not (is_director(request.user) or is_admin(request.user)
            or is_snab(request.user) or is_pto(request.user) or is_prov(request.user)):
        raise PermissionDenied("Faqat snabjeniye, PTO, direktor, proverchik yoki admin.")
    if request.method == "POST":
        a = request.POST.get("action")
        if a == "delitem":
            # Bitta taklif qatorini o'chirish — so'rov summalari qayta hisoblanadi.
            # Har kim FAQAT O'Z bosqichida o'chiradi: snab->snab, pto->pto2,
            # direktor->dir, admin->adm.
            _stage_ok = (req.status == S.ADM and is_admin(request.user)) or \
                        (req.status == S.DIR and
                         ((is_director(request.user) and not request.user.is_superuser)
                          or is_asosiy_admin(request.user))) or \
                        (req.status == S.SNAB and is_snab(request.user)) or \
                        (req.status == S.PTO2 and is_pto(request.user))
            it = req.proposed_items.filter(id=request.POST.get("item_id")).first()
            if req.status not in (S.SNAB, S.PTO2, S.DIR, S.ADM):
                messages.error(request, "Bu so'rov allaqachon ko'rib chiqilgan.")
            elif not _stage_ok:
                messages.error(request, "Bu so'rov sizning bosqichingizda emas.")
            elif it is None:
                messages.error(request, "Qator topilmadi.")
            elif req.proposed_items.count() <= 1:
                messages.error(request, "Oxirgi qatorni o'chirib bo'lmaydi — o'rniga so'rovni «Rad etish» qiling.")
            else:
                nom = it.name
                from django.utils import timezone as _tz2
                with transaction.atomic():
                    it.delete()
                    sums = {k: Decimal("0") for k in KINDS}
                    for x in req.proposed_items.all():
                        if x.kind in sums:
                            sums[x.kind] += x.total
                    req.new_material = sums["material"]
                    req.new_labor = sums["labor"]
                    req.new_machinery = sums["machinery"]
                    req.new_other = sums["other"]
                    req.edited_by = request.user
                    req.edited_at = _tz2.now()
                    req.save(update_fields=["new_material", "new_labor", "new_machinery",
                                            "new_other", "edited_by", "edited_at"])
                messages.info(request, f"«{nom}» qatori o'chirildi. Yangi umumiy: {_money(req.new_total)}.")
            return redirect(reverse("dashboard") + "?tab=tasdiqlar")
        from django.utils import timezone
        # SNABJENIYE bosqichi: snab → pto2 (narxlab PTOga qaytaradi)
        if a == "snab_return":
            if not (is_snab(request.user) or is_admin(request.user)):
                raise PermissionDenied("Faqat snabjeniye.")
            if req.status != S.SNAB:
                messages.error(request, "Bu so'rov snabjeniye bosqichida emas.")
            else:
                req.status = S.PTO2
                req.snab_by = request.user
                req.snab_at = timezone.now()
                req.save(update_fields=["status", "snab_by", "snab_at"])
                messages.success(request, f"«{req.project.name}» — snabjeniye ko'rdi, PTO xulosasiga qaytdi.")
            return redirect(reverse("dashboard") + "?tab=tasdiqlar")
        # PTO XULOSASI bosqichi: pto2 → dir (yakuniy xulosa bilan direktorga)
        if a == "pto_send_dir":
            if not (is_pto(request.user) or is_admin(request.user)):
                raise PermissionDenied("Faqat PTO.")
            if req.status != S.PTO2:
                messages.error(request, "Bu so'rov PTO xulosasi bosqichida emas.")
            else:
                req.status = S.DIR
                req.pto2_by = request.user
                req.pto2_at = timezone.now()
                req.save(update_fields=["status", "pto2_by", "pto2_at"])
                messages.success(request, f"«{req.project.name}» — PTO xulosasi bilan direktor tasdig'iga yuborildi.")
            return redirect(reverse("dashboard") + "?tab=tasdiqlar")
        # ORQAGA YUBORISH: har bosqich egasi so'rovni OLDINGI (yuborgan) bosqichga
        # tahrir/to'g'irlash uchun qaytaradi — sabab majburiy. Zanjir buzilmaydi,
        # qaytarilgach o'sha user tahrirlab yana oldinga yuboradi.
        if a == "orqaga":
            sabab = " ".join((request.POST.get("sabab") or "").split())[:300]
            target = request.POST.get("target") or ""
            if target == "draft":
                # 2026-12-02: ADMIN so'rovni 1-BOSQICHGA qaytaradi — zanjirdan chiqib PTO QORALAMASIGA
                # aylanadi; PTO tuzatib «Лимитни юбориш» bilan zanjirni BOSHIDAN o'tkazadi
                return _lim_qoralamaga_qaytar(request, req, sabab)
            RUXSAT = {
                # joriy status: (kim qaytara oladi, ruxsat etilgan targetlar) —
                # har bir foydalanuvchi YUBORGAN foydalanuvchiga to'g'rilash uchun qaytaradi
                S.PTO2: (lambda u: is_pto(u) or is_admin(u), {S.SNAB}),
                S.DIR: (lambda u: (is_director(u) and not u.is_superuser)
                        or is_asosiy_admin(u), {S.PTO2}),
                # 2026-12-19 (foydalanuvchi: «проверчик ПТО биринчи босқичгача қайтара олсин, админга ўтса қайтара олмасин»)
                S.PROV: (lambda u: is_asosiy_prov(u) or is_admin(u), {S.DIR, S.PTO2, S.SNAB}),
                S.ADM: (lambda u: is_admin(u), {S.DIR, S.PTO2, S.PROV}),
            }
            NOMI = {S.SNAB: "Snabjeniyega", S.PTO2: "PTOga", S.DIR: "Direktorga", S.PROV: "Proverchikga", S.ADM: "Adminga"}
            if is_admin(request.user) and req.status in LIM_JARAYON:
                # ADMIN — istalgan bosqichdan snab / PTO / direktor / proverchikning
                # istalganiga (xato qilganiga) qaytaradi
                mumkin = {S.SNAB, S.PTO2, S.DIR, S.PROV, S.ADM}
                mumkin.discard(req.status)
                ruxsat_bor, targetlar = True, mumkin
            elif req.status in RUXSAT:
                ruxsat_bor, targetlar = RUXSAT[req.status][0](request.user), RUXSAT[req.status][1]
            else:
                ruxsat_bor, targetlar = None, set()
            if ruxsat_bor is None:
                messages.error(request, "Bu bosqichdan orqaga qaytarib bo'lmaydi.")
            elif not ruxsat_bor:
                raise PermissionDenied("Bu bosqichda qaytarish huquqi yo'q.")
            elif target not in targetlar:
                messages.error(request, "Qaytariladigan bosqich noto'g'ri.")
            else:
                # Sabab IXTIYORIY (2026-11-27, foydalanuvchi talabi). Qaytarish faqat BOSQICHNI
                # o'zgartiradi — taklif qatorlari (proposed_items) o'chirilmaydi.
                sabab = sabab or "сабаб кўрсатилмаган"
                oldinga_ = LIM_JARAYON.index(target) > LIM_JARAYON.index(req.status)   # admin OLDINGA o'tkazdi
                req.qaytargan_bosqich = "" if oldinga_ else req.status   # tuzatilgach shu bosqichga qayta yuboriladi
                req.status = target
                if oldinga_:
                    req.decision_note = ("" if sabab == "сабаб кўрсатилмаган"
                                         else f"⇄ ADMIN O'TKAZDI ({request.user.username}): {sabab}"[:500])
                else:
                    req.decision_note = (f"↩ ORQAGA QAYTARILDI ({request.user.username}): {sabab}")[:500]
                req.edited_by = request.user
                req.edited_at = timezone.now()
                req.save(update_fields=["status", "qaytargan_bosqich", "decision_note", "edited_by", "edited_at"])
                # Qaytarilgan bosqich EGASIGA xabar (tizim banneri + Telegram)
                oluvchi = _limit_bosqich_egasi(req, target)
                tg = False
                if oluvchi is not None and oluvchi.pk != request.user.pk:
                    _link = request.build_absolute_uri(_lj_url(req.limit or req.project.joriy_limit()))
                    _, tg = _lj_xabar_yubor(
                        f"↩ «{req.project.name}» limit so'rovi sizga QAYTARILDI "
                        f"({request.user.username}). Sabab: {sabab}\n"
                        f"Limit jadvalida tuzatib, qayta yuboring: {_link}",
                        oluvchi, request.user)
                messages.info(request, f"↩ So'rov {NOMI.get(target, target)} qaytarildi "
                                       f"(sabab: {sabab})."
                                       + (f" {oluvchi.username}ga xabar yuborildi"
                                          + (" (Telegram yuborildi)." if tg else " (Telegram bog'lanmagan).")
                                          if oluvchi is not None else ""))
            return redirect(reverse("dashboard") + "?tab=tasdiqlar")
        # QAYTARGAN BOSQICHGA qayta yuborish (2026-12-05): orqaga qaytarilgan so'rovni joriy bosqich
        # egasi tuzatib, oraliq bosqichlarsiz to'g'ridan qaytargan bosqichga yuboradi
        if a == "qaytgan_joyga":
            tg_ = _lim_qaytgan_joy(req)
            if tg_ is None:
                messages.error(request, "Qaytargan bosqich yo'q — so'rovni oddiy tartibda yuboring.")
            elif not _lim_bosqich_egasimi(request.user, req):
                raise PermissionDenied("Bu so'rov sizning bosqichingizda emas.")
            else:
                req.status = tg_
                req.qaytargan_bosqich = ""
                req.edited_by = request.user
                req.edited_at = timezone.now()
                req.save(update_fields=["status", "qaytargan_bosqich", "edited_by", "edited_at"])
                oluvchi = (_limit_bosqich_egasi(req, tg_) if tg_ != S.ADM else None)
                xb = ""
                if oluvchi is not None and oluvchi.pk != request.user.pk:
                    _link = request.build_absolute_uri(_lj_url(req.limit or req.project.joriy_limit(), korinish="taklif"))
                    _, tg = _lj_xabar_yubor(f"↪ «{req.project.name}» limit so'rovi tuzatilib sizga QAYTA YUBORILDI "
                                            f"({request.user.username}).\nJadval: {_link}", oluvchi, request.user)
                    xb = f" {oluvchi.username}ga xabar yuborildi" + (" (Telegram)." if tg else ".")
                messages.success(request, f"↪ So'rov qaytargan bosqichga — {LIM_BOSQICH_NOMI.get(tg_, tg_)}ga qayta yuborildi." + xb)
            return redirect(reverse("dashboard") + "?tab=tasdiqlar")
        # DIREKTOR bosqichi: dir → adm (yoki rad)
        if a == "dir_approve":
            # Haqiqiy direktor YOKI ASOSIY admin tasdiqlaydi (admin1/2 emas)
            if request.user.is_superuser and not is_asosiy_admin(request.user):
                messages.error(request, "Direktor bosqichini HAQIQIY direktor yoki "
                                        "ASOSIY admin tasdiqlaydi.")
                return redirect(reverse("dashboard") + "?tab=tasdiqlar")
            if not (is_director(request.user) or is_asosiy_admin(request.user)):
                raise PermissionDenied("Faqat direktor.")
            if req.status != S.DIR:
                messages.error(request, "Bu so'rov direktor bosqichida emas.")
            else:
                # Proverchik bosqichi o'tkazib yuborilmaydi (2026-12-11) — imzosiz adminga o'tmaydi
                keyingi = S.PROV
                req.status = keyingi
                req.director_by = request.user
                req.director_at = timezone.now()
                req.save(update_fields=["status", "director_by", "director_at"])
                xb = ""
                if keyingi == S.PROV:
                    _link = request.build_absolute_uri(_lj_url(req.limit or req.project.joriy_limit(), korinish="taklif"))
                    xb = _provlarga_xabar(request, f"📋 «{req.project.name}» limit so'rovi tekshiruvga keldi "
                                                   f"(direktor tasdiqladi: {request.user.username}).\nJadval: {_link}")
                messages.success(request, f"«{req.project.name}» — direktor tasdiqladi, "
                                          + ("proverchik tekshiruviga o'tdi." if keyingi == S.PROV
                                             else "admin tasdig'iga o'tdi.") + xb)
        elif a == "prov_approve":
            # PROVERCHIK bosqichi: tekshirib adminga o'tkazadi — faqat ASOSIY proverchik
            if not (is_asosiy_prov(request.user) or is_admin(request.user)):
                raise PermissionDenied("Adminga faqat ASOSIY proverchik o'tkazadi — siz tahrirlab saqlashingiz mumkin.")
            if req.status != S.PROV:
                messages.error(request, "Bu so'rov proverchik bosqichida emas.")
            else:
                req.status = S.ADM
                req.prov_by = request.user
                req.prov_at = timezone.now()
                req.save(update_fields=["status", "prov_by", "prov_at"])
                messages.success(request, f"«{req.project.name}» — proverchik tekshirdi, admin tasdig'iga o'tdi.")
        elif a == "dir_reject":
            if request.user.is_superuser and not is_asosiy_admin(request.user):
                messages.error(request, "Direktor bosqichini HAQIQIY direktor yoki ASOSIY admin ko'radi.")
                return redirect(reverse("dashboard") + "?tab=tasdiqlar")
            if not (is_director(request.user) or is_asosiy_admin(request.user)):
                raise PermissionDenied("Faqat direktor.")
            izoh = (request.POST.get("decision_note") or "").strip()
            if req.status != S.DIR:
                messages.error(request, "Bu so'rov direktor bosqichida emas.")
            elif not izoh:
                messages.error(request, "Rad etish sababini yozing.")
            else:
                req.reject(request.user, izoh)
                messages.info(request, f"«{req.project.name}» — direktor rad etdi. Sabab: {izoh}")
        # ADMIN bosqichi: adm → approved (yoki rad)
        elif a == "approve":
            if not is_admin(request.user):
                raise PermissionDenied("Faqat asosiy admin.")
            if req.status != S.ADM:
                messages.error(request, "Bu so'rov admin bosqichida emas (avval direktor tasdiqlaydi).")
            else:
                req.approve(request.user)
                messages.success(request, f"«{req.project.name}» limiti yangilandi: {_money(req.new_total)}.")
        elif a == "reject":
            if not is_admin(request.user):
                raise PermissionDenied("Faqat asosiy admin.")
            izoh = (request.POST.get("decision_note") or "").strip()
            if req.status != S.ADM:
                messages.error(request, "Bu so'rov admin bosqichida emas.")
            elif not izoh:
                messages.error(request, "Rad etish sababini yozing.")
            else:
                req.reject(request.user, izoh)
                messages.info(request, f"«{req.project.name}» limit so'rovi rad etildi. Sabab: {izoh}")
    return redirect(reverse("dashboard") + "?tab=tasdiqlar")


# Haftalik so'rov zanjiri yordamchilari + _weekly_action_asl ning yangi boshlanishi
# (patch skripti shu faylni views.py ga joylaydi)

WK_JARAYON = ["snab", "pto2", "dir", "prov", "submitted"]   # haftalik zanjir tartibi (draft → … → approved)
WK_BOSQICH_NOM = {"draft": "ПТО", "snab": "Снабжения", "pto2": "ПТО хулосаси", "dir": "Директор",
                  "prov": "Проверчик", "submitted": "Админ", "approved": "Тасдиқланган"}


def _wk_keyingi(p, joriy):
    """Haftalik so'rovning KEYINGI bosqichi — HECH BIR bosqich o'tkazib yuborilmaydi (2026-12-11, foydalanuvchi:
    «имзоламаса кейинги этапга ўтмасин»): snabjeniye/proverchik xodimi bo'lmasa ham so'rov o'sha bosqichda
    kutadi — admin xodim biriktiradi yoki o'zi imzolab o'tkazadi."""
    tartib = ["draft"] + WK_JARAYON + ["approved"]
    i = tartib.index(joriy) if joriy in tartib else 0
    return tartib[i + 1] if i + 1 < len(tartib) else "approved"


def _wk_bosqich_egasi(req, status):
    """Haftalik so'rovning shu bosqichida javob beradigan foydalanuvchi."""
    from django.contrib.auth import get_user_model
    U = get_user_model()
    p = req.project

    def birinchi(rol, firma=False):
        qs = U.objects.filter(is_active=True, profile__role=rol)
        qs = qs.filter(profile__firma=p.firma) if firma else qs.filter(profile__projects=p)
        return qs.order_by("username").first()

    if status == "draft" or status == "pto2":
        return _faol(req.pto2_by if status == "pto2" else None) or _faol(req.created_by) or birinchi("pto")
    if status == "snab":
        return _faol(req.snab_by) or birinchi("snab")
    if status == "dir":
        return _faol(req.director_by) or birinchi("director", True)
    if status == "prov":
        pr_ = _provlar()
        return _faol(req.prov_by) or (pr_[0] if pr_ else None)
    if status == "submitted":
        from django.conf import settings as _s
        return (U.objects.filter(is_active=True, is_superuser=True,
                                 username=getattr(_s, "ASOSIY_ADMIN_LOGIN", "admin")).first()
                or U.objects.filter(is_active=True, is_superuser=True).order_by("username").first())
    return None


def _obyekt_nomli(matn, p):
    """Xabardagi obyekt KODI yoniga NOMI ham (2026-12-16, foydalanuvchi: «объект номи хам кўринсин»):
    «01-990 — ...» -> «01-990 «Ширин хашар» — ...». Nom allaqachon bo'lsa — o'zgarmaydi."""
    if p is None or not p.name or p.name in matn or not p.code or p.code not in matn:
        return matn
    return matn.replace(p.code, f"{p.code} «{p.name}»", 1)


def _wk_xabar(request, req, status, matn):
    """Bosqich egasiga tizim banneri + Telegram (o'ziga yubormaydi). Natija: 'ism (Telegram ✓)' yoki ''."""
    matn = _obyekt_nomli(matn, req.project)
    if status == "prov":
        link = request.build_absolute_uri(_lj_url(req.limit or req.project.joriy_limit(), hafta=req.id))
        return _provlarga_xabar(request, matn + f"\nJadval: {link}")
    oluvchi = _wk_bosqich_egasi(req, status)
    link = request.build_absolute_uri(_lj_url(req.limit or req.project.joriy_limit(), hafta=req.id))
    # Bosqichni hali hech kim imzolamagan bo'lsa (snab/dir) — shu bosqichdagi HAMMAGA (2026-11-27)
    imzo = {"snab": req.snab_by_id, "dir": req.director_by_id, "pto2": req.pto2_by_id}.get(status)
    hamma = (_bosqich_hamkasblar(req, status)
             if (status in ("snab", "dir", "pto2", "draft") and not imzo) else [])
    oluvchilar = [x for x in (hamma or ([oluvchi] if oluvchi else [])) if x.pk != request.user.pk]
    natija = []
    for x in oluvchilar:
        _, tg = _lj_xabar_yubor(matn + f"\nJadval: {link}", x, request.user)
        natija.append(f"{x.username}" + (" ✓" if tg else " (bog'lanmagan)"))
    return (" Telegram: " + ", ".join(natija) + ".") if natija else ""


def _hamkasbga_xabar(request, req, status, matn):
    """Bosqichni bittasi bajardi — shu bosqichdagi qolgan hamkasblarga «kim bajardi» xabari."""
    matn = _obyekt_nomli(matn, req.project)
    for x in _bosqich_hamkasblar(req, status):
        if x.pk != request.user.pk:
            _lj_xabar_yubor(matn, x, request.user)


def _wk_qayt(request, req):
    if request.POST.get("next") == "tasdiqlar":
        return redirect(reverse("dashboard") + "?tab=tasdiqlar")
    if request.POST.get("next") == "jadval":
        return redirect(_lj_url(req.limit or req.project.joriy_limit()))
    return redirect("project_detail", pk=req.project_id)


@login_required
def _weekly_action_asl(request, pk):
    """Haftalik so'rov oqimi — UMUMIY LIMIT zanjiri bilan bir xil:
    PTO yuboradi → Snabjeniye narxlaydi → PTO xulosasi → Direktor → Proverchik → Admin.
    Har bosqich egasi oldinga o'tkazadi yoki sabab bilan ORQAGA qaytaradi."""
    from django.utils import timezone
    from .roles import is_admin, is_asosiy_admin, is_asosiy_prov, is_director, is_prov, is_snab
    req = get_object_or_404(WeeklyRequest, pk=pk)
    _firma_yoki_403(request, req.project)
    WS = WeeklyRequest.Status
    proj_id = req.project_id
    u = request.user
    hafta_nom = f"{req.project.code} «{req.project.name}» — {req.week_start:%d.%m}–{req.week_end:%d.%m} haftalik"
    dir_actor = (is_director(u) and not u.is_superuser) or is_asosiy_admin(u)

    def _oldinga(kutilgan, by_field, at_field, ok_matn):
        """Joriy bosqichdan keyingisiga o'tkazish (imzo + keyingi egaga xabar)."""
        if req.status != kutilgan:
            messages.error(request, "Bu so'rov sizning bosqichingizda emas.")
            return
        keyingi = _wk_keyingi(req.project, req.status)
        req.status = keyingi
        fields = ["status"]
        if by_field:
            setattr(req, by_field, u)
            setattr(req, at_field, timezone.now())
            fields += [by_field, at_field]
        req.save(update_fields=fields)
        if kutilgan in ("snab", "dir", "pto2", "draft"):
            _hamkasbga_xabar(request, req, kutilgan,
                             f"✓ {hafta_nom} so'rovini {_kim(u)} bajardi ({ok_matn}) — sizdan amal kerak emas.")
        xabar = _wk_xabar(request, req, keyingi,
                          f"📋 {hafta_nom} so'rovi sizga keldi ({WK_BOSQICH_NOM.get(keyingi, keyingi)} bosqichi). "
                          f"Yubordi: {_kim(u)}.")
        messages.success(request, ok_matn + f" — {WK_BOSQICH_NOM.get(keyingi, keyingi)}ga o'tdi." + xabar)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "tahrir_ruxsat":
            # ADMIN: yopiq haftani jadvalda tahrirlashga BIR MARTALIK ruxsat (har hafta uchun alohida)
            if not is_admin(u):
                raise PermissionDenied("Ruxsatni faqat admin beradi.")
            if req.status == "draft":
                messages.info(request, "Qoralama hafta allaqachon tahrirlanadi.")
            else:
                req.tahrir_ruxsat = not req.tahrir_ruxsat
                req.save(update_fields=["tahrir_ruxsat"])
                messages.success(request, ("🔓 Hafta tahririga ruxsat berildi — jadvalda o'zgartirib "
                                           "«Сақлаш»ni bosing (bir martalik)."
                                           if req.tahrir_ruxsat else "🔒 Hafta tahriri yana yopildi."))
            return _wk_qayt(request, req)
        if action == "ack":
            # So'rov egasi «Tasdiqlandi» xabarini ko'rdi — boshqa ko'rsatilmaydi
            if req.created_by_id == u.id:
                req.pto_notified = True
                req.save(update_fields=["pto_notified"])
            return _wk_qayt(request, req)
        if action == "delitem":
            # Bitta qatorni so'rovdan o'chirish — har kim FAQAT O'Z bosqichida
            EGASI = {WS.SNAB: is_snab(u) or is_admin(u), WS.PTO2: is_pto(u) or is_admin(u),
                     WS.DIR: dir_actor, WS.PROV: is_prov(u) or is_admin(u), WS.SUBMITTED: is_admin(u)}
            it = req.items.filter(id=request.POST.get("item_id")).first()
            if req.status == WS.APPROVED:
                messages.error(request, "Tasdiqlangan so'rov qatorini o'chirib bo'lmaydi.")
            elif not EGASI.get(req.status):
                messages.error(request, "Bu so'rov sizning bosqichingizda emas.")
            elif it is None:
                messages.error(request, "Qator topilmadi.")
            elif req.items.count() <= 1:
                messages.error(request, "Oxirgi qatorni o'chirib bo'lmaydi — o'rniga so'rovni qaytaring.")
            else:
                nom = it.name
                it.delete()
                req.edited_by = u
                req.edited_at = timezone.now()
                req.save(update_fields=["edited_by", "edited_at"])
                messages.info(request, f"«{nom}» qatori so'rovdan o'chirildi.")
            return _wk_qayt(request, req)
        if action == "submit":
            # PTO qoralamani zanjirga yuboradi (snab bo'lsa — snabga, bo'lmasa to'g'ri direktorga)
            if not is_pto(u):
                raise PermissionDenied("Faqat PTO yuboradi.")
            _lt_ok, _lt_sabab = _limit_tasdiq_holati(req.limit)
            if req.status != WS.DRAFT:
                messages.error(request, "Faqat qoralama holatidagi so'rov yuboriladi.")
            elif not _lt_ok:
                messages.error(request, f"{_lt_sabab} — haftalik faqat qoralama bo'lib turadi. "
                                        "Umumiy limit to'liq tasdiqlangach yuboring.")
            else:
                _oldinga(WS.DRAFT, None, None, "So'rov yuborildi")
        elif action == "recall":
            # PTO yuborilganini qaytarib oladi — faqat BIRINCHI bosqichda, hali hech kim imzolamagan bo'lsa
            if not is_pto(u):
                raise PermissionDenied("Faqat PTO.")
            if req.status != _wk_keyingi(req.project, "draft") or req.snab_by_id or req.director_by_id:
                messages.error(request, "Faqat hali ko'rib chiqilmagan (birinchi bosqichdagi) so'rov qaytarib olinadi.")
            else:
                req.status = WS.DRAFT
                req.save(update_fields=["status"])
                messages.info(request, "So'rov qoralamaga qaytarib olindi.")
        elif action == "snab_return":
            # SNABJENIYE narxlab PTO xulosasiga o'tkazadi
            if not (is_snab(u) or is_admin(u)):
                raise PermissionDenied("Faqat snabjeniye.")
            _oldinga(WS.SNAB, "snab_by", "snab_at", "Snabjeniye ko'rdi")
        elif action == "pto_send_dir":
            # PTO XULOSASI → direktor
            if not (is_pto(u) or is_admin(u)):
                raise PermissionDenied("Faqat PTO.")
            _oldinga(WS.PTO2, "pto2_by", "pto2_at", "PTO xulosasi berildi")
        elif action == "dir_approve":
            # DIREKTOR (yoki ASOSIY admin) tasdiqlaydi: dir → prov yoki admin
            if u.is_superuser and not is_asosiy_admin(u):
                messages.error(request, "Direktor bosqichini HAQIQIY direktor yoki ASOSIY admin tasdiqlaydi.")
                return _wk_qayt(request, req)
            if not dir_actor:
                raise PermissionDenied("Faqat direktor.")
            _oldinga(WS.DIR, "director_by", "director_at", "Direktor tasdiqladi")
        elif action == "prov_approve":
            if not (is_asosiy_prov(u) or is_admin(u)):
                raise PermissionDenied("Adminga faqat ASOSIY proverchik o'tkazadi.")
            _oldinga(WS.PROV, "prov_by", "prov_at", "Proverchik tekshirdi")
        elif action in ("orqaga", "dir_reject"):
            # ORQAGA: har bosqich egasi so'rovni oldingi bosqich egasiga (yoki PTO qoralamasiga)
            # sabab bilan qaytaradi; admin — istalgan bosqichdan istalganiga. dir_reject = eski nom.
            sabab = " ".join((request.POST.get("sabab") or request.POST.get("reject_note") or "").split())[:300]
            target = request.POST.get("target") or ("draft" if action == "dir_reject" else "")
            RUXSAT = {WS.SNAB: (is_snab(u) or is_admin(u), {"draft"}),
                      WS.PTO2: (is_pto(u) or is_admin(u), {"draft", WS.SNAB}),
                      WS.DIR: (dir_actor, {"draft", WS.SNAB, WS.PTO2}),
                      WS.PROV: (is_asosiy_prov(u) or is_admin(u), {"draft", WS.DIR}),
                      WS.SUBMITTED: (is_admin(u), {"draft", WS.SNAB, WS.PTO2, WS.DIR, WS.PROV})}
            if u.is_superuser and not is_asosiy_admin(u) and req.status == WS.DIR and not is_admin(u):
                messages.error(request, "Direktor bosqichini HAQIQIY direktor yoki ASOSIY admin ko'radi.")
                return _wk_qayt(request, req)
            if is_admin(u) and req.status in WK_JARAYON:
                ruxsat_bor, targetlar = True, {"draft", WS.SNAB, WS.PTO2, WS.DIR, WS.PROV} - {req.status}
            elif req.status in RUXSAT:
                ruxsat_bor, targetlar = RUXSAT[req.status]
            else:
                ruxsat_bor, targetlar = None, set()
            if ruxsat_bor is None:
                messages.error(request, "Bu bosqichdan orqaga qaytarib bo'lmaydi.")
            elif not ruxsat_bor:
                raise PermissionDenied("Bu bosqichda qaytarish huquqi yo'q.")
            elif target not in targetlar:
                messages.error(request, "Qaytariladigan bosqich noto'g'ri.")
            else:
                # Sabab IXTIYORIY (2026-11-27); qatorlar o'chirilmaydi — faqat bosqich o'zgaradi
                sabab = sabab or "сабаб кўрсатилмаган"
                req.status = target
                req.reject_note = (f"↩ ORQAGA QAYTARILDI ({u.username}): {sabab}")[:500]
                req.edited_by = u
                req.edited_at = timezone.now()
                req.save(update_fields=["status", "reject_note", "edited_by", "edited_at"])
                xabar = _wk_xabar(request, req, target,
                                  f"↩ {hafta_nom} so'rovi sizga QAYTARILDI ({u.username}). Sabab: {sabab}")
                messages.info(request, f"↩ So'rov {WK_BOSQICH_NOM.get(target, target)}ga qaytarildi (sabab: {sabab})." + xabar)
        elif action in ("approve", "draft"):
            if not is_admin(u):
                raise PermissionDenied("Haftalik limitni tasdiqlash/bekor qilish — faqat asosiy admin.")
            if action == "approve":
                from django.utils import timezone
                # Faqat DIREKTORdan o'tgan (submitted) so'rov admin tomonidan tasdiqlanadi
                if req.status != WS.SUBMITTED:
                    xm = ("Bu so'rov allaqachon tasdiqlangan." if req.status == WS.APPROVED
                          else "Avval direktor tasdiqlashi kerak.")
                    messages.error(request, xm)
                    if request.POST.get("next") == "tasdiqlar":
                        return redirect(reverse("dashboard") + "?tab=tasdiqlar")
                    return redirect("project_detail", pk=proj_id)
                # Tekshiruv + saqlash BITTA tranzaksiyada — ikki parallel tasdiqlash
                # ikkalasi ham limitga sig'ib qolmasin (poyga holati)
                with transaction.atomic():
                    req = (WeeklyRequest.objects.select_for_update()
                           .select_related("project").get(pk=req.pk))
                    if req.status != WS.SUBMITTED:
                        messages.error(request, "Bu so'rov allaqachon ko'rib chiqilgan.")
                        if request.POST.get("next") == "tasdiqlar":
                            return redirect(reverse("dashboard") + "?tab=tasdiqlar")
                        return redirect("project_detail", pk=proj_id)
                    # Loyihani ham qulflaymiz — IKKI XIL so'rov parallel tasdiqlanganda
                    # ikkalasi ham "limitga sig'adi" bo'lib qolmasin
                    Project.objects.select_for_update().get(pk=req.project_id)
                    oshgan = _limit_oshish(req.limit or req.project.joriy_limit(), _items_by_kind(req.items.all()),
                        exclude_request_id=req.id,
                    )
                    if oshgan and request.POST.get("confirm_over") != "1":
                        messages.error(
                            request,
                            "Tasdiqlanmadi — limitdan oshadi: " + "; ".join(oshgan)
                            + ". Baribir tasdiqlash uchun «Limitdan oshsa ham tasdiqlash» tugmasini bosing.",
                        )
                        if request.POST.get("next") == "tasdiqlar":
                            return redirect(reverse("dashboard") + "?tab=tasdiqlar")
                        return redirect("project_detail", pk=proj_id)
                    req.status = "approved"
                    req.approved_by = request.user
                    req.approved_at = timezone.now()
                    req.pto_notified = False   # PTO'ga "Tasdiqlandi" xabari chiqsin
                    req.save(update_fields=["status", "approved_by", "approved_at", "pto_notified"])
                    # Umumiy limitda yo'q materiallar shu yerda ro'yxatga qo'shiladi
                    qoshildi = _limitga_yangi_materiallar(req)
                # Obyekt PTO va prorabiga limit Excel'i Telegram'da (2026-12-08)
                from .kunlik_arxiv import tasdiq_excel_yubor
                tasdiq_excel_yubor(req.project_id, f"Ҳафталик сўров тасдиқланди ({req.week_start:%d.%m}–{req.week_end:%d.%m})")
                if qoshildi:
                    messages.info(
                        request,
                        "Umumiy limit ro'yxatiga yangi material qo'shildi (miqdor 0 — "
                        "limit summasi oshmadi, kerak bo'lsa «Umumiy limit ichi»da miqdor belgilang): "
                        + ", ".join(qoshildi),
                    )
                if oshgan:
                    messages.warning(
                        request,
                        "So'rov LIMITDAN OSHIB tasdiqlandi (admin ruxsati bilan): " + "; ".join(oshgan),
                    )
                else:
                    messages.success(request, "So'rov tasdiqlandi — umumiy limitdan ayirildi.")
            else:
                if req.status == WeeklyRequest.Status.APPROVED:
                    # Tasdiqlanganini qaytarish — faqat KOD bilan (weekly_return_pto)
                    messages.error(request,
                        "Tasdiqlangan so'rov faqat tasdiqlash KODI bilan qaytariladi — "
                        "«PTOga qaytarish» tugmasidan foydalaning.")
                    return redirect("project_detail", pk=proj_id)
                req.status = "draft"
                req.approved_by = None
                req.approved_at = None
                sabab = (request.POST.get("reject_note") or "").strip()
                if sabab:
                    req.reject_note = (f"ADMIN QAYTARDI (to'g'irlash uchun): {sabab}")[:500]
                    req.pto_notified = True
                    req.save(update_fields=["status", "approved_by", "approved_at",
                                            "reject_note", "pto_notified"])
                else:
                    req.save(update_fields=["status", "approved_by", "approved_at"])
                messages.info(request, "So'rov PTOga (qoralamaga) qaytarildi — to'g'irlab qayta yuboradi.")
        elif action == "delete":
            if not is_pto(request.user):
                raise PermissionDenied("Faqat PTO.")
            # Tasdiqlangan so'rovni HECH KIM (admin ham) to'g'ridan-to'g'ri o'chira olmaydi —
            # aks holda tasdiqlangan sarf izsiz yo'qoladi. Avval qoralamaga qaytarilsin.
            if req.status == WeeklyRequest.Status.APPROVED:
                messages.error(
                    request,
                    "Tasdiqlangan so'rovni o'chirib bo'lmaydi. Avval admin uni "
                    "«Qoralamaga qaytarish» orqali bekor qilsin, so'ng o'chirish mumkin.",
                )
            elif req.status in WK_JARAYON:
                messages.error(request, "Yuborilgan so'rovni avval «Qaytarib olish» qiling, so'ng o'chirasiz.")
            else:
                from .models import Moliya as _M2
                if _M2.objects.filter(item__request=req).exists():
                    # To'lov jurnali bor so'rov o'chirilmaydi — pul izsiz yo'qolmasin
                    messages.error(request, "Bu so'rovga to'lovlar yozilgan — o'chirib bo'lmaydi.")
                else:
                    req.delete()
                    messages.info(request, "So'rov o'chirildi.")
    if request.POST.get("next") == "tasdiqlar":
        return redirect(reverse("dashboard") + "?tab=tasdiqlar")
    return redirect("project_detail", pk=proj_id)


def build_hisobotlar_zip(user=None):
    """Barcha hisobotlarni bitta ZIP (bytes) qilib qaytaradi:
       - Umumiy_limitlar.xlsx (barcha obyektlar jadvali)
       - Obyektlar/<kod>_limit.xlsx (har obyekt: limit ichi + haftalik)
       - Ombor_qoldiq.xlsx (joriy qoldiq), agar mavjud bo'lsa.
       View ham, Telegram bot ham shu funksiyani ishlatadi.
       user berilsa — faqat o'sha foydalanuvchi firmasidagi obyektlar (bot=None=hammasi)."""
    import zipfile

    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    proj_qs = visible_projects(user) if user is not None else Project.objects.all()

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
        # 1) Umumiy limitlar jadvali
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Limitlar"
        ws.append(["Kod", "Nomi", "Firma", "Material", "Ish haqi", "Mashina chasti",
                   "Ko'zda tutilmagan", "Umumiy limit", "Sarflangan", "Qolgan"])
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="213145")
        for p in proj_qs.select_related("firma").order_by("code"):
            sarf = p.sarflangan()
            lim = p.budget_total or Decimal("0")
            ws.append([p.code, p.name, p.firma.name if p.firma_id else "—",
                       float(p.limit_material or 0), float(p.limit_labor or 0),
                       float(p.limit_machinery or 0), float(p.limit_other or 0),
                       float(lim), float(sarf), float(lim - sarf)])
        ws.freeze_panes = "A2"
        for i, w in enumerate([16, 30, 22, 16, 16, 18, 18, 18, 18, 18], start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        b = io.BytesIO(); xl_saqla(wb, b)
        z.writestr("Umumiy_limitlar.xlsx", b.getvalue())

        # 2) Har obyekt uchun batafsil (faqat limiti yoki haftaligi bo'lganlar)
        for p in proj_qs.order_by("code"):
            if p.budget_total <= 0 and not p.weekly_requests.exists() and not p.limit_items.exists():
                continue
            b = io.BytesIO(); xl_saqla(_obj_limit_wb(p), b)
            fn = f"Obyektlar/{p.code}_limit.xlsx".replace(" ", "_")
            z.writestr(fn, b.getvalue())

        # 3) Ombor qoldig'i (foydalanuvchi ko'rish doirasi bo'yicha; bot user=None=hammasi)
        try:
            from ombor.views import _ombor_wb
            b = io.BytesIO(); xl_saqla(_ombor_wb(user=user), b)
            z.writestr("Ombor_qoldiq.xlsx", b.getvalue())
        except Exception:
            pass

    return zbuf.getvalue()


@login_required
def hisobotlar_zip(request):
    """Barcha hisobotlarni bitta ZIP faylga jamlab yuklab olish."""
    from django.utils import timezone as _tz
    resp = HttpResponse(build_hisobotlar_zip(user=request.user), content_type="application/zip")
    stamp = _tz.localtime().strftime("%Y%m%d_%H%M")
    resp["Content-Disposition"] = f'attachment; filename="hisobotlar_{stamp}.zip"'
    return resp


@login_required
def limit_export(request):
    """Obyektlar limitini Excel'ga eksport (qayta import qilsa bo'ladigan format)."""
    import openpyxl
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Limitlar"
    headers = ["Kod", "Nomi", "Material limiti", "Ish haqi limiti", "Mashina chasti limiti",
               "Ko'zda tutilmagan limiti", "Umumiy limit", "Sarflangan", "Qolgan"]
    ws.append(headers)
    for p in visible_projects(request.user).order_by("code"):
        sarf = p.sarflangan()
        limit = p.budget_total or Decimal("0")
        ws.append([
            p.code, p.name,
            float(p.limit_material or 0), float(p.limit_labor or 0),
            float(p.limit_machinery or 0), float(p.limit_other or 0),
            float(limit), float(sarf), float(limit - sarf),
        ])
    for i, w in enumerate([16, 30, 18, 18, 20, 20, 18, 18, 18], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    buf = io.BytesIO()
    xl_saqla(wb, buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = 'attachment; filename="limitlar.xlsx"'
    return resp


def _obj_limit_wb(p):
    """Bitta obyekt uchun limit hisobotini (2 varaqli) openpyxl Workbook qaytaradi.
       1-varaq — Umumiy limit ichi; 2-varaq — Haftalik so'rovlar."""
    from django.utils.timezone import localtime as _tzloc
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    KIND = dict(KIND_NOMI)
    STATUS = {"draft": "Qoralama", "snab": "Snabjeniye ko'rigida", "pto2": "PTO xulosasida",
              "dir": "Direktor tasdig'ida", "prov": "Proverchik tekshiruvida",
              "submitted": "Admin tasdig'ida", "approved": "Tasdiqlangan"}

    hdr_font = Font(bold=True, color="FFFFFF", size=11)
    hdr_fill = PatternFill("solid", fgColor="213145")
    title_font = Font(bold=True, size=14, color="0B1C30")
    sub_font = Font(size=10, color="64748B")
    tot_font = Font(bold=True, size=11)
    tot_fill = PatternFill("solid", fgColor="EFF4FF")
    thin = Side(style="thin", color="E2E8F0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    money = '#,##0'
    qtyfmt = '#,##0.###'
    right = Alignment(horizontal="right")

    def style_head(ws, row):
        for c in ws[row]:
            c.font = hdr_font
            c.fill = hdr_fill
            c.border = border
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    wb = openpyxl.Workbook()

    # ===== 1-VARAQ: REJA — BAJARILGAN — QOLGAN (Sirdaryo qolipi uslubida) =====
    # Bitta qatorda: limit (reja) | tasdiqlangan haftaliklar (fakt) | qoldiq.
    # Bo'lim(blok)larga guruhlangan, har blok ostida jami, jonli formulalar.
    ws1 = wb.active
    ws1.title = "Limit (Reja-Fakt)"
    ws1["A1"] = f"{p.code} — {p.name}"
    ws1["A1"].font = title_font
    ws1["A2"] = ("Umumiy limit: REJA · BAJARILGAN (tasdiqlangan haftaliklar) · "
                 "QOLGAN (joriy narxda prognoz) · NARX FARQI")
    ws1["A2"].font = sub_font

    # FAKT + JORIY NARX: sahifadagi bilan BIR XIL hisob (nom+bo'lim kesimida)
    fakt, _, _ = _narx_tahlil(p)

    # Bo'limlar bo'yicha guruhlash (sahifadagi tartib: birinchi uchragan, bo'limsiz oxirida)
    guruh = {}
    for it in p.limit_items.all().order_by("id"):
        kal = AVANS_BLOK if it.kind == "avans" else (it.bolim or "").strip()
        guruh.setdefault(kal, []).append(it)
    tartib = ([k for k in guruh if k and k != AVANS_BLOK] + ([""] if "" in guruh else [])
              + ([AVANS_BLOK] if AVANS_BLOK in guruh else []))
    avans_jami_qator = None
    obj_avans = {}            # blok -> tasdiqlangan haftaliklardagi avans jami
    for wi_ in WeeklyRequestItem.objects.filter(request__project=p, request__status="approved", kind="avans"):
        b_ = (wi_.bolim or "").strip()
        obj_avans[b_] = obj_avans.get(b_, Decimal("0")) + wi_.total

    # Ikki qatorli sarlavha (guruh ustunlari birlashtirilgan):
    #   F-H REJA | I-K BAJARILGAN | L-N QOLGAN | O NARX FARQI
    ws1.append([])
    h1, h2 = 4, 5
    ws1.append(["№", "Turi", "Nomi", "Izoh", "Birlik",
                "REJA (limit)", None, None,
                "BAJARILGAN ISHLAR", None, None,
                "QOLGAN ISHLAR", None, None,
                "NARX FARQI"])
    ws1.append([None, None, None, None, None,
                "Miqdor", "Narx", "Summa",
                "Miqdor", "O'rt. narx", "Summa",
                "Miqdor", "Joriy narx", "Prognoz",
                "Summa"])
    for a, b in (("A", "A"), ("B", "B"), ("C", "C"), ("D", "D"), ("E", "E"), ("O", "O")):
        ws1.merge_cells(f"{a}{h1}:{b}{h2}")
    ws1.merge_cells(f"F{h1}:H{h1}")
    ws1.merge_cells(f"I{h1}:K{h1}")
    ws1.merge_cells(f"L{h1}:N{h1}")
    style_head(ws1, h1)
    style_head(ws1, h2)
    fakt_fill = PatternFill("solid", fgColor="1E9E5A")   # yashil — bajarilgan
    qol_fill = PatternFill("solid", fgColor="E35C1E")    # to'q sariq — qolgan
    farq_fill = PatternFill("solid", fgColor="7F1D1D")   # narx farqi
    for cc in ("I", "J", "K"):
        ws1[f"{cc}{h1}"].fill = fakt_fill; ws1[f"{cc}{h2}"].fill = fakt_fill
    for cc in ("L", "M", "N"):
        ws1[f"{cc}{h1}"].fill = qol_fill; ws1[f"{cc}{h2}"].fill = qol_fill
    ws1[f"O{h1}"].fill = farq_fill; ws1[f"O{h2}"].fill = farq_fill

    grp_fill = PatternFill("solid", fgColor="E8EEF7")
    grp_font = Font(bold=True, size=11, color="0B1C30")
    farq_pos_font = Font(bold=True, color="B91C1C")
    farq_neg_font = Font(bold=True, color="15803D")
    nr = 0
    fakt_berildi = set()
    jami_qatorlar = []   # blok-jami qator raqamlari (UMUMIYda yig'iladi)
    SUM_COLS = ((8, "H"), (11, "K"), (14, "N"), (15, "O"))
    for kal in tartib:
        items = guruh[kal]
        # Blok sarlavhasi
        rr = ws1.max_row + 1
        masul = next((x.masul for x in items if (x.masul or "").strip()), "")
        nomi = kal or "Bo'limsiz qatorlar"
        ws1.cell(rr, 1, nomi + (f"  ·  Mas'ul: {masul}" if masul else ""))
        ws1.merge_cells(start_row=rr, start_column=1, end_row=rr, end_column=15)
        for c in ws1[rr]:
            c.fill = grp_fill; c.font = grp_font; c.border = border
        boshi = rr + 1
        for it in items:
            nr += 1
            fk = _lj_key(it.name, it.bolim, it.kind)
            # Bir xil nom+bo'lim ikki qatorda bo'lsa fakt faqat birinchisiga yoziladi
            f = fakt.get(fk) if fk not in fakt_berildi else None
            fakt_berildi.add(fk)
            joriy = float(f["joriy"]) if f else float(it.unit_price)
            ws1.append([
                nr, KIND.get(it.kind, it.kind), it.name, it.note or "", it.unit or "",
                float(it.quantity), float(it.unit_price), None,
                float(f["fakt_qty"]) if f else 0, None, float(f["fakt_sum"]) if f else 0,
                None, joriy, None,
                None,
            ])
            r = ws1.max_row
            ws1.cell(r, 8).value = f"=F{r}*G{r}"                 # reja summa
            ws1.cell(r, 10).value = f"=IF(I{r}>0,K{r}/I{r},0)"   # bajarilgan o'rtacha narx
            ws1.cell(r, 12).value = f"=F{r}-I{r}"                # qolgan miqdor
            ws1.cell(r, 14).value = f"=MAX(L{r},0)*M{r}"         # qolgan prognoz (joriy narxda)
            # narx farqi = FAQAT narx ta'siri (sahifadagi bilan bir xil):
            #   (fakt summa − fakt miqdor × limit narxi) + qolgan × (joriy − limit narxi)
            ws1.cell(r, 15).value = f"=K{r}-I{r}*G{r}+MAX(L{r},0)*(M{r}-G{r})"
            for col in (7, 8, 10, 11, 13, 14, 15):
                ws1.cell(r, col).number_format = money
                ws1.cell(r, col).alignment = right
            for col, qv_ in ((6, it.quantity), (9, f["fakt_qty"] if f else 0),
                             (12, it.quantity - (f["fakt_qty"] if f else 0))):
                ws1.cell(r, col).number_format = _qfmt(qv_)
                ws1.cell(r, col).alignment = right
            for col in (3, 4):
                ws1.cell(r, col).alignment = Alignment(wrap_text=True, vertical="top")
            if f and f["farq"]:
                ws1.cell(r, 15).font = farq_pos_font if f["farq"] > 0 else farq_neg_font
            for c in ws1[r]:
                c.border = border
        # Blok jami
        rr = ws1.max_row + 1
        ws1.cell(rr, 3, f"«{nomi}» jami:").font = tot_font
        for col, harf in SUM_COLS:
            c = ws1.cell(rr, col)
            c.value = f"=SUM({harf}{boshi}:{harf}{rr - 1})"
            c.number_format = money; c.font = tot_font
        for c in ws1[rr]:
            c.fill = tot_fill; c.border = border
        if kal == AVANS_BLOK:
            avans_jami_qator = rr          # UMUMIYga qo'shilmaydi
        else:
            jami_qatorlar.append(rr)
        av_ = obj_avans.get(kal)
        if av_:
            ra = ws1.max_row + 1
            ws1.cell(ra, 3, f"«{nomi}» аванс берилган (ҳафталиклар):").font = Font(italic=True, color="0F766E")
            ws1.cell(ra, 8, float(av_)).number_format = money
            ws1.cell(ra, 14).value = f"=H{rr}-K{rr}-H{ra}"     # аванс билан қолган
            ws1.cell(ra, 14).number_format = money
            for c in ws1[ra]:
                c.border = border

    oxiri = ws1.max_row
    # UMUMIY (blok jamilari yig'indisi)
    rr = ws1.max_row + 2
    ws1.cell(rr, 3, "UMUMIY:").font = Font(bold=True, size=12)
    for col, harf in SUM_COLS:
        c = ws1.cell(rr, col)
        c.value = "=" + "+".join(f"{harf}{j}" for j in jami_qatorlar) if jami_qatorlar else 0
        c.number_format = money
        c.font = Font(bold=True, size=12, color="2563EB")
        c.fill = tot_fill
    # Toifa bo'yicha jami (SUMIF — blok sarlavha/jami qatorlarida Turi bo'sh, qo'shilmaydi)
    if oxiri > h2:
        for k in KINDS:
            rr = ws1.max_row + 1
            ws1.cell(rr, 3, KIND[k] + " jami:").font = tot_font
            for col, harf in SUM_COLS:
                c = ws1.cell(rr, col)
                c.value = f'=SUMIF($B${h2 + 1}:$B${oxiri},"{KIND[k]}",${harf}${h2 + 1}:${harf}${oxiri})'
                c.number_format = money
    ws1.freeze_panes = "A6"
    for i, w in enumerate([6, 15, 46, 28, 9, 11, 14, 17, 11, 14, 17, 11, 14, 17, 17], start=1):
        ws1.column_dimensions[get_column_letter(i)].width = w

    # ===== 2-VARAQ: Haftalik so'rovlar =====
    ws2 = wb.create_sheet("Haftalik so'rovlar")
    ws2["A1"] = f"{p.code} — {p.name}"
    ws2["A1"].font = title_font
    ws2["A2"] = "Haftalik so'rovlar (barcha qatorlar bilan)"
    ws2["A2"].font = sub_font
    ws2.append([])
    ws2.append(["Hafta", "Holati", "Hujjat №", "Turi", "Nomi", "Izoh",
                "Birlik", "Miqdor", "Narxi", "Summa", "Kiritdi", "Sana"])
    style_head(ws2, 4)
    reqs = (p.weekly_requests.select_related("created_by")
            .prefetch_related("items").order_by("-week_start", "-id"))
    for w in reqs:
        hafta = f"{w.week_start:%d.%m.%Y} — {w.week_end:%d.%m.%Y}"
        items = list(w.items.all())
        if not items:
            ws2.append([hafta, STATUS.get(w.status, w.status), w.number or "", "", "(qatorsiz)"])
            continue
        for it in items:
            ws2.append([
                hafta, STATUS.get(w.status, w.status), w.number or "",
                KIND.get(it.kind, it.kind), it.name, it.note or "", it.unit or "",
                float(it.quantity), float(it.unit_price), None,
                w.created_by.username if w.created_by_id else "—",
                _tzloc(it.created_at).strftime("%d.%m.%Y %H:%M") if it.created_at else "",
            ])
            ws2.cell(ws2.max_row, 10).value = f"=H{ws2.max_row}*I{ws2.max_row}"
    for r in range(5, ws2.max_row + 1):
        for col in (8, 9, 10):
            ws2.cell(r, col).number_format = money
            ws2.cell(r, col).alignment = right
        for c in ws2[r]:
            c.border = border
    ws2.freeze_panes = "A5"
    for i, w in enumerate([22, 18, 12, 15, 30, 26, 10, 12, 14, 16, 14, 14], start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    return wb


@login_required
def limit_export_obj(request, pk):
    """Bitta obyekt limit hisoboti — Excel."""
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    buf = io.BytesIO()
    xl_saqla(_obj_limit_wb(p), buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    fn = f"limit_{p.code}.xlsx".replace(" ", "_")
    resp["Content-Disposition"] = f'attachment; filename="{fn}"'
    return resp


@login_required
def grafik_template(request):
    """Haftalik grafik qolipi (bo'sh): Limit (ish haqi + material) + Texnika (alohida)."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    thin = Side(style="thin", color="AAB2C0")
    BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)
    HFILL = PatternFill("solid", fgColor="2563EB")
    GFILL = PatternFill("solid", fgColor="EEF2FF")
    DAYFILL = PatternFill("solid", fgColor="1E40AF")
    HFONT = Font(bold=True, color="FFFFFF", size=10)
    BFONT = Font(bold=True, size=10)
    CEN = Alignment(horizontal="center", vertical="center", wrap_text=True)
    DAYS = ["Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba"]

    def hcell(ws, r, c, val, fill=HFILL, font=HFONT):
        cell = ws.cell(r, c, val)
        cell.fill = fill
        cell.font = font
        cell.alignment = CEN
        cell.border = BORDER
        return cell

    def merge(ws, r1, c1, r2, c2):
        ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)

    wb = openpyxl.Workbook()

    # ===================== 1) LIMIT =====================
    ws = wb.active
    ws.title = "Limit"
    ws["A1"] = "Obyekt:"
    ws["A1"].font = BFONT
    ws["B1"] = "________________________"
    ws["E1"] = "Hafta boshi (Dushanba) sanasi →"
    ws["E1"].font = BFONT
    ws["H1"].number_format = "dd.mm.yyyy"
    ws["H1"].font = BFONT

    # sarlavha: 3 qatorli (super-guruh / guruh / kichik)
    HR1, HR2, HR3 = 3, 4, 5
    fixed = ["№", "Naimenovaniye (ish / material)", "O'lchov birligi", "Kol-vo"]
    for i, t in enumerate(fixed, start=1):
        hcell(ws, HR1, i, t); merge(ws, HR1, i, HR3, i)

    # --- UMUMIY LIMIT (5-9): Ish haqi + Material + Umumiy ---
    hcell(ws, HR1, 5, "UMUMIY LIMIT"); merge(ws, HR1, 5, HR1, 9)
    hcell(ws, HR2, 5, "Ish haqi"); merge(ws, HR2, 5, HR2, 6)
    hcell(ws, HR3, 5, "Narxi"); hcell(ws, HR3, 6, "Summasi")
    hcell(ws, HR2, 7, "Material"); merge(ws, HR2, 7, HR2, 8)
    hcell(ws, HR3, 7, "Narxi"); hcell(ws, HR3, 8, "Summasi")
    hcell(ws, HR2, 9, "Umumiy summa"); merge(ws, HR2, 9, HR3, 9)

    # --- BAJARILGAN / QOLDIQ (10-11) ---
    BQFILL = PatternFill("solid", fgColor="047857")
    hcell(ws, HR1, 10, "BAJARILGAN / QOLDIQ", fill=BQFILL); merge(ws, HR1, 10, HR1, 11)
    hcell(ws, HR2, 10, "Bajarilgan", fill=BQFILL); merge(ws, HR2, 10, HR3, 10)
    hcell(ws, HR2, 11, "Qoldiq", fill=BQFILL); merge(ws, HR2, 11, HR3, 11)

    # --- HAFTALIK LIMIT (kunlik) ---
    col = 12
    day_start = col
    for i in range(7):
        dc = hcell(ws, HR2, col, f'=IF($H$1="","",$H$1+{i})', fill=DAYFILL)
        dc.number_format = "dddd, dd.mm"  # hafta kuni + sana
        merge(ws, HR2, col, HR2, col + 1)
        hcell(ws, HR3, col, "Miqdor", fill=DAYFILL)
        hcell(ws, HR3, col + 1, "Summa", fill=DAYFILL)
        col += 2
    hcell(ws, HR2, col, "Haftalik jami"); merge(ws, HR2, col, HR3, col)
    last_col = col
    hcell(ws, HR1, day_start, "HAFTALIK LIMIT (sanalar avtomatik)", fill=DAYFILL); merge(ws, HR1, day_start, HR1, last_col)

    # JAMI qatori + formulali data qatorlar
    L = get_column_letter
    jrow = HR3 + 1
    data_first, data_last = jrow + 1, jrow + 34
    day_sum_cols = list(range(day_start + 1, last_col, 2))  # kunlik "Summa" ustunlari
    for r in range(data_first, data_last + 1):
        # summasi = narxi * kol-vo (ish haqi, material)
        ws.cell(r, 6, f'=IF(OR($D{r}="",E{r}=""),"",E{r}*$D{r})')
        ws.cell(r, 8, f'=IF(OR($D{r}="",G{r}=""),"",G{r}*$D{r})')
        # Umumiy summa = ish haqi + material
        ws.cell(r, 9, f'=IF(AND(F{r}="",H{r}=""),"",SUM(F{r},H{r}))')
        # Haftalik jami = kunlik summalar yig'indisi
        rng = ",".join(f"{L(c)}{r}" for c in day_sum_cols)
        ws.cell(r, last_col, f'=IF(SUM({rng})=0,"",SUM({rng}))')
        # Bajarilgan = haftalik jami (kunlik bajarilgan ish) ; Qoldiq = umumiy - bajarilgan
        ws.cell(r, 10, f'=IF({L(last_col)}{r}="","",{L(last_col)}{r})')
        ws.cell(r, 11, f'=IF(I{r}="","",I{r}-N(J{r}))')
        for c in range(1, last_col + 1):
            ws.cell(r, c).border = BORDER
    # JAMI SUMMA qatori — ustun bo'yicha yig'indi
    ws.cell(jrow, 2, "JAMI SUMMA:").font = BFONT
    for c in range(1, last_col + 1):
        ws.cell(jrow, c).fill = GFILL
        ws.cell(jrow, c).border = BORDER
    for c in [6, 8, 9, 10, 11] + day_sum_cols + [last_col]:
        cell = ws.cell(jrow, c, f'=SUM({L(c)}{data_first}:{L(c)}{data_last})')
        cell.font = BFONT

    ws.freeze_panes = ws.cell(jrow, 5).coordinate
    ws.column_dimensions["A"].width = 5
    ws.column_dimensions["B"].width = 34
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].width = 9
    for c in range(5, last_col + 1):
        ws.column_dimensions[get_column_letter(c)].width = 13

    # ===================== 2) TEXNIKA (mashina chasti) =====================
    wt = wb.create_sheet("Texnika limit")
    wt["A1"] = "Obyekt:"; wt["A1"].font = BFONT
    wt["B1"] = "________________________"
    wt["E1"] = "Hafta boshi (Dushanba) sanasi →"; wt["E1"].font = BFONT
    wt["H1"].number_format = "dd.mm.yyyy"; wt["H1"].font = BFONT
    fixed2 = ["№", "Bajariladigan ish", "Texnika turi", "O'lchov birligi"]
    for i, t in enumerate(fixed2, start=1):
        hcell(wt, 2, i, t); merge(wt, 2, i, 3, i)
    col = 5
    for i in range(7):
        dc = hcell(wt, 2, col, f'=IF($H$1="","",$H$1+{i})', fill=DAYFILL)
        dc.number_format = "dddd, dd.mm"
        merge(wt, 2, col, 2, col + 2)
        hcell(wt, 3, col, "Miqdor", fill=DAYFILL)
        hcell(wt, 3, col + 1, "Narxi", fill=DAYFILL)
        hcell(wt, 3, col + 2, "Summa", fill=DAYFILL)
        col += 3
    hcell(wt, 2, col, "Haftalik summa"); merge(wt, 2, col, 3, col)
    last2 = col
    day_sum_t = list(range(7, last2, 3))  # har kunning "Summa" ustuni
    for r in range(5, 31):
        for sc in day_sum_t:
            m, n = L(sc - 2), L(sc - 1)  # miqdor, narxi
            wt.cell(r, sc, f'=IF(OR({m}{r}="",{n}{r}=""),"",{m}{r}*{n}{r})')
        rng = ",".join(f"{L(c)}{r}" for c in day_sum_t)
        wt.cell(r, last2, f'=IF(SUM({rng})=0,"",SUM({rng}))')
        for c in range(1, last2 + 1):
            wt.cell(r, c).border = BORDER
    wt.cell(4, 2, "JAMI:").font = BFONT
    for c in range(1, last2 + 1):
        wt.cell(4, c).fill = GFILL; wt.cell(4, c).border = BORDER
    for c in day_sum_t + [last2]:
        wt.cell(4, c, f'=SUM({L(c)}5:{L(c)}30)').font = BFONT
    wt.freeze_panes = "E4"
    wt.column_dimensions["A"].width = 5
    wt.column_dimensions["B"].width = 28
    wt.column_dimensions["C"].width = 20
    wt.column_dimensions["D"].width = 12
    for c in range(5, last2 + 1):
        wt.column_dimensions[get_column_letter(c)].width = 12

    buf = io.BytesIO()
    xl_saqla(wb, buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = 'attachment; filename="haftalik_grafik_qolip.xlsx"'
    return resp


GRAFIK_N = 15  # Excel namunadagi kunlik ustunlar soni (eksport oynasi)


def _grafik_kunlar(start, bugun, tugash=None):
    """Veb grafik uzunligi (kun) — HAFTALIK.
    Tugash sanasi berilgan bo'lsa: boshlanishdan tugashgacha (to'liq haftalarga
    yaxlitlab). Berilmasa: joriy hafta + kelasi haftagacha o'sib boradi.
    Kamida 7 kun, ko'pi 84 kun (12 hafta)."""
    if not start:
        return GRAFIK_N
    if tugash and tugash >= start:
        kun = (tugash - start).days + 1
        return max(7, min(84, ((kun + 6) // 7) * 7))
    farq = (bugun - start).days
    if farq < 0:
        return GRAFIK_N
    return max(GRAFIK_N, min(84, (farq // 7 + 2) * 7))


@login_required
def grafik_list(request):
    """Grafik ishlar — obyektlar ro'yxati, har biriga bosib grafik ochiladi."""
    from django.db.models import Count
    firma_id = request.GET.get("firma") or ""
    projs = (visible_projects(request.user).select_related("firma")
             .annotate(gcount=Count("grafik_rows")).order_by("code"))
    if firma_id:
        projs = projs.filter(firma_id=firma_id)
    rows = [{
        "obj": p,
        "firma": p.firma.name if p.firma_id else "—",
        "gcount": p.gcount,
        "start": p.grafik_start,
    } for p in projs]
    return render(request, "projects/grafik_list.html", {
        "rows": rows, "soni": len(rows),
        "firmalar": visible_firmas(request.user).order_by("name"), "sel_firma": firma_id,
    })


# --- Grafik zanjiri (2026-12-02) -------------------------------------------------------------
# REJA: PTO yoki prorab kiritadi -> Direktor -> Proverchik -> Admin tasdiqlaydi (reja qulflanadi).
# KUNLIK: tasdiqlangach prorab har kuni bajarilganni kiritadi -> PTO -> Direktor -> Proverchik -> Admin.
# Xodimi yo'q bosqich (obyektda PTO yo'q / tizimda proverchik yo'q) o'tkazib yuboriladi.
GK_ZANJIR = ["pto", "dir", "prov", "adm"]
GK_NOM = {"pto": "ПТО", "dir": "Директор", "prov": "Проверчик", "adm": "Админ",
          "approved": "Тасдиқланган", "rejected": "Қайтарилган"}
GRAFIK_CAP = 84   # grafik kun ustunlari chegarasi (12 hafta)


def _pto_bor(p):
    from .models import UserProfile
    return UserProfile.objects.filter(role="pto", projects=p, user__is_active=True).exists()


def _gk_keyingi(p, joriy):
    """Kunlik hisobotning keyingi bosqichi (joriy=None — birinchi bosqich)."""
    tartib = GK_ZANJIR + ["approved"]
    i = tartib.index(joriy) + 1 if joriy in tartib else 0
    for st in tartib[i:]:
        if st == "pto" and not _pto_bor(p):
            continue
        if st == "prov" and not _prov_bor():
            continue
        return st
    return "approved"


def _gk_bosqich_ruxsat(user, st):
    """Shu bosqichda tasdiqlash/qaytarish huquqi (limit zanjiri qoidalari bilan bir xil)."""
    from .roles import is_asosiy_admin, is_asosiy_prov
    asos = is_asosiy_admin(user)
    if st == "pto":
        return (is_pto(user) and not user.is_superuser) or asos
    if st == "dir":
        return (is_director(user) and not user.is_superuser) or asos
    if st == "prov":
        return is_asosiy_prov(user) or is_admin(user)
    if st == "adm":
        return is_admin(user)
    return False


def _grafik_holat(p):
    """(oxirgi tasdiq, hech bo'lmasa bir marta tasdiqlanganmi, zanjirdami, reja tahrirga ochiqmi)."""
    gt = p.grafik_tasdiqlar.select_related("yubordi", "director_by", "prov_by", "decided_by").first()
    tasdiqlangan = p.grafik_tasdiqlar.filter(status="approved").exists()
    jarayonda = bool(gt and gt.status in ("dir", "prov", "adm"))
    ochiq = not jarayonda and (gt is None or gt.status == "rejected" or gt.ochildi)
    return gt, tasdiqlangan, jarayonda, ochiq


def _grafik_boshi(p, bugun):
    return p.grafik_start or p.start_date or bugun


def _gk_qolla(k):
    """Admin tasdiqlagan kunlik qiymatlarini grafik qatorlariga (GrafikRow.days) yozadi."""
    from django.utils import timezone as _tz
    p = k.project
    j = (k.sana - _grafik_boshi(p, _tz.localdate())).days
    if not (0 <= j < GRAFIK_CAP):
        return
    for r in p.grafik_rows.all():
        v = (k.qiymatlar or {}).get(str(r.pk))
        if v is None:
            continue
        days = dict(r.days or {})
        days[str(j)] = v
        r.days = days
        r.save(update_fields=["days", "updated_at"])


def _grafik_qadamlar(p, gt, k):
    """Grafik sahifasi tepasidagi ZANJIR qadamlari (limit jadvalidagidek, 2026-12-02):
    har qadamda — kim tasdiqlagan (ism, vaqt) yoki kim tasdiqlashi kutilmoqda (mas'ul xodimlar).
    Qaytaradi: (reja_qadamlar, reja_pill, kunlik_qadamlar, kunlik_pill)."""
    from django.conf import settings as _st
    from django.contrib.auth import get_user_model
    from django.utils import timezone as _tz
    UU = get_user_model()

    def _v(dt):
        return f"{_tz.localtime(dt):%d.%m %H:%M}" if dt else ""

    def _rol(rol, firma=False):
        qs = UU.objects.filter(is_active=True, is_superuser=False, profile__role=rol)
        qs = qs.filter(profile__firma=p.firma) if firma else qs.filter(profile__projects=p)
        return list(qs.order_by("username"))

    def _ismlar(us):
        return ", ".join(_kim(u) for u in us)
    adm_u = list(UU.objects.filter(is_active=True, is_superuser=True,
                                   username=getattr(_st, "ASOSIY_ADMIN_LOGIN", "admin")))
    kut = {"prorab": _ismlar(_rol("prorab")), "pto": _ismlar(_rol("pto")),
           "dir": _ismlar(_rol("director", True)), "prov": _ismlar(_provlar()), "adm": _ismlar(adm_u)}
    kut["yub"] = ", ".join(x for x in (kut["pto"], kut["prorab"]) if x)

    def _qur(tartib, joriy_i, meta, rad_i=None, rad_kim="", rad_izoh=""):
        """tartib: [(kalit, nom)], meta: kalit -> (user, vaqt). joriy_i — hozirgi qadam indeksi."""
        out = []
        for i, (kl, nom) in enumerate(tartib):
            u, vq = meta.get(kl, (None, None))
            if rad_i is not None and i == rad_i:
                out.append({"nom": nom, "holat": "rad", "kim": rad_kim, "vaqt": "", "izoh": rad_izoh})
            elif i < joriy_i:
                if u is None and kl in ("pto", "prov"):
                    out.append({"nom": nom, "holat": "otkaz", "kim": "ўтказилди", "vaqt": ""})
                else:
                    out.append({"nom": nom, "holat": "ok", "kim": _kim(u), "vaqt": _v(vq)})
            else:
                out.append({"nom": nom, "holat": "joriy" if i == joriy_i else "keyin",
                            "kim": kut.get(kl, "") or "бириктирилмаган", "vaqt": ""})
        return out

    # ---- REJA: ПТО/Прораб -> Директор -> Проверчик -> Админ ----
    rt = [("yub", "ПТО / Прораб"), ("dir", "Директор"), ("prov", "Проверчик"), ("adm", "Админ")]
    if gt is None:
        reja = _qur(rt, 0, {})
        rpill = {"tur": "none", "matn": "Тасдиққа юборилмаган"}
    else:
        meta = {"yub": (gt.yubordi, gt.created_at), "dir": (gt.director_by, gt.director_at),
                "prov": (gt.prov_by, gt.prov_at), "adm": (gt.decided_by, gt.decided_at)}
        if gt.status == "approved":
            reja = _qur(rt, 4, meta)
            rpill = ({"tur": "draft", "matn": "🔓 Таҳрирга очилган"} if gt.ochildi
                     else {"tur": "ok", "matn": "✓ Тасдиқланган"})
        elif gt.status == "rejected":
            ri = 1 if not gt.director_by_id else (2 if (not gt.prov_by_id and _prov_bor()) else 3)
            reja = _qur(rt, ri, meta, rad_i=ri, rad_kim=_kim(gt.decided_by), rad_izoh=gt.decision_note)
            rpill = {"tur": "bad", "matn": "✕ Рад этилган"}
        else:
            ji = {"dir": 1, "prov": 2, "adm": 3}[gt.status]
            reja = _qur(rt, ji, meta)
            rpill = {"tur": "chain", "matn": "Занжирда · " + rt[ji][1]}

    # ---- KUNLIK: Прораб -> ПТО -> Директор -> Проверчик -> Админ ----
    kt = [("prorab", "Прораб"), ("pto", "ПТО"), ("dir", "Директор"), ("prov", "Проверчик"), ("adm", "Админ")]
    if k is None:
        kun = _qur(kt, 0, {})
        kpill = {"tur": "none", "matn": "Ҳисобот юборилмаган"}
    else:
        meta = {"prorab": (k.kiritdi, k.yuborildi_at), "pto": (k.pto_by, k.pto_at), "dir": (k.dir_by, k.dir_at),
                "prov": (k.prov_by, k.prov_at), "adm": (k.adm_by, k.adm_at)}
        sana = f"{k.sana:%d.%m}"
        if k.status == "approved":
            kun = _qur(kt, 5, meta)
            kpill = {"tur": "ok", "matn": f"✓ {sana} тасдиқланган"}
        elif k.status == "rejected":
            ri = next((i for i, (kl, _n) in enumerate(kt) if i and meta[kl][0] is None
                       and not (kl == "pto" and not _pto_bor(p)) and not (kl == "prov" and not _prov_bor())), 4)
            kun = _qur(kt, ri, meta, rad_i=ri, rad_kim=_kim(k.rad_by), rad_izoh=k.decision_note)
            kpill = {"tur": "bad", "matn": f"✕ {sana} қайтарилган"}
        else:
            ji = {"pto": 1, "dir": 2, "prov": 3, "adm": 4}[k.status]
            kun = _qur(kt, ji, meta)
            kpill = {"tur": "chain", "matn": f"{sana} · {kt[ji][1]}да"}
    return reja, rpill, kun, kpill


@login_required
def grafik_web(request, pk):
    """Ish grafigi — brauzerda (namunadagi «график работа» kabi tahrirlanadigan jadval)."""
    from .models import GrafikKunlik
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    gt, tasdiqlangan, tasdiq_jarayonda, reja_ochiq = _grafik_holat(p)
    reja_huquq = is_pto(request.user) or is_prorab(request.user)
    can_edit = reja_huquq and reja_ochiq
    from django.utils import timezone as _tz
    bugun = _tz.localdate()

    if request.method == "POST":
        if not reja_huquq:
            raise PermissionDenied("Grafikni faqat PTO yoki prorab tahrirlaydi.")
        if not reja_ochiq:
            messages.error(request, "Grafik tasdiq jarayonida yoki tasdiqlangan — rejani o'zgartirib bo'lmaydi. "
                                    "O'zgartirish kerak bo'lsa admin «Таҳрирга очиш» qiladi.")
            return redirect("grafik_web", pk=pk)
        if p.grafik_kunliklar.filter(status__in=GK_ZANJIR).exists():
            messages.error(request, "Tekshiruvdagi kunlik hisobotlar bor — avval ular yakunlansin, "
                                    "keyin rejani o'zgartiring.")
            return redirect("grafik_web", pk=pk)
        # Jadval WYSIWYG: sarlavha sanalari tanlangan boshlanishga qarab jonli
        # yangilanadi — foydalanuvchi qaysi ustunda nimani ko'rsa, shu saqlanadi
        gs = (request.POST.get("grafik_start") or "").strip()
        ge = (request.POST.get("grafik_end") or "").strip()
        try:
            p.grafik_start = datetime.date.fromisoformat(gs) if gs else None
        except ValueError:
            p.grafik_start = None
        try:
            p.grafik_end = datetime.date.fromisoformat(ge) if ge else None
        except ValueError:
            p.grafik_end = None
        p.save(update_fields=["grafik_start", "grafik_end"])

        rids = request.POST.getlist("rid")
        names = request.POST.getlist("name")
        units = request.POST.getlist("unit")
        qtys = request.POST.getlist("qty")
        plans = request.POST.getlist("plan")
        m_boshlar = request.POST.getlist("muddat_boshi")
        muddatlar = request.POST.getlist("muddat")
        srok_offs = request.POST.getlist("srok_off")
        srok_ons = request.POST.getlist("srok_on")
        resps = request.POST.getlist("responsible")
        notes = request.POST.getlist("note")

        # Qatorlar ID bo'yicha O'RNIDA yangilanadi (2026-12-02): kunlik hisobotlar qator ID'siga
        # bog'langan. Kunlik qiymatlar (days) bu formadan O'QILMAYDI — faqat kunlik hisobot orqali.
        eski = {r.pk: r for r in p.grafik_rows.all()}
        ishlatildi = set()
        saqlash, yangi = [], []
        t = 0
        for i in range(len(names)):
            nm = " ".join((names[i] or "").split())
            yangi_note = " ".join((notes[i] if i < len(notes) else "").split())[:500]
            qv = _to_dec(qtys[i] if i < len(qtys) else "0") or Decimal("0")
            pv = _to_dec(plans[i] if i < len(plans) else "0") or Decimal("0")
            try:
                rid = int(rids[i]) if i < len(rids) and rids[i].strip() else None
            except ValueError:
                rid = None
            r = eski.get(rid) if rid not in ishlatildi else None
            if not nm and qv == 0 and not (r and r.days):
                continue
            mb = None
            try:
                mb_s = (m_boshlar[i] if i < len(m_boshlar) else "").strip()
                mb = datetime.date.fromisoformat(mb_s) if mb_s else None
            except ValueError:
                mb = None
            try:
                md = int(muddatlar[i]) if i < len(muddatlar) and muddatlar[i].strip() else 0
            except ValueError:
                md = 0

            def _idx_list(qatorlar_ro):
                nat = []
                if i < len(qatorlar_ro):
                    for tok in (qatorlar_ro[i] or "").split(","):
                        tok = tok.strip()
                        if tok.isdigit() and 0 <= int(tok) < GRAFIK_CAP:
                            nat.append(int(tok))
                return nat
            t += 1
            if r is None:
                r = GrafikRow(project=p, days={}, note_tarix=[])
                yangi.append(r)
            else:
                ishlatildi.add(r.pk)
                saqlash.append(r)
                # izoh o'zgargan bo'lsa ESKISI TARIXGA tushadi
                eski_note = (r.note or "").strip()
                if eski_note and eski_note != yangi_note:
                    r.note_tarix = (list(r.note_tarix or []) + [{"s": bugun.isoformat(), "t": eski_note}])[-30:]
            r.tartib = t
            r.name = nm[:500]
            r.unit = (units[i] if i < len(units) else "").strip()[:32]
            r.qty, r.plan = qv, pv
            r.muddat_boshi, r.muddat = mb, max(0, min(md, 366))
            r.srok_off, r.srok_on = _idx_list(srok_offs), _idx_list(srok_ons)
            r.responsible = (resps[i] if i < len(resps) else "").strip()[:255]
            r.note = yangi_note
        with transaction.atomic():
            p.grafik_rows.exclude(pk__in=ishlatildi).delete()
            for r in saqlash:
                r.save()
            GrafikRow.objects.bulk_create(yangi)
        messages.success(request, f"Grafik saqlandi ({len(saqlash) + len(yangi)} qator).")
        return redirect("grafik_web", pk=pk)

    # GET — sana doim ko'rinsin (tanlanmagan bo'lsa: obyekt boshi yoki bugun)
    eff_start = _grafik_boshi(p, bugun)
    N = _grafik_kunlar(eff_start, bugun, p.grafik_end)
    rows = list(p.grafik_rows.all())
    kunliklar = {k.sana: k for k in GrafikKunlik.objects.filter(
        project=p, sana__gte=eff_start, sana__lt=eff_start + datetime.timedelta(days=N)
    ).select_related("kiritdi", "rad_by")}
    kunlik_huquq = tasdiqlangan and is_prorab(request.user)
    # Har bir kun: sana, o'tganmi (bugundan oldin), qaysi haftaga tegishli, kunlik hisobot holati
    days = []
    for j in range(N):
        d = eff_start + datetime.timedelta(days=j)
        k = kunliklar.get(d)
        eski_bor = k is None and any(str(j) in (r.days or {}) for r in rows)
        days.append({
            "i": j, "label": d.strftime("%d.%m"), "iso": d.isoformat(),
            "is_past": d < bugun, "week": (d - eff_start).days // 7, "k": k,
            "kst": k.status if k else ("approved" if eski_bor else ""),
            "tahrir": kunlik_huquq and d <= bugun and not eski_bor and (k is None or k.status == "rejected"),
        })
    # Hafta guruhlari — sarlavha ustuni uchun (colspan)
    week_groups = []
    for w in sorted({dd["week"] for dd in days}):
        wdays = [dd for dd in days if dd["week"] == w]
        week_groups.append({
            "week": w, "span": len(wdays),
            "label": f"{wdays[0]['label']} — {wdays[-1]['label']}",
            "all_past": all(dd["is_past"] for dd in wdays),
        })
    eski_kun = sum(1 for dd in days if dd["is_past"])
    grows = []

    def _kun_str(v):
        # «%g» katta sonlarni 1.23e+06 ko'rinishida buzardi — aniq format
        s = f"{float(v):.3f}".rstrip("0").rstrip(".")
        return s or "0"
    for r in rows:
        kunlar = []
        for dd in days:
            k = dd["k"]
            if k is not None and k.status != "approved":
                v = (k.qiymatlar or {}).get(str(r.pk))     # tekshiruvdagi / qaytarilgan qiymat
            else:
                v = (r.days or {}).get(str(dd["i"]))
            kunlar.append({"v": "" if v is None else _kun_str(v), "kst": dd["kst"], "e": dd["tahrir"]})
        grows.append({"r": r, "days": kunlar})
    # Shu foydalanuvchi tekshiradigan kunlik hisobotlar (o'z bosqichida)
    kut_kunlar = [k for k in GrafikKunlik.objects.filter(project=p, status__in=GK_ZANJIR)
                  .select_related("kiritdi").order_by("sana")]
    for k in kut_kunlar:
        k.mening = _gk_bosqich_ruxsat(request.user, k.status)
        k.bosqich_nom = GK_NOM.get(k.status, k.status)
    # Zanjir kartasidagi kunlik hisobot: tekshiruvdagi eng eskisi, bo'lmasa oxirgi qaytarilgan/tasdiqlangan
    k_kart = (kut_kunlar[0] if kut_kunlar else
              GrafikKunlik.objects.filter(project=p).select_related(
                  "kiritdi", "pto_by", "dir_by", "prov_by", "adm_by", "rad_by").order_by("-yuborildi_at", "-id").first())
    reja_qadam, reja_pill, kun_qadam, kun_pill = _grafik_qadamlar(p, gt, k_kart)
    return render(request, "projects/grafik_web.html", {
        "p": p, "grows": grows, "N_range": list(range(N)),
        "days": days, "week_groups": week_groups, "eski_kun": eski_kun,
        "eski_hafta": sum(1 for wg in week_groups if wg["all_past"]),
        "can_edit": can_edit, "reja_huquq": reja_huquq, "N": N,
        "grafik_start": eff_start.isoformat(),
        "grafik_end": p.grafik_end.isoformat() if p.grafik_end else "",
        "g_tasdiq": gt, "tasdiqlangan": tasdiqlangan,
        "tasdiq_jarayonda": tasdiq_jarayonda,
        "kunlik_huquq": kunlik_huquq,
        "kunlik_tahrir_bor": any(dd["tahrir"] for dd in days) and bool(rows),
        "kut_kunlar": kut_kunlar,
        "reja_qadam": reja_qadam, "reja_pill": reja_pill, "kun_qadam": kun_qadam, "kun_pill": kun_pill,
        "qayta_kunlar": [dd for dd in days if dd["kst"] == "approved"] if is_admin(request.user) else [],
        "kun_tarix": [(k_.sana, t_) for k_ in GrafikKunlik.objects.filter(project=p).exclude(tarix=[]).order_by("-sana")[:10]
                      for t_ in reversed(k_.tarix or [])][:15],
        "is_admin": is_admin(request.user),
        "gk_nom": GK_NOM,
    })


@login_required
def grafik_tasdiq_yubor(request, pk):
    """PTO yoki prorab grafikni (rejani) TASDIQQA yuboradi: direktor -> proverchik -> admin."""
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    if not (is_pto(request.user) or is_prorab(request.user)):
        raise PermissionDenied("Grafikni tasdiqqa PTO yoki prorab yuboradi.")
    if request.method != "POST":
        return redirect("grafik_web", pk=pk)
    from .models import GrafikTasdiq
    _gt, _tb, jarayonda, ochiq = _grafik_holat(p)
    if jarayonda:
        messages.error(request, "Grafik allaqachon tasdiq jarayonida.")
        return redirect("grafik_web", pk=pk)
    if not ochiq:
        messages.error(request, "Grafik tasdiqlangan. O'zgartirish uchun admin «Таҳрирга очиш» qilishi kerak.")
        return redirect("grafik_web", pk=pk)
    if not p.grafik_rows.exists():
        messages.error(request, "Grafik bo'sh — avval qatorlarni kiritib saqlang.")
        return redirect("grafik_web", pk=pk)
    GrafikTasdiq.objects.create(project=p, yubordi=request.user)
    messages.success(request, "Grafik direktor tasdig'iga yuborildi.")
    return redirect("grafik_web", pk=pk)


@login_required
def grafik_tasdiq_action(request, pk):
    """Grafik (reja) tasdig'i: direktor (yoki asosiy admin) -> proverchik -> admin."""
    from .models import GrafikTasdiq
    from .roles import is_asosiy_admin as _asos, is_asosiy_prov as _asos_prov
    gt = get_object_or_404(GrafikTasdiq.objects.select_related("project"), pk=pk)
    _firma_yoki_403(request, gt.project)
    if request.method != "POST":
        return redirect(reverse("dashboard") + "?tab=tasdiqlar")
    a = request.POST.get("action")
    from django.utils import timezone as _tz
    qayt = _xavfsiz_referer(request, "dashboard")

    def _rad():
        izoh = (request.POST.get("decision_note") or "").strip()
        if not izoh:
            messages.error(request, "Rad etish sababini yozing.")
            return False
        gt.status = "rejected"
        gt.decided_by = request.user
        gt.decided_at = _tz.now()
        gt.decision_note = izoh[:500]
        gt.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
        messages.info(request, f"{gt.project.code} grafigi rad etildi: {izoh}")
        return True

    if a in ("dir_approve", "dir_reject"):
        if request.user.is_superuser and not _asos(request.user):
            messages.error(request, "Direktor bosqichini HAQIQIY direktor yoki "
                                    "ASOSIY admin tasdiqlaydi.")
            return redirect(qayt)
        if not (is_director(request.user) or _asos(request.user)):
            raise PermissionDenied("Faqat direktor.")
        if gt.status != "dir":
            messages.error(request, "Bu grafik direktor bosqichida emas.")
        elif a == "dir_approve":
            gt.status = "prov" if _prov_bor() else "adm"
            gt.director_by = request.user
            gt.director_at = _tz.now()
            gt.save(update_fields=["status", "director_by", "director_at"])
            messages.success(request, f"{gt.project.code} grafigi — direktor tasdiqladi, "
                             + ("proverchik tekshiruviga o'tdi." if gt.status == "prov" else "admin tasdig'iga o'tdi."))
        else:
            _rad()
    elif a in ("prov_approve", "prov_reject"):
        if not (_asos_prov(request.user) or is_admin(request.user)):
            raise PermissionDenied("Faqat (asosiy) proverchik.")
        if gt.status != "prov":
            messages.error(request, "Bu grafik proverchik bosqichida emas.")
        elif a == "prov_approve":
            gt.status = "adm"
            gt.prov_by = request.user
            gt.prov_at = _tz.now()
            gt.save(update_fields=["status", "prov_by", "prov_at"])
            messages.success(request, f"{gt.project.code} grafigi — proverchik tekshirdi, admin tasdig'iga o'tdi.")
        else:
            _rad()
    elif a in ("approve", "reject"):
        if not is_admin(request.user):
            raise PermissionDenied("Faqat admin.")
        if gt.status != "adm":
            messages.error(request, "Bu grafik admin bosqichida emas (avval direktor va proverchik tekshiradi).")
        elif a == "approve":
            gt.status = "approved"
            gt.decided_by = request.user
            gt.decided_at = _tz.now()
            gt.save(update_fields=["status", "decided_by", "decided_at"])
            p = gt.project
            if not p.grafik_start:
                # kunlik hisobotlar sanasi ustunga shu sana orqali bog'lanadi — «bugun»ga suzib ketmasin
                p.grafik_start = _grafik_boshi(p, _tz.localdate())
                p.save(update_fields=["grafik_start"])
            messages.success(request, f"{gt.project.code} grafigi TASDIQLANDI. Endi prorab har kuni bajarilganni kiritadi.")
        else:
            _rad()
    elif a == "ochish":
        # Tasdiqlangan rejani o'zgartirish uchun ochish — PTO/prorab tahrirlab qayta yuboradi
        if not is_admin(request.user):
            raise PermissionDenied("Faqat admin.")
        if gt.status != "approved" or gt.project.grafik_tasdiqlar.first() != gt:
            messages.error(request, "Faqat oxirgi tasdiqlangan grafikni ochish mumkin.")
        else:
            gt.ochildi = True
            gt.save(update_fields=["ochildi"])
            messages.success(request, f"{gt.project.code} grafigi tahrirga ochildi. O'zgartirilgach qayta tasdiqqa yuboriladi.")
    return redirect(qayt)


@login_required
def grafik_kunlik_yubor(request, pk):
    """Prorab tasdiqlangan grafik bo'yicha kunlik bajarilganni yuboradi (har kun — alohida hisobot)."""
    import re as _re
    from collections import defaultdict
    from django.utils import timezone as _tz
    from .models import GrafikKunlik
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    if not is_prorab(request.user):
        raise PermissionDenied("Kunlik bajarilganni prorab kiritadi.")
    if request.method != "POST":
        return redirect("grafik_web", pk=pk)
    _gt, tasdiqlangan, _j, _o = _grafik_holat(p)
    if not tasdiqlangan:
        messages.error(request, "Grafik hali tasdiqlanmagan — kunlik bajarilgan admin tasdig'idan keyin kiritiladi.")
        return redirect("grafik_web", pk=pk)
    bugun = _tz.localdate()
    boshi = _grafik_boshi(p, bugun)
    rows = {str(r.pk): r for r in p.grafik_rows.all()}
    kunlar = defaultdict(dict)
    for kalit, qiymat in request.POST.items():
        m = _re.fullmatch(r"kv_(\d+)_(\d+)", kalit)
        if not m or m.group(1) not in rows:
            continue
        j = int(m.group(2))
        v = (qiymat or "").strip()
        if not v or not (0 <= j < GRAFIK_CAP):
            continue
        d = _to_dec(v)
        if d is None or d < 0:
            continue
        kunlar[j][m.group(1)] = float(d)    # 0 ham — «ish bo'lmagan kun»
    yuborildi, otkazildi = [], []
    now = _tz.now()
    for j, qiym in sorted(kunlar.items()):
        sana = boshi + datetime.timedelta(days=j)
        k = GrafikKunlik.objects.filter(project=p, sana=sana).first()
        eski_bor = k is None and any(str(j) in (r.days or {}) for r in rows.values())
        if sana > bugun or eski_bor or (k is not None and k.status != "rejected"):
            otkazildi.append(sana.strftime("%d.%m"))
            continue
        if k is None:
            k = GrafikKunlik(project=p, sana=sana)
        k.qiymatlar = qiym
        k.status = _gk_keyingi(p, None)
        k.kiritdi = request.user
        k.yuborildi_at = now
        for f in ("pto", "dir", "prov", "adm", "rad"):
            setattr(k, f + "_by", None)
            setattr(k, f + "_at", None)
        k.decision_note = ""
        k.save()
        yuborildi.append(f"{sana.strftime('%d.%m')} → {GK_NOM.get(k.status, k.status)}")
    if yuborildi:
        messages.success(request, "Kunlik hisobot tekshiruvga yuborildi: " + ", ".join(yuborildi) + ".")
    if otkazildi:
        messages.error(request, "Bu kunlar yuborilmadi (kelajak, tekshiruvda yoki tasdiqlangan): " + ", ".join(otkazildi) + ".")
    if not yuborildi and not otkazildi:
        messages.error(request, "Hech qanday qiymat kiritilmagan. Ish bo'lmagan kunga 0 yozing.")
    return redirect("grafik_web", pk=pk)


@login_required
def grafik_kunlik_action(request, pk):
    """Kunlik hisobot: PTO -> Direktor -> Proverchik -> Admin tasdiqlaydi yoki sabab bilan qaytaradi."""
    from django.utils import timezone as _tz
    from .models import GrafikKunlik
    k = get_object_or_404(GrafikKunlik.objects.select_related("project"), pk=pk)
    _firma_yoki_403(request, k.project)
    qayt = _xavfsiz_referer(request, "dashboard")
    if request.method != "POST":
        return redirect(qayt)
    if k.status not in GK_ZANJIR:
        messages.error(request, f"{k.sana:%d.%m} hisoboti tekshiruvda emas.")
        return redirect(qayt)
    if not _gk_bosqich_ruxsat(request.user, k.status):
        raise PermissionDenied(f"Bu hisobot hozir «{GK_NOM.get(k.status)}» bosqichida.")
    a = request.POST.get("action")
    if a == "approve":
        st = k.status
        setattr(k, st + "_by", request.user)
        setattr(k, st + "_at", _tz.now())
        k.status = _gk_keyingi(k.project, st)
        with transaction.atomic():
            k.save()
            if k.status == "approved":
                _gk_qolla(k)
        messages.success(request, f"{k.project.code} · {k.sana:%d.%m} — "
                         + ("TASDIQLANDI, grafikka yozildi." if k.status == "approved"
                            else f"{GK_NOM.get(k.status)} bosqichiga o'tdi."))
    elif a == "reject":
        izoh = (request.POST.get("decision_note") or "").strip()
        if not izoh:
            messages.error(request, "Qaytarish sababini yozing.")
            return redirect(qayt)
        k.tarix = list(k.tarix or []) + [{"s": f"{_tz.localtime():%d.%m.%Y %H:%M}", "kim": _kim(request.user),
                                          "amal": f"Қайтарди ({GK_NOM.get(k.status)})", "izoh": izoh[:500],
                                          "q": k.qiymatlar}]
        k.status = "rejected"
        k.rad_by = request.user
        k.rad_at = _tz.now()
        k.decision_note = izoh[:500]
        k.save()
        messages.info(request, f"{k.project.code} · {k.sana:%d.%m} prorabga qaytarildi: {izoh}")
    return redirect(qayt)


@login_required
def grafik_kunlik_qayta_och(request, pk):
    """ADMIN tasdiqlangan kunni QAYTA OCHADI (2026-12-02): qiymatlar grafikdan olib tashlanadi,
    kun sabab bilan prorabga qaytadi; prorab tuzatib qayta yuboradi (yana to'liq zanjir).
    Eski usulda (kunlik hisobotsiz) kiritilgan kun ham ochiladi — qiymatlari hisobotga ko'chiriladi."""
    from django.utils import timezone as _tz
    from .models import GrafikKunlik
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    if not is_admin(request.user):
        raise PermissionDenied("Tasdiqlangan kunni faqat admin qayta ochadi.")
    if request.method != "POST":
        return redirect("grafik_web", pk=pk)
    izoh = (request.POST.get("sabab") or "").strip()
    try:
        sana = datetime.date.fromisoformat((request.POST.get("sana") or "").strip())
    except ValueError:
        sana = None
    if not sana or not izoh:
        messages.error(request, "Кунни танланг ва қайта очиш сабабини ёзинг.")
        return redirect("grafik_web", pk=pk)
    j = (sana - _grafik_boshi(p, _tz.localdate())).days
    rows = list(p.grafik_rows.all())
    k = GrafikKunlik.objects.filter(project=p, sana=sana).first()
    eski = {str(r.pk): r.days[str(j)] for r in rows if str(j) in (r.days or {})}
    if k is not None and k.status != "approved":
        messages.error(request, f"{sana:%d.%m} тасдиқланмаган — уни занжирдаги ходим «Қайтариш» билан қайтаради.")
        return redirect("grafik_web", pk=pk)
    if k is None and not eski:
        messages.error(request, f"{sana:%d.%m} кунида тасдиқланган қиймат йўқ.")
        return redirect("grafik_web", pk=pk)
    with transaction.atomic():
        if k is None:
            k = GrafikKunlik(project=p, sana=sana, qiymatlar=eski)
        qiym = dict(eski or k.qiymatlar or {})
        for r in rows:
            if str(j) in (r.days or {}):
                d = dict(r.days)
                d.pop(str(j))
                r.days = d
                r.save(update_fields=["days", "updated_at"])
        k.qiymatlar = qiym
        k.tarix = list(k.tarix or []) + [{"s": f"{_tz.localtime():%d.%m.%Y %H:%M}", "kim": _kim(request.user),
                                          "amal": "Админ қайта очди", "izoh": izoh[:500], "q": qiym}]
        k.status = "rejected"
        k.rad_by = request.user
        k.rad_at = _tz.now()
        k.decision_note = ("Админ қайта очди: " + izoh)[:500]
        k.save()
    messages.success(request, f"{sana:%d.%m} қайта очилди — қийматлар графикдан олинди, прорабга қайтарилди.")
    return redirect("grafik_web", pk=pk)


@login_required
def grafik_rabota(request, pk=None):
    """Ish grafigi — namunadagi AYNAN qolipda (grafik_namuna.xlsx dan)."""
    obj_name = "________________________"
    start = None
    fname = "grafik_rabota.xlsx"
    if pk:
        p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
        obj_name = p.name
        start = p.start_date
        fname = "grafik_rabota_%s.xlsx" % p.code

    import openpyxl
    from openpyxl.cell.cell import MergedCell
    from openpyxl.styles import PatternFill
    from django.conf import settings as _s

    tpl = _s.BASE_DIR / "projects" / "xlsx" / "grafik_namuna.xlsx"
    wb = openpyxl.load_workbook(tpl)
    _qolip_f = formulalar(wb)      # qolipdagi formulalar — ishonchli

    BOSH_FILL = PatternFill()   # rangsiz

    def clear_rows(ws, first_row):
        # Yozuvlar BILAN birga namunadagi eski RANGLAR ham tozalanadi —
        # aks holda shablonning sariq/yashil/qizil kataklari hisobotda qolib ketadi
        for row in ws.iter_rows(min_row=first_row, max_row=ws.max_row):
            for cell in row:
                if not isinstance(cell, MergedCell):
                    cell.value = None
                    if cell.fill and cell.fill.patternType:
                        cell.fill = BOSH_FILL

    # ===== 1) grafik =====
    ws = wb["график"]
    ws["A1"] = obj_name
    clear_rows(ws, 4)
    # Vebda kiritilgan grafik qatorlari (bo'lsa) — ranglari bilan chiqadi
    grows = list(p.grafik_rows.all()) if pk else []
    if pk and p.grafik_start:
        start = p.grafik_start
    oxirgi = max(21, 3 + len(grows))
    # No + JONLI formulalar: kunlik H..V (8..22), E=5, G=7 (foiz), W=23 (qoldiq).
    # Z (yashirin) = oynadan TASHQARIDAGI haftalar yig'indisi — formulaga qo'shiladi,
    # shunda Excel ichida kun kataklarini o'zgartirsangiz foiz/qoldiq o'zi qayta hisoblanadi
    F_FOIZ = PatternFill("solid", fgColor="FFFDF0D2")   # och sariq fon
    for i, r in enumerate(range(4, oxirgi + 1), start=1):
        ws.cell(r, 1).value = i
        gc = ws.cell(r, 7)
        gc.value = f'=IF($E{r}="","",(SUM(H{r}:V{r})+N($Z{r}))/$E{r})'
        gc.number_format = "0%"
        gc.fill = F_FOIZ
        ws.cell(r, 23).value = f'=IF($E{r}="","",$E{r}-SUM(H{r}:V{r})-N($Z{r}))'
    ws.cell(3, 26).value = "oyna tashqarisi"
    ws.column_dimensions["Z"].hidden = True
    # Foiz katagi TO'Q SARIQ chiziq bilan foizga qarab TO'LIB boradi (data bar)
    from openpyxl.formatting.rule import DataBarRule
    ws.conditional_formatting.add(
        f"G4:G{oxirgi}",
        DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1,
                    color="FFC000", showValue=True))
    # Surilma oyna: grafik haftalik davom etadi, Excel 15 kunlik panelga
    # O'TGAN HAFTA + JORIY HAFTA (+ keyingi kunlar) chiqadi
    ofs = 0
    if grows and start:
        from django.utils import timezone as _tz
        farq = (_tz.localdate() - start).days
        if farq >= 0 and farq // 7 >= 2:
            ofs = (farq // 7 - 1) * 7
    if start:
        ws.cell(3, 8).value = start + datetime.timedelta(days=ofs)
        for j in range(1, 15):
            ws.cell(3, 8 + j).value = f'=IF($H$3="","",$H$3+{j})'
    # Ma'lumotlar + namunadagi ranglar: 0 -> QIZIL, plandan kam -> SARIQ,
    # plan bajarilgan -> YASHIL (bo'sh kun rangsiz)
    if grows:
        F_QIZIL = PatternFill("solid", fgColor="FFFF0000")
        F_SARIQ = PatternFill("solid", fgColor="FFFFFF00")
        F_YASHIL = PatternFill("solid", fgColor="FF00B050")
        F_KOK = PatternFill("solid", fgColor="FFD7E9FB")   # srok (muddat) kunlari
        for idx, g in enumerate(grows):
            r = 4 + idx
            ws.cell(r, 2).value = g.name or None
            ws.cell(r, 4).value = g.unit or None
            ws.cell(r, 5).value = float(g.qty) if g.qty else None
            ws.cell(r, 6).value = float(g.plan) if g.plan else None
            ws.cell(r, 24).value = g.responsible or None
            ws.cell(r, 25).value = g.note or None
            # Z = oynadan tashqaridagi kunlar yig'indisi (formula shuni qo'shib hisoblaydi)
            tashqari = 0.0
            for k, v in (g.days or {}).items():
                try:
                    ki = int(k)
                except (TypeError, ValueError):
                    continue
                if not (ofs <= ki < ofs + GRAFIK_N):
                    tashqari += float(v)
            ws.cell(r, 26).value = tashqari
            plan = float(g.plan or 0)
            # Srok (muddat) oralig'i — vebdagi och ko'k belgi bilan bir xil
            boshi = None
            if g.muddat and start:
                boshi = 0
                if g.muddat_boshi:
                    boshi = (g.muddat_boshi - start).days
            off = set(int(x) for x in (g.srok_off or []))
            qosh = set(int(x) for x in (g.srok_on or []))
            for j in range(GRAFIK_N):
                gi = ofs + j
                c = ws.cell(r, 8 + j)
                v = (g.days or {}).get(str(gi))
                if v is not None:
                    v = float(v)
                    c.value = int(v) if v == int(v) else v
                    if v <= 0:
                        c.fill = F_QIZIL
                    elif plan > 0 and v < plan:
                        c.fill = F_SARIQ
                    else:
                        c.fill = F_YASHIL
                else:
                    srokmi = (boshi is not None and boshi <= gi < boshi + g.muddat
                              and gi not in off) or (gi in qosh)
                    if srokmi:
                        c.fill = F_KOK

    # ===== 2) Solyarka va gaz =====
    if "Солярка ва газ" in wb.sheetnames:
        wf = wb["Солярка ва газ"]
        try:
            wf["A1"] = obj_name
        except Exception:
            pass
        clear_rows(wf, 4)

    buf = io.BytesIO()
    xl_saqla(wb, buf, ishonchli=_qolip_f)
    buf.seek(0)
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="%s"' % fname
    return resp


def _xavfsiz_referer(request, fallback_name):
    """Referer'ga qaytish — faqat o'z saytimiz ichida bo'lsa (ochiq redirect emas)."""
    from django.utils.http import url_has_allowed_host_and_scheme
    ref = request.META.get("HTTP_REFERER") or ""
    if ref and url_has_allowed_host_and_scheme(ref, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return ref
    return reverse(fallback_name)


def _moliya_yoza_oladi(user):
    """To'lovni FAQAT BUXGALTER yozadi (admin ham ko'radi, lekin yozmaydi —
    moliya javobgarligi buxgalterda qolsin)."""
    from .roles import is_bux
    return bool(is_bux(user))


def moliya_kora_oladi(user):
    """Moliyalashtirish bo'limini KIM KO'RADI: hamma, FAQAT PRORAB emas
    (menyu ham, sahifa ham, obyektdagi berildi/qarz ko'rsatkichlari ham)."""
    from .roles import is_prorab
    return bool(user.is_authenticated and not is_prorab(user))


@login_required
def moliya(request):
    """MOLIYALASHTIRISH — UMUMIY LIMIT JADVALI bo'yicha (2026-10-12).
    Obyekt tanlanadi → har raqamli limit to'liq jadval: Umumiy / Bajarilgan / Qolgan
    + BERILGAN (buxgalter to'lovlari) / QOLGAN OSTATKI (limit − berilgan) / IZOH.
    To'lov limit qatoriga yoziladi; eski haftalik to'lovlar mos qatorga qo'shiladi.
    Obyekt tanlanmasa — obyektlar ro'yxati (limit / bajarilgan / berildi / ostatki)."""
    from django.db.models import Q
    from django.utils import timezone
    from .models import Moliya, LimitItem, MoliyaTahrirSorov
    if not moliya_kora_oladi(request.user):
        raise PermissionDenied("Moliyalashtirish bo'limi prorabga ko'rsatilmaydi.")
    yoza_oladi = _moliya_yoza_oladi(request.user)
    is_adm = is_admin(request.user)
    vp_all = visible_projects(request.user)
    vp = vp_all
    firma_id = request.GET.get("firma") or ""
    proj_id = request.GET.get("obyekt") or ""
    if firma_id.isdigit():
        vp = vp.filter(firma_id=int(firma_id))
    else:
        firma_id = ""
    if not proj_id.isdigit():
        proj_id = ""
    KCLS = {"material": "mat", "labor": "lab", "machinery": "mach", "other": "oth", "avans": "av"}

    def _dec(x):
        return Decimal(str(x or 0))

    # ---------- OBYEKTLAR RO'YXATI ----------
    obyektlar = []
    j_lim = j_baj = j_ber = Decimal("0")
    j_qarz = Decimal("0")
    oxirgi_tolov = {}
    for m in (Moliya.objects.filter(Q(item__request__project__in=vp) | Q(limit_item__project__in=vp), bekor=False)
              .select_related("item__request", "limit_item").order_by("-sana", "-id")):
        pid = m.limit_item.project_id if m.limit_item_id else m.item.request.project_id
        oxirgi_tolov.setdefault(pid, m.sana)
    # Ochiq tahrir so'rovlari — obyekt bo'yicha soni (admin ko'radi)
    sorov_soni = {}
    for sr in (MoliyaTahrirSorov.objects.filter(status=MoliyaTahrirSorov.Status.SOROV)
               .filter(Q(limit_item__project__in=vp) | Q(item__request__project__in=vp))
               .select_related("limit_item", "item__request")):
        pid = sr.limit_item.project_id if sr.limit_item_id else sr.item.request.project_id
        sorov_soni[pid] = sorov_soni.get(pid, 0) + 1
    from .models import obyekt_yigindilar
    _Y = obyekt_yigindilar(vp)
    for p in vp.select_related("firma").order_by("code"):
        lim_s = p.budget_total or Decimal("0")
        baj = _Y[p.pk]["sarf"]
        ber = _Y[p.pk]["ber"]
        ost = lim_s - ber
        qarz = baj - ber if baj > ber else Decimal("0")
        j_lim += lim_s; j_baj += baj; j_ber += ber; j_qarz += qarz
        toliq = lim_s > 0 and ost <= 0
        if toliq:
            holat, holat_nom = "toliq", "To'liq"
        elif qarz > Decimal("0.5"):
            holat, holat_nom = "qarz", "Qarz " + _money(qarz)
        elif ber <= 0:
            holat, holat_nom = "yoq", "Boshlanmagan"
        else:
            holat, holat_nom = "ok", "Bajarilgani berilgan"
        obyektlar.append({
            "p": p, "lim_str": _money(lim_s), "baj_str": _money(baj), "ber_str": _money(ber),
            "ost_str": _money(ost), "ost_manfiy": ost < 0, "qarz": qarz, "qarz_str": _money(qarz),
            "foiz": min(100, int(ber / lim_s * 100)) if lim_s > 0 else 0,
            "toliq": toliq, "holat": holat, "holat_nom": holat_nom,
            "limit_soni": _Y[p.pk]["lim_soni"],
            "oxirgi": oxirgi_tolov.get(p.pk), "sorov_soni": sorov_soni.get(p.pk, 0),
            "q": f"{p.code} {p.name} {p.firma.name if p.firma_id else ''}".lower(),
        })
    tartib = request.GET.get("tartib") or "ost"
    if tartib == "qarz":
        obyektlar.sort(key=lambda d: -d["qarz"])
    elif tartib == "ost":
        obyektlar.sort(key=lambda d: -(Decimal(d["ost_str"].replace(" ", "") or 0)))
    reyting = sorted([d for d in obyektlar if d["qarz"] > 0], key=lambda d: -d["qarz"])[:5]
    r_max = reyting[0]["qarz"] if reyting else Decimal("1")
    for d in reyting:
        d["qarz_foiz"] = int(d["qarz"] / r_max * 100) if r_max else 0
    jami = {"lim": _money(j_lim), "baj": _money(j_baj), "ber": _money(j_ber),
            "ost": _money(j_lim - j_ber), "ost_manfiy": j_lim - j_ber < 0, "qarz": _money(j_qarz),
            "foiz": min(100, int(j_ber / j_lim * 100)) if j_lim > 0 else 0,
            "soni": len(obyektlar), "qarz_soni": sum(1 for d in obyektlar if d["holat"] == "qarz"),
            "toliq_soni": sum(1 for d in obyektlar if d["toliq"]), "sorov_soni": sum(sorov_soni.values())}

    # ---------- TANLANGAN OBYEKT — LIMIT JADVALI ----------
    sel_p, limit_bloklar = None, []
    if proj_id:
        sel_p = vp_all.filter(pk=int(proj_id)).select_related("firma").first()
    if sel_p is not None:
        for lim in sel_p.limitlar.order_by("raqam"):
            # Bajarilgan = TASDIQLANGAN haftaliklar (shu limit) — nom+bo'lim kesimida
            fakt = {}
            boshqa_items = []   # limitda yo'q qatorlar (haftaliklardan)
            w_items = (WeeklyRequestItem.objects
                       .filter(request__limit=lim, request__status=WeeklyRequest.Status.APPROVED)
                       .select_related("request").prefetch_related("moliyalar__yozdi").order_by("request__week_start", "id"))
            avans_items = []
            for it in w_items:
                if it.kind == "avans":
                    avans_items.append(it); continue
                k = _lj_key(it.name, it.bolim, it.kind)
                d = fakt.setdefault(k, {"qty": Decimal("0"), "sum": Decimal("0")})
                d["qty"] += it.quantity; d["sum"] += it.total
            items = list(lim.items.all().order_by("id"))
            guruhlar = _lj_guruhlar(items, fakt)
            li_map = {li.pk: li for li in items}
            limit_keys = {r["key"] for g in guruhlar for r in g["rows"]}
            # To'lovlar: limit qatoriga yozilganlar + eski haftalik to'lovlar (kalit bo'yicha,
            # kalitning BIRINCHI qatoriga)
            tol_li = {}
            for m in (Moliya.objects.filter(limit_item__limit=lim).select_related("yozdi", "bekor_by", "tahrir_by")
                      .order_by("sana", "id")):
                tol_li.setdefault(m.limit_item_id, []).append(m)
            tol_key = {}
            for it in w_items:
                if it.kind == "avans":
                    continue
                k = _lj_key(it.name, it.bolim, it.kind)
                if k in limit_keys:
                    tol_key.setdefault(k, []).extend(it.moliyalar.all())
                else:
                    boshqa_items.append(it)
            # Ochiq tahrir so'rovlari (pozitsiya bo'yicha)
            sor_li, sor_it = {}, {}
            for sr in (MoliyaTahrirSorov.objects
                       .filter(status__in=[MoliyaTahrirSorov.Status.SOROV, MoliyaTahrirSorov.Status.RUXSAT])
                       .filter(Q(limit_item__limit=lim) | Q(item__request__limit=lim)).select_related("soradi")):
                if sr.limit_item_id:
                    sor_li[sr.limit_item_id] = sr
                else:
                    sor_it[sr.item_id] = sr
            key_korildi = set()
            l_t = l_f = l_b = Decimal("0")

            def _hafta_qator(it):
                """Haftalik (limitda yo'q / avans) qatori — to'lov haftalik qatoriga yoziladi."""
                b_ = it.berildi
                tl_ = list(it.moliyalar.all())
                toliq_ = it.qarz <= 0
                holat = "toliq" if toliq_ else ("qisman" if b_ > 0 else "yoq")
                return {"it": it, "w": it.request, "kind_cls": KCLS.get(it.kind, "mat"),
                        "sorov": sor_it.get(it.pk), "faol_tolov": sum(1 for m in tl_ if not m.bekor),
                        "sorov_url": reverse("moliya_tahrir_sorov", args=["hafta", it.pk]),
                        "kind_disp": KIND_NOMI.get(it.kind, it.kind),
                        "qty_str": _qty(it.quantity), "price_str": _money(it.unit_price),
                        "total_str": _money(it.total), "ber_str": _money(b_),
                        "ost_str": _money(it.total - b_), "toliq": toliq_,
                        "holat": holat, "holat_nom": {"toliq": "To'liq", "qisman": "Qisman", "yoq": "Berilmagan"}[holat],
                        "foiz": min(100, int(b_ / it.total * 100)) if it.total > 0 else 0,
                        "tolovlar": tl_, "tolov_json": json.dumps(_moliya_tolov_json(tl_), ensure_ascii=False),
                        "ber_raw": str(b_), "total_raw": str(it.total), "fs_raw": str(it.total)}

            # Avanslar blok bo'yicha (qatorga bog'langanlar ham o'z blokida), berilgani qoldiqdan ayiriladi
            av_blok, av_row_ber = {}, {}
            for it in avans_items:
                av_blok.setdefault((it.bolim or "").strip(), []).append(it)
                if it.avans_qator_id:
                    av_row_ber[it.avans_qator_id] = av_row_ber.get(it.avans_qator_id, Decimal("0")) + it.berildi
            for g in guruhlar:
                g_t = g_f = g_b = Decimal("0")
                g_av_sor = g_av_ber = Decimal("0")
                g["avanslar"] = [_hafta_qator(it) for it in av_blok.get(g["bolim"], [])]
                for it in av_blok.get(g["bolim"], []):
                    g_av_sor += it.total; g_av_ber += it.berildi
                for r in g["rows"]:
                    li = li_map[r["id"]]
                    total = li.total
                    f_sum = _dec(r["fakt_sum"])
                    tolovlar = list(tol_li.get(li.pk, []))
                    if r["key"] not in key_korildi:
                        key_korildi.add(r["key"])
                        tolovlar += list(tol_key.get(r["key"], []))
                    tolovlar.sort(key=lambda m: (m.sana, m.id))
                    ber = sum((m.summa for m in tolovlar if not m.bekor), Decimal("0"))
                    av_q = av_row_ber.get(li.pk, Decimal("0"))
                    ost = total - ber - av_q
                    toliq_ = total > 0 and ost <= 0
                    holat = "toliq" if toliq_ else ("qisman" if ber > 0 else "yoq")
                    sr = sor_li.get(li.pk)
                    r.update({
                        "sorov": sr, "faol_tolov": sum(1 for m in tolovlar if not m.bekor),
                        "sorov_url": reverse("moliya_tahrir_sorov", args=["limit", li.pk]),
                        "holat": holat, "holat_nom": {"toliq": "To'liq", "qisman": "Qisman", "yoq": "Berilmagan"}[holat],
                        "baj_qarz": _money(f_sum - ber) if f_sum - ber > Decimal("0.5") else "",
                        "tolov_json": json.dumps(_moliya_tolov_json(tolovlar), ensure_ascii=False),
                        "ber_raw": str(ber), "total_raw": str(total), "fs_raw": str(f_sum),
                        "li": li, "kind_cls": KCLS.get(r["kind"], "mat"),
                        "kind_disp": KIND_NOMI.get(r["kind"], r["kind"]),
                        "vol_str": _qty(li.quantity), "price_str": _money(li.unit_price), "total_str": _money(total),
                        "fq_str": _qty(_dec(r["fakt_qty"])), "fs_str": _money(f_sum),
                        "qq_str": _qty(li.quantity - _dec(r["fakt_qty"])), "qs_str": _money(total - f_sum),
                        "ber_str": _money(ber), "ost_str": _money(ost), "ost_manfiy": ost < 0,
                        "toliq": total > 0 and ost <= 0, "tolovlar": tolovlar,
                        "foiz": min(100, int(ber / total * 100)) if total > 0 else 0,
                        "m_izoh": li.moliya_izoh or "",
                        "ber_bajdan_kop": ber > f_sum + Decimal("0.5"),
                        "av_ber_str": _money(av_q) if av_q else "",
                    })
                    g_t += total; g_f += f_sum; g_b += ber
                g_b_all = g_b + g_av_ber          # blokka berilgan jami = qator to'lovlari + avans
                g.update({"t_str": _money(g_t), "f_str": _money(g_f), "b_str": _money(g_b_all),
                          "o_str": _money(g_t - g_b_all), "o_manfiy": g_t - g_b_all < 0, "soni": len(g["rows"]),
                          "foiz": min(100, int(g_b_all / g_t * 100)) if g_t > 0 else 0,
                          "av_sor_str": _money(g_av_sor) if g_av_sor else "", "av_ber_str": _money(g_av_ber) if g_av_sor else ""})
                l_t += g_t; l_f += g_f; l_b += g_b_all
            # Limitda yo'q (haftalikdan kelgan) qatorlar — to'lov haftalik qatoriga (eski usul)
            boshqa, bq_t, bq_b = [], Decimal("0"), Decimal("0")
            for it in boshqa_items:
                boshqa.append(_hafta_qator(it))
                bq_t += it.total; bq_b += it.berildi
            limit_bloklar.append({
                "lim": lim, "guruhlar": guruhlar, "boshqa": boshqa,
                "bq_t_str": _money(bq_t), "bq_b_str": _money(bq_b), "bq_o_str": _money(bq_t - bq_b),
                "t_str": _money(l_t), "f_str": _money(l_f), "b_str": _money(l_b),
                "o_str": _money(l_t - l_b), "o_manfiy": l_t - l_b < 0,
                "foiz": min(100, int(l_b / l_t * 100)) if l_t > 0 else 0,
                "qator_soni": sum(len(g["rows"]) for g in guruhlar),
                "jadval_url": _lj_url(lim),
            })
        # Holat bo'yicha sonlar (filtr chiplari) — barcha limitlar bo'yicha
        _hs = {"hammasi": 0, "yoq": 0, "qisman": 0, "toliq": 0}
        for bl in limit_bloklar:
            for g in bl["guruhlar"]:
                for r in g["rows"]:
                    _hs["hammasi"] += 1; _hs[r["holat"]] += 1
                for b in g.get("avanslar", []):
                    _hs["hammasi"] += 1; _hs[b["holat"]] += 1
            for b in bl["boshqa"]:
                _hs["hammasi"] += 1; _hs[b["holat"]] += 1
        holat_soni = _hs
        sorovlar = []
        for bl in limit_bloklar:
            for g in bl["guruhlar"]:
                for r in g["rows"]:
                    if r.get("sorov"):
                        sorovlar.append({"s": r["sorov"], "nom": r["name"], "bolim": g["bolim"], "lim": bl["lim"]})
            for b in bl["boshqa"]:
                if b.get("sorov"):
                    sorovlar.append({"s": b["sorov"], "nom": b["it"].name, "bolim": b["it"].bolim, "lim": bl["lim"]})

    # ---------- SO'NGGI TO'LOVLAR JURNALI ----------
    jurnal = []
    _jp = [sel_p] if sel_p is not None else vp_all
    for m_ in (Moliya.objects
               .filter(Q(item__request__project__in=_jp) | Q(limit_item__project__in=_jp))
               .select_related("item", "item__request", "item__request__project",
                               "limit_item", "limit_item__project", "limit_item__limit", "yozdi")
               .order_by("-created_at")[:40]):
        q = m_.qator
        if q is None:
            continue
        if m_.limit_item_id:
            p_, lim_, w_ = q.project, q.limit, None
            tol_jami = sum((x.summa for x in q.moliyalar.all() if not x.bekor), Decimal("0"))
        else:
            p_, lim_, w_ = q.request.project, q.request.limit, q.request
            tol_jami = q.berildi
        jurnal.append({
            "m": m_, "q": q, "p": p_, "lim": lim_, "w": w_,
            "summa_str": _money(m_.summa),
            "miqdor_str": _qty(m_.miqdor) if m_.miqdor is not None else "",
            "total_str": _money(q.total), "ber_str": _money(tol_jami),
            "ost_str": _money(q.total - tol_jami), "toliq": q.total - tol_jami <= 0,
            "kind_disp": KIND_NOMI.get(q.kind, q.kind),
            "qty_str": _qty(q.quantity), "price_str": _money(q.unit_price),
            "usul": m_.get_usul_display() if m_.usul else "",
        })
    sel_kpi = next((d for d in obyektlar if sel_p is not None and d["p"].pk == sel_p.pk), None)
    if sel_p is not None and sel_kpi is None:
        # tanlangan obyekt firma filtridan tashqarida — alohida hisoblash
        lim_s = sel_p.budget_total or Decimal("0"); baj = sel_p.sarflangan(); ber = sel_p.berildi()
        qarz = baj - ber if baj > ber else Decimal("0")
        sel_kpi = {"lim_str": _money(lim_s), "baj_str": _money(baj), "ber_str": _money(ber), "ost_str": _money(lim_s - ber),
                   "ost_manfiy": lim_s - ber < 0, "qarz_str": _money(qarz), "qarz": qarz,
                   "foiz": min(100, int(ber / lim_s * 100)) if lim_s > 0 else 0, "toliq": lim_s > 0 and lim_s - ber <= 0,
                   "limit_soni": sel_p.limitlar.count(), "oxirgi": None}
    return render(request, "projects/moliya.html", {
        "obyektlar": obyektlar, "jami": jami, "sel_p": sel_p, "sel_kpi": sel_kpi, "limit_bloklar": limit_bloklar,
        "holat_soni": holat_soni if sel_p is not None else None, "tartib": tartib,
        "is_adm": is_adm, "sorovlar": sorovlar if sel_p is not None else [],
        "amal_ustun": yoza_oladi or is_adm,
        "tolov_soni": sum(1 for _ in jurnal),
        "jurnal": jurnal, "yoza_oladi": yoza_oladi,
        "firmalar": visible_firmas(request.user).order_by("name"),
        "obyekt_ro": vp.order_by("code"),
        "sel_firma": firma_id, "sel_obyekt": proj_id,
        "bugun": timezone.localdate().isoformat(),
    })


def _moliya_tolov_json(tolovlar):
    """Yon panel (JS) uchun to'lov tarixi."""
    from django.utils.timezone import localtime as _lt
    out = []
    for m in tolovlar:
        out.append({"id": m.pk, "sana": f"{m.sana:%d.%m.%Y}", "sana_iso": m.sana.isoformat(),
                    "summa": _money(m.summa), "summa_raw": str(m.summa),
                    "usul": m.get_usul_display() if m.usul else "", "usul_kod": m.usul or "", "izoh": m.izoh or "",
                    "kim": m.yozdi.username if m.yozdi_id else "—",
                    "vaqt": f"{_lt(m.created_at):%d.%m %H:%M}" if m.created_at else "",
                    "eski": bool(m.item_id), "bekor": bool(m.bekor), "bekor_sabab": m.bekor_sabab or "",
                    "asl": _money(m.asl_summa) if m.asl_summa is not None else "",
                    "tahrir": (m.tahrir_by.username if m.tahrir_by_id else "") + (f" · {_lt(m.tahrir_at):%d.%m %H:%M}" if m.tahrir_at else "")})
    return out


def _moliya_avans_ber(lim, bolim=None, li=None):
    """Tasdiqlangan haftaliklardagi AVANS qatorlariga buxgalter bergan jami.
    li — shu qatorga bog'langan avanslar; bolim — blokning barcha avanslari (qatorga bog'langanlar ham)."""
    from .models import Moliya
    qs = Moliya.objects.filter(bekor=False, item__kind="avans", item__request__limit=lim,
                               item__request__status=WeeklyRequest.Status.APPROVED)
    if li is not None:
        qs = qs.filter(item__avans_qator=li)
    elif bolim is not None:
        qs = qs.filter(item__bolim=bolim)
    return qs.aggregate(s=Sum("summa"))["s"] or Decimal("0")


def _moliya_li_berildi(li):
    """Limit qatoriga BERILGAN jami: limit qatori to'lovlari + shu limitdagi tasdiqlangan
    haftaliklarning (eski usul) shu nom+bo'limli qator to'lovlari."""
    from .models import Moliya
    s = Moliya.objects.filter(limit_item=li, bekor=False).aggregate(s=Sum("summa"))["s"] or Decimal("0")
    for m in Moliya.objects.filter(item__request__limit_id=li.limit_id, bekor=False,
                                   item__request__status=WeeklyRequest.Status.APPROVED).select_related("item"):
        if _lj_key(m.item.name, m.item.bolim, m.item.kind) == _lj_key(li.name, li.bolim, li.kind):
            s += m.summa
    return s


@login_required
def moliya_limit_yozish(request, li_id):
    """Buxgalter: UMUMIY LIMIT qatoriga TO'LOV yozadi (jurnal — o'chirilmaydi).
    Chegara: limit qatori summasi − berilgan (ortiqcha to'lov yozilmaydi)."""
    from .models import Moliya, LimitItem
    if not _moliya_yoza_oladi(request.user):
        raise PermissionDenied("To'lovni faqat BUXGALTER yozadi.")
    li = get_object_or_404(LimitItem.objects.select_related("project", "limit"), pk=li_id)
    _firma_yoki_403(request, li.project)
    qayt = _xavfsiz_referer(request, "moliya")
    if request.method != "POST":
        return redirect(qayt)
    summa = _to_dec((request.POST.get("summa") or "").replace(" ", "").replace("\xa0", ""))
    miqdor = _to_dec(request.POST.get("miqdor"))
    izoh = " ".join((request.POST.get("izoh") or "").split())[:300]
    usul = request.POST.get("usul") or ""
    if usul not in ("kassa", "karta", "avans"):
        usul = ""
    try:
        sana = datetime.date.fromisoformat(request.POST.get("sana", ""))
    except ValueError:
        sana = datetime.date.today()
    if summa is None or summa <= 0 or summa > Decimal("1000000000000"):
        messages.error(request, "Berilgan summani kiriting (0 dan katta).")
        return redirect(qayt)
    if miqdor is not None and (miqdor < 0 or miqdor > Decimal("1000000000")):
        miqdor = None
    with transaction.atomic():
        li = LimitItem.objects.select_for_update().select_related("project", "limit").get(pk=li.pk)
        av_q = _moliya_avans_ber(li.limit, li=li)
        ost = li.total - _moliya_li_berildi(li) - av_q
        if summa > ost + Decimal("0.01"):
            messages.error(request,
                f"Summa qolgan ostatkidan katta: ostatki {_money(ost)}"
                + (f" (avans {_money(av_q)} ayirilgan)" if av_q else "")
                + f", siz {_money(summa)} yozdingiz. Ortiqcha to'lov yozilmaydi — avval limitni oshiring.")
            return redirect(qayt)
        # BLOK nazorati: blokka berilgan avans + blok qatorlari to'lovlari ≤ blok limiti
        b0 = (li.bolim or "").strip()
        av_b = _moliya_avans_ber(li.limit, bolim=b0)
        if av_b > 0:
            blok_rows = [x for x in li.limit.items.all() if (x.bolim or "").strip() == b0 and x.kind != "avans"]
            ost_b = (sum((x.total for x in blok_rows), Decimal("0"))
                     - sum((_moliya_li_berildi(x) for x in blok_rows), Decimal("0")) - av_b)
            if summa > ost_b + Decimal("0.01"):
                messages.error(request,
                    f"«{b0 or 'Bo‘limsiz'}» blokiga avans {_money(av_b)} berilgan — blok bo'yicha qolgan ostatki "
                    f"{_money(max(ost_b, Decimal('0')))}, siz {_money(summa)} yozdingiz. Ortiqcha to'lov yozilmaydi.")
                return redirect(qayt)
        Moliya.objects.create(limit_item=li, summa=summa, miqdor=miqdor, izoh=izoh, usul=usul,
                              sana=sana, yozdi=request.user)
    qoldi = li.total - _moliya_li_berildi(li)
    messages.success(request,
        f"«{li.name}» — {_money(summa)} berildi deb yozildi. "
        + ("Qator TO'LIQ moliyalashtirildi ✓" if qoldi <= 0 else f"Qolgan ostatki: {_money(qoldi)}"))
    return redirect(qayt)


def _moliya_qator(tur, pk):
    """Pozitsiya: ('limit', LimitItem.pk) yoki ('hafta', WeeklyRequestItem.pk) → (obj, project, total)."""
    from .models import LimitItem
    if tur == "limit":
        li = get_object_or_404(LimitItem.objects.select_related("project", "limit"), pk=pk)
        return li, li.project, li.total
    it = get_object_or_404(WeeklyRequestItem.objects.select_related("request", "request__project"), pk=pk)
    return it, it.request.project, it.total


def _moliya_adminlarga_xabar(request, matn):
    """Barcha faol adminlarga (superuser) tizim banneri + Telegram."""
    from django.contrib.auth import get_user_model
    n = 0
    for u in get_user_model().objects.filter(is_active=True, is_superuser=True).exclude(pk=request.user.pk):
        _lj_xabar_yubor(matn, u, request.user)
        n += 1
    return n


@login_required
def moliya_tahrir_sorov(request, tur, pk):
    """BUXGALTER: yozilgan to'lovlarni tahrirlash uchun admindan RUXSAT so'raydi —
    har pozitsiya uchun alohida (sabab majburiy). Ochiq so'rov bo'lsa ikkinchisi ochilmaydi."""
    from .models import MoliyaTahrirSorov
    if not _moliya_yoza_oladi(request.user):
        raise PermissionDenied("Tahrir ruxsatini faqat BUXGALTER so'raydi.")
    if tur not in ("limit", "hafta"):
        raise PermissionDenied("Noto'g'ri pozitsiya.")
    obj, p, total = _moliya_qator(tur, pk)
    _firma_yoki_403(request, p)
    qayt = _xavfsiz_referer(request, "moliya")
    if request.method != "POST":
        return redirect(qayt)
    sabab = " ".join((request.POST.get("sabab") or "").split())[:300]
    if not sabab:
        messages.error(request, "Tahrir sababini yozing.")
        return redirect(qayt)
    if not obj.moliyalar.filter(bekor=False).exists():
        messages.error(request, f"«{obj.name}» qatorida to'lov yo'q — tahrirlashga hojat yo'q.")
        return redirect(qayt)
    fk = {"limit_item": obj} if tur == "limit" else {"item": obj}
    if MoliyaTahrirSorov.objects.filter(status__in=["sorov", "ruxsat"], **fk).exists():
        messages.error(request, f"«{obj.name}» uchun ochiq so'rov allaqachon bor — admin javobini kuting.")
        return redirect(qayt)
    sr = MoliyaTahrirSorov.objects.create(soradi=request.user, sabab=sabab, **fk)
    link = request.build_absolute_uri(reverse("moliya") + f"?obyekt={p.pk}")
    n = _moliya_adminlarga_xabar(request, f"💳 Moliya: «{obj.name}» ({p.code}) to'lovlarini tahrirlashga ruxsat "
                                          f"so'raldi. Sabab: {sabab}. So'radi: {request.user.username}.\n{link}")
    messages.success(request, f"«{obj.name}» — tahrir ruxsati so'raldi (admin{'larga xabar ketdi' if n else 'ga'}). "
                              "Ruxsat berilgach qatorda «Tahrirlash» tugmasi chiqadi.")
    return redirect(qayt)


@login_required
def moliya_tahrir_javob(request, pk):
    """ADMIN: tahrir so'roviga javob — ruxsat / rad (har so'rov alohida)."""
    from django.utils import timezone
    from .models import MoliyaTahrirSorov
    if not is_admin(request.user):
        raise PermissionDenied("Tahrir ruxsatini faqat ADMIN beradi.")
    sr = get_object_or_404(MoliyaTahrirSorov.objects.select_related("soradi", "limit_item__project", "item__request__project"), pk=pk)
    p = sr.project
    _firma_yoki_403(request, p)
    qayt = _xavfsiz_referer(request, "moliya")
    if request.method != "POST":
        return redirect(qayt)
    amal = request.POST.get("amal")
    izoh = " ".join((request.POST.get("izoh") or "").split())[:300]
    if sr.status != MoliyaTahrirSorov.Status.SOROV:
        messages.error(request, "Bu so'rovga allaqachon javob berilgan.")
        return redirect(qayt)
    if amal not in ("ruxsat", "rad"):
        messages.error(request, "Amal noto'g'ri.")
        return redirect(qayt)
    sr.status = MoliyaTahrirSorov.Status.RUXSAT if amal == "ruxsat" else MoliyaTahrirSorov.Status.RAD
    sr.javob_by, sr.javob_at, sr.javob_izoh = request.user, timezone.now(), izoh
    sr.save(update_fields=["status", "javob_by", "javob_at", "javob_izoh"])
    nom = sr.qator.name
    if sr.soradi_id and sr.soradi_id != request.user.pk:
        link = request.build_absolute_uri(reverse("moliya") + f"?obyekt={p.pk}")
        _lj_xabar_yubor((f"✅ Admin «{nom}» ({p.code}) to'lovlarini tahrirlashga RUXSAT berdi — bir marta tahrirlang."
                         if amal == "ruxsat" else f"⛔ Admin «{nom}» ({p.code}) tahrir so'rovini RAD etdi.")
                        + (f" Izoh: {izoh}." if izoh else "") + f"\n{link}", sr.soradi, request.user)
    messages.success(request, f"«{nom}» — " + ("tahrirga ruxsat berildi (buxgalterga xabar ketdi)." if amal == "ruxsat" else "so'rov rad etildi."))
    return redirect(qayt)


@login_required
def moliya_tahrir_saqla(request, pk):
    """BUXGALTER (ruxsat bilan, BIR MARTA): pozitsiya to'lovlarini tahrirlaydi —
    summa/sana/usul/izoh, xato to'lovni BEKOR qiladi (o'chirilmaydi). Faol to'lovlar
    yig'indisi qator summasidan oshmasligi kerak. So'ng ruxsat yopiladi."""
    from django.utils import timezone
    from .models import Moliya, MoliyaTahrirSorov
    if not _moliya_yoza_oladi(request.user):
        raise PermissionDenied("To'lovni faqat BUXGALTER tahrirlaydi.")
    sr = get_object_or_404(MoliyaTahrirSorov.objects.select_related("limit_item__project", "item__request__project"), pk=pk)
    p = sr.project
    _firma_yoki_403(request, p)
    qayt = _xavfsiz_referer(request, "moliya")
    if request.method != "POST":
        return redirect(qayt)
    if sr.status != MoliyaTahrirSorov.Status.RUXSAT:
        messages.error(request, "Bu pozitsiya uchun admin ruxsati yo'q (yoki allaqachon ishlatilgan).")
        return redirect(qayt)
    obj = sr.qator
    total = obj.total
    with transaction.atomic():
        sr = MoliyaTahrirSorov.objects.select_for_update().get(pk=sr.pk)
        if sr.status != MoliyaTahrirSorov.Status.RUXSAT:
            messages.error(request, "Ruxsat allaqachon ishlatilgan.")
            return redirect(qayt)
        tolovlar = list(Moliya.objects.select_for_update().filter(bekor=False, **({"limit_item": obj} if sr.limit_item_id else {"item": obj})))
        yangi, jami, ozg = [], Decimal("0"), 0
        for m in tolovlar:
            pre = f"_{m.pk}"
            if request.POST.get("bekor" + pre):
                sab = " ".join((request.POST.get("bekor_sabab" + pre) or "").split())[:300]
                yangi.append((m, None, sab)); ozg += 1
                continue
            summa = _to_dec((request.POST.get("summa" + pre) or "").replace(" ", "").replace("\xa0", ""))
            if summa is None or summa <= 0 or summa > Decimal("1000000000000"):
                messages.error(request, f"«{obj.name}»: {m.sana:%d.%m.%Y} to'lovi summasi noto'g'ri.")
                return redirect(qayt)
            try:
                sana = datetime.date.fromisoformat(request.POST.get("sana" + pre, ""))
            except ValueError:
                sana = m.sana
            usul = request.POST.get("usul" + pre) or ""
            if usul not in ("kassa", "karta", "avans"):
                usul = ""
            izoh = " ".join((request.POST.get("izoh" + pre) or "").split())[:300]
            jami += summa
            yangi.append((m, (summa, sana, usul, izoh), ""))
        if jami > total + Decimal("0.01"):
            messages.error(request, f"Faol to'lovlar yig'indisi ({_money(jami)}) qator summasidan ({_money(total)}) oshib ketdi — saqlanmadi.")
            return redirect(qayt)
        now = timezone.now()
        for m, qiym, sab in yangi:
            if qiym is None:
                m.bekor, m.bekor_sabab, m.bekor_by, m.bekor_at = True, sab or "Buxgalter bekor qildi (admin ruxsati bilan)", request.user, now
                m.save(update_fields=["bekor", "bekor_sabab", "bekor_by", "bekor_at"])
                continue
            summa, sana, usul, izoh = qiym
            if (summa, sana, usul, izoh) == (m.summa, m.sana, m.usul or "", m.izoh or ""):
                continue
            if summa != m.summa and m.asl_summa is None:
                m.asl_summa = m.summa
            m.summa, m.sana, m.usul, m.izoh = summa, sana, usul, izoh
            m.tahrir_by, m.tahrir_at = request.user, now
            m.save(update_fields=["summa", "sana", "usul", "izoh", "asl_summa", "tahrir_by", "tahrir_at"])
            ozg += 1
        sr.status, sr.bajarildi_at = MoliyaTahrirSorov.Status.BAJARILDI, now
        sr.save(update_fields=["status", "bajarildi_at"])
    messages.success(request, f"«{obj.name}» — to'lovlar tahrirlandi ({ozg} ta o'zgarish). Berilgan: {_money(jami)}. Ruxsat yopildi.")
    return redirect(qayt)


@login_required
def moliya_izoh(request, li_id):
    """Buxgalter: moliyalashtirish jadvalidagi «Izoh» ustuni (limit qatori bo'yicha)."""
    from .models import LimitItem
    if not _moliya_yoza_oladi(request.user):
        raise PermissionDenied("Izohni faqat BUXGALTER yozadi.")
    li = get_object_or_404(LimitItem.objects.select_related("project"), pk=li_id)
    _firma_yoki_403(request, li.project)
    qayt = _xavfsiz_referer(request, "moliya")
    if request.method == "POST":
        li.moliya_izoh = " ".join((request.POST.get("izoh") or "").split())[:300]
        li.save(update_fields=["moliya_izoh"])
        messages.success(request, f"«{li.name}» — izoh saqlandi." if li.moliya_izoh else f"«{li.name}» — izoh o'chirildi.")
    return redirect(qayt)


@login_required
def moliya_yozish(request, item_id):
    """Buxgalter/admin: haftalik qatoriga TO'LOV yozadi (jurnal — o'chirilmaydi)."""
    from .models import Moliya
    if not _moliya_yoza_oladi(request.user):
        raise PermissionDenied("To'lovni faqat BUXGALTER yozadi.")
    it = get_object_or_404(
        WeeklyRequestItem.objects.select_related("request", "request__project"), pk=item_id)
    _firma_yoki_403(request, it.request.project)
    if request.method != "POST":
        return redirect("moliya")
    if it.request.status != WeeklyRequest.Status.APPROVED:
        messages.error(request, "Faqat TASDIQLANGAN haftalik qatoriga to'lov yoziladi.")
        return redirect("moliya")
    summa = _to_dec((request.POST.get("summa") or "").replace(" ", "").replace("\xa0", ""))
    miqdor = _to_dec(request.POST.get("miqdor"))
    izoh = " ".join((request.POST.get("izoh") or "").split())[:300]
    usul = request.POST.get("usul") or ""
    if usul not in ("kassa", "karta", "avans"):
        usul = ""
    try:
        sana = datetime.date.fromisoformat(request.POST.get("sana", ""))
    except ValueError:
        sana = datetime.date.today()
    if summa is None or summa <= 0:
        messages.error(request, "Berilgan summani kiriting (0 dan katta).")
        return redirect(_xavfsiz_referer(request, "moliya"))
    if miqdor is not None and miqdor < 0:
        miqdor = None
    # Tekshiruv + yozish BITTA tranzaksiyada, qator qulflanadi — ikki marta
    # bosilganda (yoki ikki oynadan) qarzdan ORTIQCHA to'lov yozilib qolmasin
    with transaction.atomic():
        it = (WeeklyRequestItem.objects.select_for_update()
              .select_related("request").get(pk=it.pk))
        if it.request.status != WeeklyRequest.Status.APPROVED:
            messages.error(request, "Faqat TASDIQLANGAN haftalik qatoriga to'lov yoziladi.")
            return redirect(_xavfsiz_referer(request, "moliya"))
        qarz = it.qarz
        if summa > qarz + Decimal("0.01"):
            messages.error(request,
                f"Summa qarzdan katta: qarz {_money(qarz)}, siz {_money(summa)} yozdingiz. "
                "Ortiqcha to'lov yozilmaydi.")
            return redirect(_xavfsiz_referer(request, "moliya"))
        Moliya.objects.create(item=it, summa=summa, miqdor=miqdor, izoh=izoh, usul=usul,
                              sana=sana, yozdi=request.user)
    qoldi = it.qarz
    messages.success(request,
        f"«{it.name}» — {_money(summa)} berildi deb yozildi. "
        + ("Qator TO'LIQ moliyalashtirildi ✓" if qoldi <= 0 else f"Qoldi: {_money(qoldi)}"))
    return redirect(_xavfsiz_referer(request, "moliya"))


@login_required
def xabar_yuborish(request):
    """ADMIN xodim(lar)ga xabar yuboradi. Xabar xodim oynasi tepasida ko'rinadi
    («O'qidim» bosguncha) + Telegram bog'langan bo'lsa botga ham ketadi."""
    from django.contrib.auth import get_user_model
    from .models import Xabar, XabarOqildi
    if not is_admin(request.user):
        raise PermissionDenied("Xabarni faqat admin yuboradi.")
    U = get_user_model()
    xodimlar = (U.objects.filter(is_active=True).exclude(pk=request.user.pk)
                .select_related("profile").order_by("username"))
    if request.method == "POST":
        matn = " ".join((request.POST.get("matn") or "").split())[:2000]
        muhimlik = request.POST.get("muhimlik") or "oddiy"
        if muhimlik not in ("oddiy", "muhim", "shoshilinch"):
            muhimlik = "oddiy"
        hammaga = bool(request.POST.get("hammaga"))
        ids = request.POST.getlist("kimga")
        if not matn:
            messages.error(request, "Xabar matnini yozing.")
            return redirect("xabar_yuborish")
        if not hammaga and not ids:
            messages.error(request, "Kimga yuborishni tanlang (yoki «Hammaga»).")
            return redirect("xabar_yuborish")
        x = Xabar.objects.create(matn=matn, muhimlik=muhimlik,
                                 yubordi=request.user, hammaga=hammaga)
        if hammaga:
            oluvchilar = list(xodimlar)
        else:
            oluvchilar = list(xodimlar.filter(pk__in=ids))
            x.kimga.set(oluvchilar)
        # Telegram: FAQAT o'sha xodimning o'z botiga (shaxsiy chat) — admin
        # arxiv chatiga emas. Bot bog'lanmaganlar ro'yxati adminga ko'rsatiladi.
        tg_soni = 0
        bot_yoq = []
        try:
            from django.utils import timezone as _tz
            from .auth2fa import tg_send_fon as tg_send
            belgi = {"oddiy": "📩", "muhim": "❗", "shoshilinch": "🚨"}[muhimlik]
            muh_nom = {"oddiy": "Oddiy", "muhim": "MUHIM", "shoshilinch": "SHOSHILINCH"}[muhimlik]
            vaqt = _tz.localtime().strftime("%d.%m.%Y %H:%M")
            for u in oluvchilar:
                prof = getattr(u, "profile", None)
                chat = (getattr(prof, "telegram_chat_id", "") or "").strip() if prof else ""
                if not chat:
                    bot_yoq.append(u.username)
                    continue
                if tg_send(chat, f"{belgi} Admin xabari — {muh_nom}\n"
                                 f"Yubordi: {request.user.username} · {vaqt}\n\n{matn}\n\n"
                                 f"Tizimga kirib «O'qidim» tugmasini bosing."):
                    tg_soni += 1
        except Exception:
            pass
        messages.success(request,
            f"Xabar yuborildi: {len(oluvchilar)} ta xodimga"
            + (f" (Telegram botiga ham: {tg_soni})" if tg_soni else "") + ".")
        if bot_yoq:
            messages.warning(request,
                "Bot bog'lanmagan (faqat saytda ko'radi): " + ", ".join(bot_yoq[:10])
                + (" ..." if len(bot_yoq) > 10 else ""))
        return redirect("xabar_yuborish")
    # GET — forma + yuborilgan xabarlar tarixi (kim o'qidi)
    tarix = []
    for x in Xabar.objects.select_related("yubordi").prefetch_related(
            "kimga", "oqilganlar__user").order_by("-created_at")[:30]:
        if x.hammaga:
            oluvchi_soni = xodimlar.count()
        else:
            oluvchi_soni = x.kimga.count()
        oqigan = [o.user.username for o in x.oqilganlar.all()]
        oqigan_batafsil = [
            {"kim": o.user.username, "qachon": o.oqilgan_at}
            for o in sorted(x.oqilganlar.all(), key=lambda o: o.oqilgan_at)
        ]
        if x.hammaga:
            oluvchi_nomlar = [u.username for u in xodimlar]
        else:
            oluvchi_nomlar = [u.username for u in x.kimga.all()]
        oqimagan = [n for n in oluvchi_nomlar if n not in oqigan]
        tarix.append({"obj": x, "oluvchi_soni": oluvchi_soni,
                      "oqigan": oqigan, "oqigan_soni": len(oqigan),
                      "oqigan_batafsil": oqigan_batafsil, "oqimagan": oqimagan,
                      "kimga": ("Hammaga" if x.hammaga else
                                ", ".join(u.username for u in x.kimga.all()))})
    return render(request, "projects/xabar_yuborish.html", {
        "xodimlar": xodimlar, "tarix": tarix,
    })


@login_required
def xabar_oqidim(request, pk):
    """Xodim xabarni o'qiganini belgilaydi — banner yo'qoladi."""
    from django.db.models import Q
    from .models import Xabar, XabarOqildi
    if request.method == "POST":
        # Faqat O'ZIGA yuborilgan (yoki hammaga) xabarni belgilay oladi
        x = get_object_or_404(Xabar.objects.filter(Q(hammaga=True) | Q(kimga=request.user)),
                              pk=pk)
        XabarOqildi.objects.get_or_create(xabar=x, user=request.user)
    return redirect(_xavfsiz_referer(request, "dashboard"))


@login_required
def weekly_export(request, pk):
    """Bitta haftalik so'rovni ALOHIDA Excel qilib yuklab olish."""
    w = get_object_or_404(
        WeeklyRequest.objects.select_related(
            "project", "created_by", "director_by", "approved_by"), pk=pk)
    p = _firma_yoki_403(request, w.project)

    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from django.utils.timezone import localtime as _lt

    KIND = dict(KIND_NOMI)
    STATUS = {"draft": "Qoralama", "snab": "Snabjeniye ko'rigida", "pto2": "PTO xulosasida",
              "dir": "Direktor tasdig'ida", "prov": "Proverchik tekshiruvida",
              "submitted": "Admin tasdig'ida", "approved": "Tasdiqlangan"}

    hdr_font = Font(bold=True, color="FFFFFF", size=11)
    hdr_fill = PatternFill("solid", fgColor="213145")
    tot_font = Font(bold=True, size=11)
    tot_fill = PatternFill("solid", fgColor="EFF4FF")
    thin = Side(style="thin", color="E2E8F0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    money = '#,##0'
    right = Alignment(horizontal="right")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Haftalik so'rov"
    ws["A1"] = f"{p.code} — {p.name}"
    ws["A1"].font = Font(bold=True, size=14, color="0B1C30")
    davri = f"Haftalik so'rov: {w.week_start:%d.%m.%Y} — {w.week_end:%d.%m.%Y}"
    if w.number:
        davri += f" · {w.number}"
    ws["A2"] = davri + f" · {STATUS.get(w.status, w.status)}"
    ws["A2"].font = Font(size=10, color="64748B")
    imzo = []
    if w.created_by_id:
        imzo.append(f"Kiritdi: {w.created_by.username} · {_lt(w.created_at):%d.%m.%Y %H:%M}")
    if w.director_by_id:
        imzo.append(f"Direktor: {w.director_by.username}"
                    + (f" · {_lt(w.director_at):%d.%m.%Y %H:%M}" if w.director_at else ""))
    if w.approved_by_id:
        imzo.append(f"Admin: {w.approved_by.username}"
                    + (f" · {_lt(w.approved_at):%d.%m.%Y %H:%M}" if w.approved_at else ""))
    if w.edited_by_id:
        imzo.append(f"Oxirgi tahrir: {w.edited_by.username}"
                    + (f" · {_lt(w.edited_at):%d.%m.%Y %H:%M}" if w.edited_at else ""))
    ws["A3"] = " | ".join(imzo) if imzo else ""
    ws["A3"].font = Font(size=10, color="64748B")
    ws.append([])
    hrow = 5
    # Moliya ustunlari (Berildi/Qoldi) — prorabga KO'RSATILMAYDI (moliya sirlari)
    moliya_kora = moliya_kora_oladi(request.user)
    sarlavha = ["Turi", "Nomi", "Bo'lim", "Izoh", "Birlik", "Miqdor", "Narxi", "Summa",
                "Kiritilgan sana"]
    if moliya_kora:
        sarlavha += ["Berildi (fakt)", "Qoldi (qarz)"]
    ws.append(sarlavha)
    for c in ws[hrow]:
        c.font = hdr_font
        c.fill = hdr_fill
        c.border = border
        c.alignment = Alignment(horizontal="center", vertical="center")

    for it in w.items.prefetch_related("moliyalar"):
        qator = [
            KIND.get(it.kind, it.kind), it.name, it.bolim or "", it.note or "", it.unit or "",
            float(it.quantity), float(it.unit_price), None,
            _lt(it.created_at).strftime("%d.%m.%Y %H:%M") if it.created_at else "",
        ]
        if moliya_kora:
            qator += [float(it.berildi), None]
        ws.append(qator)
        # Summa = Miqdor x Narxi — jonli formula; Qoldi = Summa − Berildi
        rr_ = ws.max_row
        ws.cell(rr_, 8).value = f"=F{rr_}*G{rr_}"
        if moliya_kora:
            ws.cell(rr_, 11).value = f"=MAX(0,H{rr_}-J{rr_})"
    oxirgi_q = ws.max_row
    pul_ustunlar = (7, 8, 10, 11) if moliya_kora else (7, 8)
    for r in range(hrow + 1, ws.max_row + 1):
        for col in pul_ustunlar:
            ws.cell(r, col).number_format = money
            ws.cell(r, col).alignment = right
        ws.cell(r, 6).number_format = '#,##0.###'   # miqdor kasrli bo'lishi mumkin
        ws.cell(r, 6).alignment = right
        for c in ws[r]:
            c.border = border
    ws.append([])
    tot_birinchi = None
    for k in KINDS:
        rr = ws.max_row + 1
        if tot_birinchi is None:
            tot_birinchi = rr
        ws.cell(rr, 7, KIND[k] + " jami:").font = tot_font
        c = ws.cell(rr, 8)
        if oxirgi_q > hrow:
            c.value = f'=SUMIF($A${hrow + 1}:$A${oxirgi_q},"{KIND[k]}",$H${hrow + 1}:$H${oxirgi_q})'
        else:
            c.value = 0
        c.number_format = money
        c.font = tot_font
        c.fill = tot_fill
    rr = ws.max_row + 1
    ws.cell(rr, 7, "JAMI:").font = Font(bold=True, size=12)
    c = ws.cell(rr, 8)
    c.value = f"=SUM(H{tot_birinchi}:H{rr - 1})"
    c.number_format = money
    c.font = Font(bold=True, size=12, color="2563EB")
    c.fill = tot_fill
    ws.freeze_panes = "A6"
    for i, kenglik in enumerate([16, 32, 18, 28, 10, 12, 14, 16, 17, 15, 15], start=1):
        ws.column_dimensions[get_column_letter(i)].width = kenglik

    buf = io.BytesIO()
    xl_saqla(wb, buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = ('attachment; filename="haftalik_%s_%s.xlsx"'
                                   % (p.code, w.week_start.strftime("%Y%m%d")))
    return resp


# ===================== PRORAB -> PTO material so'rovi =====================

@login_required
def material_sorov(request):
    """Material so'rovlari ro'yxati.
    Prorab — o'zi yuborgan so'rovlar. PTO — o'z obyektlariga kelgan so'rovlar."""
    from .models import MaterialRequest
    vp = visible_projects(request.user)
    reqs = (MaterialRequest.objects.filter(project__in=vp)
            .select_related("project", "created_by", "decided_by")
            .prefetch_related("items"))
    from .roles import is_prov as _is_prov_ms
    prorab = is_prorab(request.user)
    pto = is_pto(request.user)
    if prorab:
        # Prorab faqat O'ZI yuborgan so'rovlarni ko'radi
        reqs = reqs.filter(created_by=request.user)
    STATUS_CLS = {"pending": "warn", "accepted": "ok", "rejected": "bad"}
    rows = []
    for r in reqs:
        rows.append({
            "obj": r,
            "status_disp": r.get_status_display(),
            "status_cls": STATUS_CLS.get(r.status, ""),
            "soni": r.items.count(),
            "is_pending": r.status == MaterialRequest.Status.PENDING,
        })
    return render(request, "projects/material_sorov.html", {
        "rows": rows,
        "is_prorab": prorab,
        "is_pto": pto,
        "is_prov": _is_prov_ms(request.user),
        "kutayotgan": sum(1 for x in rows if x["is_pending"]),
    })


@login_required
def material_sorov_add(request):
    """Prorab yangi material so'rovini yaratadi va PTOga yuboradi."""
    from .models import MaterialRequest, MaterialRequestItem
    if not (is_prorab(request.user) or request.user.is_superuser):
        raise PermissionDenied("Prorab so'rovini faqat prorab yuboradi.")
    vp = visible_projects(request.user).order_by("code")
    if request.method == "POST":
        pid = request.POST.get("project") or ""
        p = vp.filter(pk=pid).first()
        if not p:
            messages.error(request, "Obyekt tanlang (faqat sizga biriktirilgan).")
            return redirect("material_sorov_add")
        names = request.POST.getlist("name")
        units = request.POST.getlist("unit")
        qtys = request.POST.getlist("quantity")
        notes = request.POST.getlist("note")
        kinds = request.POST.getlist("kind")
        prices = request.POST.getlist("unit_price")
        valid_kind = set(KINDS_ALL)
        satrlar = []
        for i in range(len(names)):
            nom = (names[i] or "").strip()
            if not nom:
                continue
            q = _to_dec(qtys[i] if i < len(qtys) else None)
            if q is None or q <= 0:
                continue
            narx = _to_dec(prices[i] if i < len(prices) else None) or Decimal("0")
            if narx < 0:
                narx = Decimal("0")
            satrlar.append(MaterialRequestItem(
                kind=(kinds[i] if i < len(kinds) and kinds[i] in valid_kind else "material"),
                name=nom, unit=(units[i] if i < len(units) else "").strip()[:32],
                quantity=q, unit_price=narx,
                note=(notes[i] if i < len(notes) else "").strip()[:500],
            ))
        if not satrlar:
            messages.error(request, "Kamida bitta material qatori kiriting.")
            return redirect("material_sorov_add")
        req = MaterialRequest.objects.create(
            project=p, created_by=request.user,
            note=(request.POST.get("note_umumiy") or "").strip()[:500],
        )
        for it in satrlar:
            it.request = req
        MaterialRequestItem.objects.bulk_create(satrlar)
        messages.success(request, f"Prorab so'rovi PTOga yuborildi ({len(satrlar)} qator).")
        return redirect("material_sorov")
    return render(request, "projects/material_sorov_add.html", {"obyektlar": vp})


@login_required
def material_sorov_korish(request, pk):
    """So'rovni ko'rish. PTO tahrirlab qabul/rad qilishi mumkin."""
    from .models import MaterialRequest
    req = get_object_or_404(
        MaterialRequest.objects.select_related("project", "created_by", "decided_by"), pk=pk)
    _firma_yoki_403(request, req.project)
    # Prorab faqat O'ZI yaratgan so'rovni ochadi (ro'yxatdagi filtr bilan bir xil)
    if is_prorab(request.user) and req.created_by_id != request.user.id:
        raise PermissionDenied("Bu so'rov sizniki emas.")
    pto = is_pto(request.user) or request.user.is_superuser
    items = list(req.items.all())
    jami = Decimal("0")
    for it in items:
        it.price_str = _money(it.unit_price)
        it.total_str = _money(it.total)
        jami += it.total
    pending = req.status == MaterialRequest.Status.PENDING
    return render(request, "projects/material_sorov_korish.html", {
        "req": req,
        "items": items,
        "jami_str": _money(jami),
        "status_disp": req.get_status_display(),
        # PTO (va admin) so'rovni ISTALGAN holatda tahrirlaydi: qator qo'shadi/o'chiradi,
        # hal qilinganini qayta ochadi; qaror tugmalari — faqat kutilayotganda
        "can_edit": pto,
        "can_decide": pto and pending,
        "is_pending": pending,
    })


@login_required
def material_sorov_action(request, pk):
    """PTO material so'rovini tahrirlab QABUL yoki RAD qiladi."""
    from django.utils import timezone

    from .models import MaterialRequest
    req = get_object_or_404(MaterialRequest.objects.select_related("project"), pk=pk)
    _firma_yoki_403(request, req.project)
    if not (is_pto(request.user) or request.user.is_superuser):
        raise PermissionDenied("So'rovni faqat PTO qabul/rad qiladi.")
    if request.method != "POST":
        return redirect("material_sorov_korish", pk=pk)
    action = request.POST.get("action")
    S = MaterialRequest.Status
    if action in ("accept", "reject") and req.status != S.PENDING:
        messages.error(request, "Bu so'rov allaqachon hal qilingan — avval «Qayta ochish»ni bosing.")
        return redirect("material_sorov_korish", pk=pk)
    if action == "reopen":
        # Hal qilingan so'rov yana PTO ko'rib chiqishiga qaytadi (tahrirlab qayta qaror)
        req.status = S.PENDING
        req.decided_by = None
        req.decided_at = None
        req.reject_note = ""
        req.save(update_fields=["status", "decided_by", "decided_at", "reject_note"])
        messages.info(request, "So'rov qayta ochildi — tahrirlab qabul yoki rad qilishingiz mumkin.")
        return redirect("material_sorov_korish", pk=pk)

    # PTO tahriri: qatorlarni yangilash / o'chirish / yangi qator (istalgan holatda)
    if action in ("accept", "save"):
        from .models import MaterialRequestItem
        valid_kind = set(KINDS_ALL)
        ochir = set(request.POST.getlist("del"))
        for it in req.items.all():
            if str(it.id) in ochir:
                if req.items.count() <= 1:
                    messages.error(request, "Oxirgi qatorni o'chirib bo'lmaydi — o'rniga so'rovni rad eting.")
                else:
                    it.delete()
                continue
            q = _to_dec(request.POST.get(f"qty_{it.id}"))
            nm = (request.POST.get(f"name_{it.id}") or "").strip()
            un = (request.POST.get(f"unit_{it.id}") or "").strip()[:32]
            kd = (request.POST.get(f"kind_{it.id}") or "").strip()
            pr = _to_dec(request.POST.get(f"price_{it.id}"))
            changed = False
            if q is not None and q > 0 and q != it.quantity:
                it.quantity = q; changed = True
            if nm and nm != it.name:
                it.name = nm; changed = True
            if un != it.unit:
                it.unit = un; changed = True
            if kd in valid_kind and kd != it.kind:
                it.kind = kd; changed = True
            if pr is not None and pr >= 0 and pr != it.unit_price:
                it.unit_price = pr; changed = True
            iz = (request.POST.get(f"note_{it.id}") or "").strip()[:500]
            if iz != it.note:
                it.note = iz; changed = True
            if changed:
                it.save(update_fields=["quantity", "name", "unit", "kind", "unit_price", "note"])
        # Yangi qatorlar (PTO qo'shgan)
        names = request.POST.getlist("new_name")
        yangi = []
        for i, nom in enumerate(names):
            nom = (nom or "").strip()
            q = _to_dec(request.POST.getlist("new_quantity")[i] if i < len(request.POST.getlist("new_quantity")) else None)
            if not nom or q is None or q <= 0:
                continue
            def _g(k):
                lst = request.POST.getlist(k)
                return lst[i] if i < len(lst) else ""
            narx = _to_dec(_g("new_unit_price")) or Decimal("0")
            kd = _g("new_kind")
            yangi.append(MaterialRequestItem(
                request=req, kind=(kd if kd in valid_kind else "material"), name=nom[:255],
                unit=_g("new_unit").strip()[:32], quantity=q, unit_price=max(narx, Decimal("0")),
                note=_g("new_note").strip()[:500]))
        if yangi:
            MaterialRequestItem.objects.bulk_create(yangi)

    if action == "accept":
        req.status = S.ACCEPTED
        req.decided_by = request.user
        req.decided_at = timezone.now()
        req.save(update_fields=["status", "decided_by", "decided_at"])
        messages.success(request, "So'rov qabul qilindi (ro'yxatga saqlandi).")
    elif action == "reject":
        req.status = S.REJECTED
        req.decided_by = request.user
        req.decided_at = timezone.now()
        req.reject_note = (request.POST.get("reject_note") or "").strip()[:500]
        req.save(update_fields=["status", "decided_by", "decided_at", "reject_note"])
        messages.info(request, "So'rov rad etildi.")
    elif action == "save":
        messages.success(request, "O'zgarishlar saqlandi.")
    else:
        messages.error(request, "Noma'lum amal.")
    return redirect("material_sorov_korish", pk=pk)


# ================== LIMIT JADVALI (Sirdaryo ko'rinishi) ==================

def _hafta_qatorlarini_yangila(w, yangi, ws_, we_, user):
    """Yopiq haftaning qatorlarini jadvaldagi ro'yxat bilan O'RNIDA yangilaydi.
    Bir xil nom+bo'lim qatorlar tartib bo'yicha juftlanadi; to'lov (Moliya) yozilgan
    qator o'chirilmaydi va to'langandan kam qilinmaydi. Xato matni yoki None."""
    from collections import defaultdict, deque
    from django.utils import timezone as _tz
    mavjud = defaultdict(deque)
    for it in w.items.all().order_by("id"):
        mavjud[_lj_key(it.name, it.bolim, it.kind)].append(it)
    reja_yangila, reja_yarat = [], []
    for y in yangi:
        navbat = mavjud.get(_lj_key(y.name, y.bolim, y.kind))
        if navbat:
            it = navbat.popleft()
            yangi_total = (y.quantity * y.unit_price).quantize(Decimal("0.01"))
            if yangi_total < it.berildi:
                return (f"«{it.name}» qatoriga {_money(it.berildi)} to'lov yozilgan — "
                        "summani to'lovdan kamaytirib bo'lmaydi.")
            reja_yangila.append((it, y))
        else:
            reja_yarat.append(y)
    ochiriladi = [it for nav in mavjud.values() for it in nav]
    for it in ochiriladi:
        if it.moliyalar.filter(bekor=False).exists():
            return (f"«{it.name}» qatoriga to'lov yozilgan — uni o'chirib bo'lmaydi. "
                    "Avval buxgalter bilan hal qiling.")
    with transaction.atomic():
        for it, y in reja_yangila:
            it.kind, it.unit = y.kind, y.unit
            it.quantity, it.unit_price, it.note = y.quantity, y.unit_price, y.note
            it.avans_qator = y.avans_qator
            it.save(update_fields=["kind", "unit", "quantity", "unit_price", "note", "avans_qator"])
        for it in ochiriladi:
            it.delete()
        for y in reja_yarat:
            y.request = w
        if reja_yarat:
            WeeklyRequestItem.objects.bulk_create(reja_yarat)
        w.week_start, w.week_end = ws_, we_
        w.edited_by, w.edited_at = user, _tz.now()
        w.tahrir_ruxsat = False          # ruxsat bir martalik
        w.save(update_fields=["week_start", "week_end", "edited_by", "edited_at", "tahrir_ruxsat"])
    return None


def _qfmt(v):
    """Excel miqdor formati: butun son bo'lsa '#,##0' (aks holda Excel «1,» deb ko'rsatadi), kasr — 3 xonagacha."""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return '#,##0.###'
    return '#,##0' if abs(v - round(v)) < 1e-9 else '#,##0.###'


def _avans_nom(bolim, masul, qator):
    """Avans qatori nomi: qatorga bog'langan — «Аванс · <qator nomi>», blokka — «Аванс · <mas'ul/bo'lim>»."""
    if qator is not None:
        return ("Аванс · " + (qator.name or "").strip())[:255]
    return ("Аванс · " + ((masul or "").strip() or (bolim or "").strip() or "блок"))[:255]


def _avans_yigindi(haftalar, otkaz=None):
    """Yopiq haftalardagi avanslar: {"blok": {bolim: sum}, "qator": {li_id: sum}} (Decimal).
    otkaz(w) -> True bo'lsa hafta hisobga olinmaydi (qoralama, rad etilgan, ruxsatdagi)."""
    out = {"blok": {}, "qator": {}}
    for w in haftalar:
        if otkaz and otkaz(w):
            continue
        for it in w.items.all():
            if it.kind != "avans":
                continue
            if it.avans_qator_id:
                out["qator"][it.avans_qator_id] = out["qator"].get(it.avans_qator_id, Decimal("0")) + it.total
            else:
                b = (it.bolim or "").strip()
                out["blok"][b] = out["blok"].get(b, Decimal("0")) + it.total
    return out


def _lj_key(name, bolim, kind=""):
    """Qator kaliti: nom + bo'lim + TUR. Bir xil nom har xil turda (material / ish haqi /
    mashina / ko'zda tutilmagan) — ALOHIDA qatorlar (foydalanuvchi qarori, 2026-10-21)."""
    return (name or "").strip().lower() + "|" + (bolim or "").strip().lower() + "|" + (kind or "").strip().lower()


# ---- БЛОКЧАЛАР (2026-11-17, foydalanuvchi talabi: «блоклар ичида яна блокчалар бўлиши керак, майда ва
# катта блокчалардаги маҳсулотларни битта деб ҳисобламасин»). Blokcha — bo'lim nomining davomi:
# «1-блок › Майда». Qator kaliti bo'limni o'z ichiga olgani uchun blokchalardagi bir xil nomli
# mahsulotlar ALOHIDA qator bo'ladi (bajarilgan/qolgan/haftalik/to'lov — hammasi alohida).
BLOKCHA = " › "


def bolim_toza(b):
    """Bo'lim nomini bir xil ko'rinishga keltiradi: ortiqcha bo'sh joy va bo'sh blokcha qismlari olinadi
    («1-блок›Майда», «1-блок ›  Майда ›» → «1-блок › Майда»)."""
    qism = [" ".join(q.split()) for q in str(b or "").split("›")]
    return BLOKCHA.join(q for q in qism if q)


def blok_ota(b):
    """Asosiy blok nomi («1-блок › Майда» → «1-блок»)."""
    return str(b or "").split("›")[0].strip()


def blok_bola(b):
    """Blokcha nomi («1-блок › Майда» → «Майда»; blokchasiz → "")."""
    b = str(b or "")
    return b.split("›", 1)[1].strip() if "›" in b else ""


def blok_tartibla(guruhlar):
    """Guruhlarni asosiy blok bo'yicha YONMA-YON tartiblaydi (blokcha keyinroq qo'shilsa ham o'z
    blokining ichida turadi) va belgilaydi: ota, bola, ota_bosh (asosiy blok sarlavhasi shu guruhdan
    oldin), ota_oxir (asosiy blok jami shu guruhdan keyin). Bo'limsiz guruh — oxirida."""
    tartib, run = [], {}
    for g in guruhlar:
        ota = blok_ota(g["bolim"]) if g["bolim"] else ""
        if ota not in run:
            run[ota] = []
            tartib.append(ota)
        run[ota].append(g)
    if "" in run:
        tartib.remove("")
        tartib.append("")
    out = []
    for ota in tartib:
        gs = run[ota]
        gs.sort(key=lambda g: 0 if not blok_bola(g["bolim"]) else 1)     # blokning o'z qatorlari — birinchi
        bor = bool(ota) and any(blok_bola(g["bolim"]) for g in gs)
        for i, g in enumerate(gs):
            g["ota"], g["bola"] = ota, blok_bola(g["bolim"])
            g["ota_bosh"] = bor and i == 0
            g["ota_oxir"] = bor and i == len(gs) - 1
        out.extend(gs)
    return out


def _lj_guruhlar(items, fakt, fakt_tas=None):
    """Limit qatorlari (LimitItem YOKI zanjirdagi LimitChangeItem) bo'lim guruhlari bilan.
    Bir xil nom+bo'lim BIR NECHTA qatorda bo'lsa, fakt TAQSIMLANADI:
    har qator o'z limitigacha to'ladi, ortig'i keyingisiga; eng oxirgisiga
    qolgan hammasi (haqiqiy oshish ham shu yerda ko'rinadi)."""
    items = list(items)
    dublikat_soni = {}
    for li in items:
        k0 = _lj_key(li.name, li.bolim, li.kind)
        dublikat_soni[k0] = dublikat_soni.get(k0, 0) + 1
    fakt_kalgan = {k0: {"qty": v["qty"], "sum": v["sum"]} for k0, v in fakt.items()}
    # Бажарилган УСТУНИ = фақат АДМИН ТАСДИҚЛАГАН ҳафталиклар (2026-12-05); занжирдаги ҳафталар
    # «жараёнда» — Қолганни камайтиради (лимит назорати ўзгармайди), лекин бажарилган эмас
    tas_kalgan = ({k0: {"qty": v["qty"], "sum": v["sum"]} for k0, v in fakt_tas.items()}
                  if fakt_tas is not None else None)
    korilgan_dubl = {}
    _g = {}
    for li in items:
        kal = (li.bolim or "").strip()
        g = _g.get(kal)
        if g is None:
            g = _g[kal] = {"bolim": kal, "masul": (li.masul or "").strip(), "rows": []}
        if not g["masul"] and (li.masul or "").strip():
            g["masul"] = li.masul.strip()
        k = _lj_key(li.name, li.bolim, li.kind)
        rem = fakt_kalgan.get(k)
        korilgan_dubl[k] = korilgan_dubl.get(k, 0) + 1
        oxirgi_dubl = korilgan_dubl[k] == dublikat_soni.get(k, 1)
        f_qty = Decimal("0")
        f_sum = Decimal("0")
        if rem is not None and (rem["qty"] > 0 or rem["sum"] > 0):
            if oxirgi_dubl:
                f_qty, f_sum = rem["qty"], rem["sum"]          # qolgan hammasi
            else:
                f_qty = min(li.quantity, rem["qty"])
                # summa — miqdorga proporsional (o'rtacha narxda)
                f_sum = (rem["sum"] * f_qty / rem["qty"]).quantize(Decimal("0.01")) \
                    if rem["qty"] else Decimal("0")
            rem["qty"] -= f_qty
            rem["sum"] -= f_sum
        t_qty, t_sum = f_qty, f_sum
        if tas_kalgan is not None:
            t_qty = t_sum = Decimal("0")
            rt = tas_kalgan.get(k)
            if rt is not None and (rt["qty"] > 0 or rt["sum"] > 0):
                if oxirgi_dubl:
                    t_qty, t_sum = rt["qty"], rt["sum"]
                else:
                    t_qty = min(li.quantity, rt["qty"])
                    t_sum = (rt["sum"] * t_qty / rt["qty"]).quantize(Decimal("0.01"))                         if rt["qty"] else Decimal("0")
                rt["qty"] -= t_qty
                rt["sum"] -= t_sum
        bq = getattr(li, "boshlangich_qty", None) or Decimal("0")
        bs = getattr(li, "boshlangich_sum", None) or Decimal("0")
        _ca = getattr(li, "created_at", None)
        g["rows"].append({
            "sana": f"{_ca:%d.%m.%Y}" if _ca else "",
            "kind_qisqa": KIND_QISQA.get(li.kind, ""), "ruxsat": bool(getattr(li, "tahrir_ruxsat", False)),
            "id": li.pk, "asl": getattr(li, "asl_id", None),
            "key": k, "name": li.name, "izoh": li.note or "", "unit": li.unit or "",
            "kind": li.kind, "bolim": kal,
            "vol": float(li.quantity), "price": float(li.unit_price),
            # Бажарилган = limitgacha (qo'lda) + tasdiqlangan haftaliklar
            "bq": float(bq), "bs": float(bs),
            "wq": float(f_qty), "ws": float(f_sum),
            "tf": getattr(li, "tafsilot", None) or [],
            "tf_json": json.dumps(getattr(li, "tafsilot", None) or [], ensure_ascii=False),
            "fakt_qty": float(f_qty + bq), "fakt_sum": float(f_sum + bs),
            "tas_qty": float(t_qty + bq), "tas_sum": float(t_sum + bs),
        })
    guruhlar = blok_tartibla([g for kk, g in _g.items() if kk] + [g for kk, g in _g.items() if not kk])
    nr = 0
    for g in guruhlar:
        for r in g["rows"]:
            nr += 1
            r["nr"] = nr
    return guruhlar


def _lj_taklif_huquq(user, req):
    """Zanjirdagi limit so'rovini (taklifni) KIM tahrirlay oladi: admin — istalgan
    bosqichda, snabjeniye — o'z (snab) bosqichida, PTO — xulosa (pto2) bosqichida.
    QORALAMA (draft) — Умумийni tahrirlash huquqi borlar: zanjir ishtirokchilari va
    admin; qatorli tasdiqlangan limit bo'lsa faqat admin ruxsati bilan."""
    from .roles import is_snab as _is_snab
    if req is None:
        return False
    if req.status == "draft":
        # Qulf (tasdiqlangan limit, ruxsatsiz) bo'lsa ham qoralama davom ettiriladi —
        # lekin mavjud (asl) qatorlar o'zgarmaydi (_lj_qulf_normalla), faqat yangilari
        zanjir = is_pto(user) or _is_snab(user) or is_director(user)
        return is_admin(user) or zanjir
    if req.status not in LIM_JARAYON:
        return False
    from .roles import is_prov as _is_prov, is_asosiy_admin as _asos
    return (is_admin(user)
            or (req.status == "snab" and _is_snab(user))
            or (req.status == "pto2" and is_pto(user))
            or (req.status == "dir" and ((is_director(user) and not user.is_superuser) or _asos(user)))
            or (req.status == "prov" and _is_prov(user)))


def _lj_narx_faqat(user, req):
    """Taklifda FAQAT NARX tahriri (foydalanuvchi qarori, 2026-10-24): ta'minotchi, direktor,
    proverchik — faqat narxni o'zgartiradi; nom/miqdor/qator qo'shish-o'chirish yo'q.
    Admin — to'liq; PTO (qoralama, pto2) — to'liq."""
    if req is None or not _lj_taklif_huquq(user, req):
        return False
    if is_admin(user) or is_pto(user):
        return False
    # ZANJIRDA har bir bosqich egasi (snab, PTO, direktor, proverchik) — TO'LIQ tahrir
    # (2026-12-08, foydalanuvchi: «умумий лимитни ҳар бир фойдаланувчи занжирга ўтказиш жараёнида
    # тўлиқ таҳрирлаши керак»). Faqat narx — endi faqat qoralamada (zanjirdan oldin).
    if req.status in LIM_JARAYON:
        return False
    # Admin «🔓 Таҳрирга рухсат» bergan — zanjirdagi bosqich egasi TO'LIQ tahrirlaydi (2026-12-05)
    if req.status in LIM_JARAYON and req.limit_id and req.limit.tahrir_ruxsat:
        return False
    # Snabjeniye o'z bosqichida — TO'LIQ tahrir: nom, narx, miqdor, tur, qator qo'shish/o'chirish
    # (foydalanuvchi qarori, 2026-11-27). Direktor/proverchik — hamon faqat narx.
    from .roles import is_snab
    if req.status == "snab" and is_snab(user):
        return False
    # Proverchik o'z bosqichida — TO'LIQ tahrir (foydalanuvchi qarori, 2026-12-05). Direktor — faqat narx.
    if _lj_hajm_ham(user, req):
        return False
    return True


def _lj_hajm_ham(user, req):
    """Proverchik o'z bosqichida (status=prov) — TO'LIQ tahrir (2026-12-05: avval narx+hajm edi;
    endi nom, tur, qator qo'shish/o'chirish ham — _lj_narx_faqat False qaytaradi)."""
    from .roles import is_prov
    return bool(req is not None and req.status == "prov" and is_prov(user)
                and not is_admin(user) and not is_pto(user))


def _lj_nom_ham(user, req):
    """Snabjeniye o'z bosqichida (status=snab) taklifning NARXI bilan birga NOMINI ham tahrirlaydi
    (foydalanuvchi qarori, 2026-11-27). Direktor/proverchik — hamon faqat narx."""
    from .roles import is_snab
    return bool(req is not None and req.status == "snab" and is_snab(user)
                and not is_admin(user) and not is_pto(user))


def _lj_taklif_token(req):
    """Taklifning joriy holati belgisi — eskirgan oynadan ustiga yozib yubormaslik uchun."""
    return "%s|%s|%s|%d" % (req.pk, req.status,
                            req.edited_at.isoformat() if req.edited_at else "",
                            req.proposed_items.count())


_LJ_CHEGARA = Decimal("1000000000000")   # 10^12 — model (max_digits=18) sig'imidan ancha past


TF_MAX = 1000   # bitta limit qatori ichidagi batafsil yozuvlar chegarasi


def _lj_tafsilot(raw):
    """Qator ichidagi batafsil yozuvni tozalaydi (ko'pi bilan 1000 qator — foydalanuvchi, 2026-12-01)."""
    import re as _re
    out = []
    if not isinstance(raw, list):
        return out
    for r in raw[:TF_MAX]:
        if not isinstance(r, dict):
            continue
        nm = " ".join(str(r.get("name") or "").split())[:255]
        q = _to_dec(str(r.get("qty") or "0")) or Decimal("0")
        pr = _to_dec(str(r.get("price") or "0")) or Decimal("0")
        if not (q.is_finite() and pr.is_finite()) or not (0 <= q < _LJ_CHEGARA and 0 <= pr < _LJ_CHEGARA):
            continue
        izoh = " ".join(str(r.get("note") or "").split())[:300]
        if not nm and not izoh and not q:
            continue
        kind = str(r.get("kind") or "material")
        sana = str(r.get("sana") or "")[:10]
        out.append({"kind": kind if kind in KINDS_ALL else "material", "name": nm, "note": izoh,
                    "unit": " ".join(str(r.get("unit") or "").split())[:32],
                    "qty": float(q.quantize(Decimal("0.001"))), "price": float(pr.quantize(Decimal("0.01"))),
                    "sana": sana if _re.fullmatch(r"\d{4}-\d{2}-\d{2}", sana) else ""})
    return out


def _tf_asosiy(tf):
    """📋 yozuvlaridan ASOSIY qator: bir xil birlik — miqdor jami × o'rtacha narx; aralash — 1 компл × JAMI.
    Jami 0 bo'lsa (miqdor/narx yozilmagan) — None: asosiy qatorga tegilmaydi (JS tfAsosiy bilan bir xil)."""
    if not tf:
        return None
    j = sum(Decimal(str(r["qty"])) * Decimal(str(r["price"])) for r in tf)
    if j <= 0:
        return None
    q = sum(Decimal(str(r["qty"])) for r in tf)
    birl = {(r.get("unit") or "").strip().lower() for r in tf}
    if len(birl) == 1 and q > 0 and next(iter(birl)):
        narx = (j / q).quantize(Decimal("0.01"))
        # O'rtacha narx tiyinigacha bo'linmasa (2026-12-16, OB-013: 5 736 000 / 19 -> 5 736 000,06) — 1 компл × JAMI
        if (narx * q).quantize(Decimal("0.01")) == j.quantize(Decimal("0.01")):
            return {"quantity": q.quantize(Decimal("0.001")), "unit_price": narx, "unit": (tf[0].get("unit") or "").strip()}
    return {"quantity": Decimal("1"), "unit_price": j.quantize(Decimal("0.01")), "unit": "компл"}


def _lj_qator(e):
    """Jadvaldan kelgan bitta limit qatorini tozalaydi.
    Qaytaradi: (qator dict, xato matni). Nomsiz qator — (None, None) (tashlab yuboriladi)."""
    if not isinstance(e, dict):
        return None, None
    nm = " ".join(str(e.get("name") or "").split())[:255]
    if not nm:
        return None, None
    q = _to_dec(str(e.get("vol") or "0")) or Decimal("0")
    pr = _to_dec(str(e.get("price") or "0")) or Decimal("0")
    if not (q.is_finite() and pr.is_finite()) or not (0 <= q < _LJ_CHEGARA and 0 <= pr < _LJ_CHEGARA):
        return None, f"«{nm}»: hajm/narx noto'g'ri (manfiy yoki juda katta) — saqlanmadi."
    kind = str(e.get("kind") or "material")
    try:
        asl_id = int(e.get("asl")) if e.get("asl") not in (None, "", 0) else None
    except (TypeError, ValueError):
        asl_id = None
    # Limitgacha bajarilgan (qo'lda): miqdor va summa; summa yozilmasa — miqdor × narx
    bq = _to_dec(str(e.get("bq") or "0")) or Decimal("0")
    bs = _to_dec(str(e.get("bs") or "0")) or Decimal("0")
    if not (bq.is_finite() and bs.is_finite()) or not (0 <= bq < _LJ_CHEGARA and 0 <= bs < _LJ_CHEGARA):
        return None, f"«{nm}»: бажарилган қисми noto'g'ri (manfiy yoki juda katta) — saqlanmadi."
    if bq > 0 and bs == 0:
        bs = bq * pr
    return {"asl_id": asl_id, "kind": kind if kind in KINDS_ALL else "material", "name": nm,
            "unit": " ".join(str(e.get("unit") or "").split())[:32],
            # Bazadagi aniqlik bilan bir xil yaxlitlash — summa qatorlar bilan mos tursin
            "quantity": q.quantize(Decimal("0.001")), "unit_price": pr.quantize(Decimal("0.01")),
            "boshlangich_qty": bq.quantize(Decimal("0.001")), "boshlangich_sum": bs.quantize(Decimal("0.01")),
            "note": " ".join(str(e.get("note") or "").split())[:500],
            "bolim": bolim_toza(e.get("bolim"))[:200],
            "masul": " ".join(str(e.get("masul") or "").split())[:120],
            "tafsilot": _lj_tafsilot(e.get("tf"))}, None


def _lj_qator_dict(li):
    """LimitItem -> jadval qatori dict (taqqoslash/taklif uchun)."""
    return {"asl_id": li.pk, "kind": li.kind, "name": li.name, "unit": li.unit or "",
            "quantity": li.quantity, "unit_price": li.unit_price,
            "boshlangich_qty": li.boshlangich_qty or Decimal("0"),
            "boshlangich_sum": li.boshlangich_sum or Decimal("0"),
            "note": li.note or "", "bolim": li.bolim or "", "masul": li.masul or "",
            "tafsilot": li.tafsilot or []}


def _lj_qulf(lim):
    """Умумий qulfmi: qatorli limit tasdiqlangan va admin ruxsat bermagan."""
    return lim.items.exists() and not lim.tahrir_ruxsat


def _lj_qulf_normalla(lim, items):
    """Qulf holatida QORALAMA: mavjud (asl) qatorlar BAZADAGIDEK qoladi va hech biri
    tushib qolmaydi — faqat YANGI qatorlar qo'shiladi (zanjir orqali). Qaytaradi:
    (items, sums)."""
    asl = {li.pk: _lj_qator_dict(li) for li in lim.items.all().order_by("id")}
    ruxsatli = set(lim.items.filter(tahrir_ruxsat=True).values_list("pk", flat=True))
    yangi = []
    bor = set()
    for it in items:
        a = it.get("asl_id")
        if a in asl:
            bor.add(a)
            if a in ruxsatli:
                asl[a] = dict(it, asl_id=a)   # admin shu qatorga ruxsat bergan — tahrir qoladi
        else:
            it["asl_id"] = None
            yangi.append(it)
    natija = [asl[pk] for pk in asl] + yangi
    sums = {k: Decimal("0") for k in KINDS}
    for it in natija:
        if it["kind"] in sums:
            sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
    return natija, sums


def _lj_zanjir_qulf(user, req, lim):
    """Tasdiqlangan limitga qo'shimcha ZANJIRDA (2026-12-04, foydalanuvchi): admin bo'lmagan
    bosqich egasi mavjud (asl) qatorlarni o'zgartira/o'chira olmaydi — faqat YANGI qatorlarni
    tahrirlab saqlaydi, admin tasdiqlaguncha. Admin «🔓 Таҳрирга рухсат» bersa — qulf ochiladi
    (2026-12-05: tasdiqlanmagan taklifda ham admin ochib bera oladi)."""
    # 2026-12-08: qulf BEKOR — zanjirda har bir bosqich egasi tasdiqlangan (asl) qatorlarni ham
    # to'liq tahrirlaydi (foydalanuvchi talabi); yakuniy qarorni baribir admin tasdiqlaydi.
    return False


def _lj_zanjir_normalla(req, lim, items):
    """Zanjir qulfi: taklifdagi asl qatorlar SO'ROVDAGIDEK qoladi (PTO yuborgan holida) va
    tushib qolmaydi — kelgan ro'yxatdan faqat yangi qatorlar olinadi. Qaytaradi: (items, sums)."""
    ozim = set(lim.items.values_list("pk", flat=True))
    # Admin 🔒→🔓 bergan QATORLAR (2026-12-05) — qulfdan chiqariladi: kelgan holida olinadi
    ruxsatli = set(lim.items.filter(tahrir_ruxsat=True).values_list("pk", flat=True))
    ozim -= ruxsatli
    asl = [{"asl_id": it.asl_id, "kind": it.kind, "name": it.name, "unit": it.unit or "",
            "quantity": it.quantity, "unit_price": it.unit_price,
            "boshlangich_qty": it.boshlangich_qty or Decimal("0"),
            "boshlangich_sum": it.boshlangich_sum or Decimal("0"),
            "note": it.note or "", "bolim": it.bolim or "", "masul": it.masul or "",
            "tafsilot": it.tafsilot or []}
           for it in req.proposed_items.all().order_by("id") if it.asl_id in ozim]
    asl_ids = {it["asl_id"] for it in asl}
    yangi = []
    for it in items:
        if it.get("asl_id") in asl_ids:
            continue
        if it.get("asl_id") not in ruxsatli:
            it["asl_id"] = None
        yangi.append(it)
    natija = asl + yangi
    sums = {k: Decimal("0") for k in KINDS}
    for it in natija:
        if it["kind"] in sums:
            sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
    return natija, sums


def _lj_taklif_saqla(request, lim, payload, qayt_kerak=True):
    """Zanjirdagi taklif qatorlarini limit jadvalining O'ZIDAN saqlash
    (avval alohida «so'rovni tahrirlash» formasi edi)."""
    p = lim.project
    from django.utils import timezone as _tz
    qayt = redirect(_lj_url(lim))
    # Avval HUQUQ — huquqsiz foydalanuvchi tekshiruv xabarlarini ham ko'rmaydi
    req = lim.requests.filter(status__in=LIM_JARAYON + ["draft"]).order_by("-id").first()
    if req is None:
        messages.error(request, "Zanjirda limit so'rovi yo'q — sahifa yangilandi.")
        return qayt
    if not _lj_taklif_huquq(request.user, req):
        raise PermissionDenied("Bu bosqichda so'rovni siz tahrirlay olmaysiz.")
    if _lj_narx_faqat(request.user, req):
        return _lj_taklif_narx_saqla(request, lim, req, payload, qayt, qayt_kerak)
    items, tidlar, izohlar = [], [], []
    sums = {k: Decimal("0") for k in KINDS}
    for e in payload.get("req_items") or []:
        it, xato = _lj_qator(e)
        if xato:
            messages.error(request, xato)
            return qayt
        if it is None:
            continue
        items.append(it)
        tidlar.append(int(e["tid"]) if str(e.get("tid") or "").isdigit() else None)
        izohlar.append(" ".join(str(e.get("oizoh") or "").split())[:500])
        if it["kind"] in sums:
            sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
    if not items:
        messages.error(request, "Kamida bitta qator bo'lishi kerak — saqlanmadi.")
        return qayt
    ozimniki = set(lim.items.values_list("pk", flat=True))
    for it in items:
        if it["asl_id"] not in ozimniki:
            it["asl_id"] = None
    with transaction.atomic():
        # Qayta tekshiruv: sahifa ochiq turganda so'rov boshqa bosqichga o'tgan yoki
        # boshqa foydalanuvchi tahrirlagan bo'lsa — eski oynadan ustiga yozilmaydi
        req = (LimitChangeRequest.objects.select_for_update()
               .filter(project=p, status__in=LIM_JARAYON + ["draft"]).order_by("-id").first())
        if req is None or _lj_taklif_token(req) != str(payload.get("token") or ""):
            messages.error(request, "So'rov siz ochgandan keyin o'zgargan (boshqa bosqich yoki "
                                    "boshqa foydalanuvchi tahriri) — sahifa yangilandi, qayta kiriting.")
            return qayt
        if not _lj_taklif_huquq(request.user, req):
            raise PermissionDenied("Bu bosqichda so'rovni siz tahrirlay olmaysiz.")
        hafta_ergash = 0
        if req.status == "draft" and _lj_qulf(lim):
            items, sums = _lj_qulf_normalla(lim, items)
        elif _lj_zanjir_qulf(request.user, req, lim):
            items, sums = _lj_zanjir_normalla(req, lim, items)
        else:
            # Taklif qatori nomi/bo'limi/birligi/turi/narxi o'zgarsa — saqlab qo'yilgan HAFTALIK
            # qatorlar ham avtomatik bir xil bo'ladi (2026-12-08, foydalanuvchi talabi)
            eski = {x.pk: _lj_hafta_kalit(x) for x in req.proposed_items.all()}
            yangi = {t: _lj_hafta_kalit(it) for t, it in zip(tidlar, items) if t in eski}
            hafta_ergash = _lj_hafta_sinxron(lim, eski, yangi)
            if req.status in LIM_JARAYON:
                _lj_tarix_yoz(req, request.user, list(req.proposed_items.all()), tidlar, items, izohlar)
        req.proposed_items.all().delete()
        LimitChangeItem.objects.bulk_create(
            [LimitChangeItem(request=req, **it) for it in items])
        req.new_material = sums["material"]
        req.new_labor = sums["labor"]
        req.new_machinery = sums["machinery"]
        req.new_other = sums["other"]
        req.edited_by = request.user
        req.edited_at = _tz.now()
        req.save(update_fields=["new_material", "new_labor", "new_machinery",
                                "new_other", "edited_by", "edited_at"])
    if req.status == "draft":
        messages.success(request, f"Qoralama saqlandi ({len(items)} qator, umumiy: {_money(req.new_total)}). "
                                  "Keyin davom ettirishingiz yoki «Лимитни юбориш» bilan zanjirga jo'natishingiz mumkin.")
    else:
        messages.success(request, f"Taklif saqlandi ({len(items)} qator, yangi umumiy: "
                                  f"{_money(req.new_total)}). Endi keyingi bosqichga yuborishingiz mumkin.")
    if hafta_ergash:
        messages.info(request, f"Ҳафталикда сақланган {hafta_ergash} та қатор умумий лимитга мосланди "
                               "(ном / бирлик / нарх).")
    return qayt if qayt_kerak else None


def _lj_son(v):
    """Tarix uchun son: 1250000.00 -> «1 250 000», 2.500 -> «2.5»."""
    d = Decimal(v or 0).normalize()
    s = f"{d:,f}".replace(",", " ")
    return s.rstrip("0").rstrip(".") if "." in s else s


_LJ_TARIX_MAYDON = (("name", "ном"), ("bolim", "блок"), ("unit", "бирлик"), ("kind", "тури"),
                    ("quantity", "ҳажм"), ("unit_price", "нарх"))


def _lj_tarix_yoz(req, user, eski_qatorlar, tidlar, items, izohlar=None):
    """Zanjirdagi taklif saqlanganda — o'zgargan / qo'shilgan / o'chirilgan qatorlarni tarixga yozadi.
    Qator nomi o'zgarsa, oldingi yozuvlar kaliti ham yangisiga ko'chadi (tarix qatorga ergashadi)."""
    from .models import LimitTaklifTarix
    eski = {x.pk: x for x in eski_qatorlar}
    yoz, kochir, bor = [], [], set()

    def qiymat(k, v):
        if k in ("quantity", "unit_price"):
            return _lj_son(v)
        if k == "kind":
            return KIND_KIRILL.get(v, v)
        return v or "—"
    izohlar = list(izohlar or []) + [""] * len(items)
    for t, it, iz in zip(tidlar, items, izohlar):
        yk = _lj_key(it["name"], it["bolim"], it["kind"])
        x = eski.get(t)
        if x is None:
            yoz.append((yk, it["name"], "qoshildi",
                        f"қўшилди: {_lj_son(it['quantity'])} {it['unit']} × {_lj_son(it['unit_price'])}", iz))
            continue
        bor.add(t)
        farq = []
        for k, nom in _LJ_TARIX_MAYDON:
            e_, y_ = getattr(x, k), it[k]
            if k in ("quantity", "unit_price"):
                teng = Decimal(e_ or 0) == Decimal(y_ or 0)
            else:
                teng = (e_ or "") == (y_ or "")
            if not teng:
                farq.append(f"{nom} {qiymat(k, e_)} → {qiymat(k, y_)}")
        if (x.tafsilot or []) != (it.get("tafsilot") or []):
            farq.append("📋 батафсил ўзгарди")
        ek = _lj_key(x.name, x.bolim, x.kind)
        if ek != yk:
            kochir.append((ek, yk))
        if farq:
            yoz.append((yk, it["name"], "ozgardi", "; ".join(farq), iz))
    for pk, x in eski.items():
        if pk not in bor:
            yoz.append((_lj_key(x.name, x.bolim, x.kind), x.name, "ochirildi",
                        f"ўчирилди (эди: {_lj_son(x.quantity)} {x.unit or ''} × {_lj_son(x.unit_price)})", ""))
    # A↔B almashsa ham aralashmasin: avval vaqtinchalik kalitga, keyin yangisiga
    idlar = [(list(req.tarix.filter(kalit=ek).values_list("pk", flat=True)), yk) for ek, yk in kochir]
    for pks, yk in idlar:
        LimitTaklifTarix.objects.filter(pk__in=pks).update(kalit=yk[:500])
    LimitTaklifTarix.objects.bulk_create([
        LimitTaklifTarix(request=req, user=user, bosqich=req.status, kalit=k[:500], qator=n[:255], amal=a, tafsil=t_[:1000],
                         izoh=(iz or "")[:500])
        for k, n, a, t_, iz in yoz])
    return len(yoz)


def _lj_tarix_matn(t):
    from django.utils.timezone import localtime as _lt
    kim = t.user.username if t.user_id else "—"
    return (f"{LIM_BOSQICH_NOMI.get(t.bosqich, t.bosqich)} · {kim} · {_lt(t.vaqt):%d.%m %H:%M}: {t.tafsil}"
            + (f" — «{t.izoh}»" if t.izoh else ""))


def _lj_hafta_kalit(x):
    """Taklif qatori (LimitChangeItem yoki dict) -> (nom, bo'lim, birlik, tur, narx)."""
    g = (lambda k: x[k]) if isinstance(x, dict) else (lambda k: getattr(x, k))
    return (g("name"), g("bolim") or "", g("unit") or "", g("kind"), Decimal(g("unit_price") or 0).quantize(Decimal("0.01")))


def _lj_hafta_sinxron(lim, eski, yangi):
    """Zanjirda taklif qatori o'zgarganda — shu limitning TASDIQLANMAGAN haftalaridagi (qoralama va
    zanjirdagi) unga bog'liq qatorlar ham o'sha nom/bo'lim/birlik/tur/narxni oladi. Bog'lanish —
    nom+bo'lim+tur (haftalik bilan umumiy shu kalit bilan juftlanadi). Tasdiqlangan haftalar
    (tarix) bu yerda o'zgarmaydi — admin tasdiqlaganda qayta nomlash ergashadi.
    eski/yangi: {taklif_qator_id: (nom, bo'lim, birlik, tur, narx)}. Qaytaradi: o'zgargan qator soni."""
    from collections import Counter
    sanoq = Counter((v[0], v[1], v[3]) for v in eski.values())
    reja = []
    for tid, e in eski.items():
        y = yangi.get(tid)
        # Bir xil nomli ikki taklif qatori bo'lsa — qaysi biriga tegishli ekani noma'lum, tegilmaydi
        if y is None or y == e or sanoq[(e[0], e[1], e[3])] > 1:
            continue
        pks = list(WeeklyRequestItem.objects
                   .filter(request__limit=lim, request__status__in=["draft"] + WK_JARAYON,
                           name=e[0], bolim=e[1], kind=e[3])
                   .values_list("pk", flat=True))
        if pks:
            reja.append((pks, y))
    n = 0
    for pks, y in reja:     # avval hammasi topiladi — A↔B almashtirilsa ham aralashmaydi
        n += WeeklyRequestItem.objects.filter(pk__in=pks).update(
            name=y[0], bolim=y[1], unit=y[2], kind=y[3], unit_price=y[4])
    return n


def _lj_taklif_narx_saqla(request, lim, req, payload, qayt, qayt_kerak=True):
    """Ta'minotchi / direktor / proverchik: taklif qatorlarining FAQAT NARXI yangilanadi
    (qator `tid` — LimitChangeItem.pk bo'yicha). Nom, miqdor, tur, izoh, qator soni o'zgarmaydi."""
    from django.utils import timezone as _tz
    p = lim.project
    from collections import defaultdict, deque
    # tid yo'q qatorlar (eski oyna) — nom+bo'lim+tur kaliti bo'yicha tartibda juftlanadi
    kalit_nav = defaultdict(deque)
    for it in req.proposed_items.all().order_by("id"):
        kalit_nav[_lj_key(it.name, it.bolim, it.kind)].append(it.pk)
    yangi_narx, yangi_nom, yangi_tf, yangi_hajm, yangi_oiz = {}, {}, {}, {}, {}
    for e in payload.get("req_items") or []:
        if not isinstance(e, dict):
            continue
        hj = None
        if e.get("vol") is not None:
            hj = _to_dec(str(e.get("vol")))
            if hj is None or hj < 0 or hj > Decimal("1000000000000"):
                messages.error(request, "Hajm (miqdor) noto'g'ri (manfiy yoki juda katta) — saqlanmadi.")
                return qayt
        if str(e.get("tid") or "").isdigit():
            nm_ = " ".join(str(e.get("name") or "").split())[:255]
            if nm_:
                yangi_nom[int(e["tid"])] = nm_
        pr = _to_dec(str(e.get("price") if e.get("price") is not None else "0"))
        if pr is None or pr < 0 or pr > Decimal("1000000000000"):
            messages.error(request, "Narx noto'g'ri (manfiy yoki juda katta) — saqlanmadi.")
            return qayt
        if str(e.get("tid") or "").isdigit():
            tid = int(e["tid"])
        else:
            nav = kalit_nav.get(_lj_key(str(e.get("name") or ""), str(e.get("bolim") or ""), str(e.get("kind") or "material")))
            if not nav:
                continue          # taklifda yo'q qator — narx-faqat rejimida qo'shilmaydi
            tid = nav.popleft()
        yangi_narx[tid] = pr.quantize(Decimal("0.01"))
        yangi_oiz[tid] = " ".join(str(e.get("oizoh") or "").split())[:500]
        if hj is not None:
            yangi_hajm[tid] = hj.quantize(Decimal("0.001"))
        if isinstance(e.get("tf"), list):
            # 📋 batafsil — har bir bosqich egasi tahrirlaydi (2026-12-04, foydalanuvchi)
            yangi_tf[tid] = _lj_tafsilot(e.get("tf"))
    ozgardi = 0
    with transaction.atomic():
        req = (LimitChangeRequest.objects.select_for_update()
               .filter(project=p, status__in=LIM_JARAYON + ["draft"]).order_by("-id").first())
        if req is None or _lj_taklif_token(req) != str(payload.get("token") or ""):
            messages.error(request, "So'rov siz ochgandan keyin o'zgargan — sahifa yangilandi, qayta kiriting.")
            return qayt
        if not _lj_taklif_huquq(request.user, req):
            raise PermissionDenied("Bu bosqichda so'rovni siz tahrirlay olmaysiz.")
        nom_ham = _lj_nom_ham(request.user, req)
        hajm_ham = _lj_hajm_ham(request.user, req)
        # Zanjir qulfi: tasdiqlangan (asl) qatorlarning narxi/nomi ham o'zgarmaydi
        qulf_asl = (set(lim.items.filter(tahrir_ruxsat=False).values_list("pk", flat=True))
                    if _lj_zanjir_qulf(request.user, req, lim) else set())   # 🔓 qator ruxsati — ochiq
        itlar = [it for it in req.proposed_items.all() if it.asl_id not in qulf_asl]
        if nom_ham:
            # Yangi nomlar bir blokda bir xil nomli (tur ham bir xil) qator hosil qilmasin
            korildi = {}
            for it in itlar:
                k_ = _lj_key(yangi_nom.get(it.pk, it.name), it.bolim, it.kind)
                if k_ in korildi:
                    messages.error(request, f"«{yangi_nom.get(it.pk, it.name)}» — bu blokda shu nomli qator allaqachon "
                                            "bor. Nomni farqli qiling. Saqlanmadi.")
                    return qayt
                korildi[k_] = it.pk
        from .models import LimitTaklifTarix
        tarix_yoz = []
        for it in itlar:
            maydon = []
            eski_q = {k: getattr(it, k) for k, _n in _LJ_TARIX_MAYDON}
            tf_ = yangi_tf.get(it.pk)
            if tf_ is not None and tf_ != (it.tafsilot or []):
                it.tafsilot = tf_
                maydon.append("tafsilot")
                a_ = _tf_asosiy(tf_)
                if a_:
                    # Asosiy qator 📋 ichidan hisoblanadi (JS tfAsosiy bilan bir xil)
                    for f_, v_ in a_.items():
                        if getattr(it, f_) != v_:
                            setattr(it, f_, v_)
                            maydon.append(f_)
                    yangi_narx.pop(it.pk, None)
                    yangi_hajm.pop(it.pk, None)
            hj_ = yangi_hajm.get(it.pk) if hajm_ham else None
            if hj_ is not None and hj_ != it.quantity:
                it.quantity = hj_
                maydon.append("quantity")
            pr = yangi_narx.get(it.pk)
            if pr is not None and pr != it.unit_price:
                it.unit_price = pr
                maydon.append("unit_price")
            nm_ = yangi_nom.get(it.pk) if nom_ham else None
            if nm_ and nm_ != it.name:
                it.name = nm_
                maydon.append("name")
            if maydon:
                it.save(update_fields=maydon)
                ozgardi += 1
                if req.status in LIM_JARAYON:
                    # O'zgarishlar tarixi (2026-12-14): narx-faqat rejimida ham kim, nima, izoh
                    farq = []
                    for k, nom in _LJ_TARIX_MAYDON:
                        e_, y_ = eski_q[k], getattr(it, k)
                        if k in ("quantity", "unit_price"):
                            if Decimal(e_ or 0) != Decimal(y_ or 0):
                                farq.append(f"{nom} {_lj_son(e_)} → {_lj_son(y_)}")
                        elif (e_ or "") != (y_ or ""):
                            farq.append(f"{nom} {e_ or '—'} → {y_ or '—'}")
                    if "tafsilot" in maydon:
                        farq.append("📋 батафсил ўзгарди")
                    tarix_yoz.append(LimitTaklifTarix(
                        request=req, user=request.user, bosqich=req.status, kalit=_lj_key(it.name, it.bolim, it.kind)[:500],
                        qator=it.name[:255], amal="ozgardi", tafsil="; ".join(farq)[:1000], izoh=yangi_oiz.get(it.pk, "")))
        if tarix_yoz:
            LimitTaklifTarix.objects.bulk_create(tarix_yoz)
        sums = {k: Decimal("0") for k in KINDS}
        for it in req.proposed_items.all():
            if it.kind in sums:
                sums[it.kind] += it.total
        req.new_material, req.new_labor = sums["material"], sums["labor"]
        req.new_machinery, req.new_other = sums["machinery"], sums["other"]
        req.edited_by, req.edited_at = request.user, _tz.now()
        req.save(update_fields=["new_material", "new_labor", "new_machinery", "new_other", "edited_by", "edited_at"])
    messages.success(request, f"Saqlandi ({ozgardi} qator o'zgardi, yangi umumiy: {_money(req.new_total)}). "
                              + ("Snabjeniye bosqichida nom va narx tahrirlanadi — miqdor PTO va admin ixtiyorida."
                                 if _lj_nom_ham(request.user, req) else
                                 "Proverchik bosqichida narx va hajm tahrirlanadi — nom PTO va admin ixtiyorida."
                                 if _lj_hajm_ham(request.user, req) else
                                 "Bu bosqichda faqat narx tahrirlanadi — nom/miqdor PTO va admin ixtiyorida."))
    return qayt if qayt_kerak else None


def _lj_qoralama_yarat(request, lim, payload, qayt_kerak=True):
    """Умумий tahriri tugallanmagan bo'lsa — jadvaldagi TO'LIQ ro'yxat (mavjud
    qatorlar `asl` bilan + yangi qatorlar) serverga QORALAMA bo'lib saqlanadi;
    keyin istalgan qurilmadan o'sha joyidan davom ettiriladi."""
    p = lim.project
    qayt = redirect(_lj_url(lim))
    if lim.requests.filter(status__in=LIM_JARAYON).exists():
        messages.error(request, "Limit so'rovi zanjirda turibdi — qoralama saqlab bo'lmaydi.")
        return qayt
    items, sums = [], {k: Decimal("0") for k in KINDS}
    for e in payload.get("req_items") or []:
        it, xato = _lj_qator(e)
        if xato:
            messages.error(request, xato)
            return qayt
        if it is not None:
            items.append(it)
            if it["kind"] in sums:
                sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
    if not items:
        messages.error(request, "Qoralama uchun kamida bitta qator kiriting.")
        return qayt
    r_ = _lj_qoralama_yoz(request, lim, items, sums)
    return r_ if qayt_kerak else None      # None — muvaffaqiyat, chaqiruvchi haftalikni davom ettiradi


def _paket_bogla(lim):
    """PAKET (2026-12-10): limitning QORALAMA haftaligini umumiy limit QORALAMAsiga bog'laydi — keyin ular
    zanjirga birga ketadi. Qoralama limit so'rovi har saqlashda qayta yaratiladi (eskisi o'chadi, bog'lanish
    SET_NULL bo'ladi), shuning uchun har saqlashdan keyin chaqiriladi. Yakunlangan so'rovga bog'lanish uziladi."""
    wk = WeeklyRequest.objects.filter(limit=lim, status="draft").order_by("-id").first()
    if wk is None:
        return None
    if PAKET_YOQ:
        if wk.paket_limit_id:
            WeeklyRequest.objects.filter(pk=wk.pk).update(paket_limit=None)
            wk.paket_limit_id = None
        return wk
    req = lim.requests.filter(status="draft").order_by("-id").first()
    if req is None and wk.paket_limit_id:
        req = lim.requests.filter(pk=wk.paket_limit_id, status__in=LIM_JARAYON).first()
    yangi = req.pk if req else None
    if wk.paket_limit_id != yangi:
        WeeklyRequest.objects.filter(pk=wk.pk).update(paket_limit=yangi)
        wk.paket_limit_id = yangi
    return wk


def _paket_wk_status(st):
    """Limit zanjiri bosqichi -> haftalik zanjirdagi xuddi shu bosqich (admin: adm -> submitted)."""
    return "submitted" if st == "adm" else st


def _lj_qoralama_yubor(request, lim, q, st):
    """Limit QORALAMAsini zanjirga (st bosqichiga) yuboradi; admin ruxsatlari bir martalik — yopiladi.
    Tranzaksiya ichida chaqiriladi."""
    from django.utils import timezone as _tz
    p = lim.project
    q.status = st
    q.requested_by = request.user
    q.created_at = _tz.now()
    q.old_material, q.old_labor = p.limit_material, p.limit_labor
    q.old_machinery, q.old_other = p.limit_machinery, p.limit_other
    q.reason = "Limit jadvalidan tahrir"
    q.decision_note = ""
    q.save()
    lim.items.filter(tahrir_ruxsat=True).update(tahrir_ruxsat=False)   # qator ruxsatlari ham bir martalik
    if lim.tahrir_ruxsat:
        lim.tahrir_ruxsat = False   # ruxsat bir martalik
        lim.save(update_fields=["tahrir_ruxsat"])


def _paket_hafta_yubor(lim, req, st, wk=None):
    """PAKET 2-bosqich (2026-12-10): umumiy limit so'rovi zanjirga ketganda QORALAMA haftalik ham u bilan
    BIRGA — xuddi shu bosqichga o'tadi va so'rovga bog'lanadi. Miqdor yozilmagan hafta qoralamada qoladi.
    Tranzaksiya ichida chaqiriladi. Qaytaradi: yuborilgan hafta yoki None."""
    if PAKET_YOQ:
        return None
    if wk is None:
        wk = (WeeklyRequest.objects.filter(limit=lim, status="draft")
              .order_by("-id").first())
    if wk is None or wk.status != "draft" or not wk.items.exists():
        return None
    wk.paket_limit = req
    wk.status = _paket_wk_status(st)
    wk.save(update_fields=["paket_limit", "status"])
    return wk


def _paket_xabar(request, wk, st):
    """Paket yuborilgach: keyingi bosqich egasiga BITTA Telegram, PTO hamkasblariga «kim yubordi» xabari."""
    p = wk.project
    davr = f"{wk.week_start:%d.%m}–{wk.week_end:%d.%m}"
    _hamkasbga_xabar(request, wk, "draft", f"✓ {p.code} — умумий лимит ва {davr} ҳафталигини "
                                           f"{_kim(request.user)} юборди — сиздан амал керак эмас.")
    nom = WK_BOSQICH_NOM.get(wk.status, wk.status)
    xb = _wk_xabar(request, wk, wk.status, f"📋 {p.code} — умумий лимит ва {davr} ҳафталик сўрови сизга келди "
                                          f"({nom} босқичи). Юборди: {_kim(request.user)}.")
    return f"Умумий лимит ва {davr} ҳафталик БИРГА {nom}га юборилди." + xb


def _lj_qoralama_yoz(request, lim, items, sums):
    """Tayyor qatorlar ro'yxatini QORALAMA bo'lib yozadi (eskisi almashadi)."""
    p = lim.project
    qayt = redirect(_lj_url(lim))
    if _lj_qulf(lim):
        items, sums = _lj_qulf_normalla(lim, items)
    ozimniki = set(lim.items.values_list("pk", flat=True))
    for it in items:
        if it["asl_id"] not in ozimniki:
            it["asl_id"] = None
    with transaction.atomic():
        lim.requests.filter(status="draft").delete()
        q = LimitChangeRequest.objects.create(
            project=p, limit=lim, status="draft",
            old_material=p.limit_material, old_labor=p.limit_labor,
            old_machinery=p.limit_machinery, old_other=p.limit_other,
            new_material=sums["material"], new_labor=sums["labor"],
            new_machinery=sums["machinery"], new_other=sums["other"],
            reason="Qoralama (limit jadvali)", requested_by=request.user)
        LimitChangeItem.objects.bulk_create([LimitChangeItem(request=q, **it) for it in items])
        _paket_bogla(lim)
    messages.success(request, f"Qoralama saqlandi ({len(items)} qator). Zanjirga YUBORILMADI — "
                              "keyin shu yerdan davom ettirasiz yoki «Лимитни юбориш»ni bosasiz.")
    return qayt


def _lj_qoralama_amal(request, lim, amal, bosqich=None):
    """Qoralama bilan amal: send — zanjirga yuborish; apply — admin to'g'ridan
    qo'llaydi; delete — o'chirish."""
    p = lim.project
    qayt = redirect(_lj_url(lim))
    q = lim.requests.filter(status="draft").order_by("-id").first()
    if q is None:
        messages.error(request, "Qoralama topilmadi — sahifa yangilandi.")
        return qayt
    if not _lj_taklif_huquq(request.user, q):
        raise PermissionDenied("Qoralama bilan ishlash huquqi yo'q.")
    if amal == "delete":
        q.delete()
        messages.info(request, "Qoralama o'chirildi.")
        return qayt
    if not q.proposed_items.exists():
        messages.error(request, "Qoralamada qator yo'q — avval qatorlarni kiritib saqlang.")
        return qayt
    if lim.requests.filter(status__in=LIM_JARAYON).exists():
        messages.error(request, "Limit so'rovi zanjirda turibdi — avval u yakunlansin.")
        return qayt
    from django.utils import timezone as _tz
    if amal == "apply":
        if not is_admin(request.user):
            raise PermissionDenied("To'g'ridan qo'llashni faqat admin qiladi.")
        if lim.items.exists() and not lim.tahrir_ruxsat:
            messages.error(request, "Tasdiqlangan limit qulf — avval «Таҳрирга рухсат бериш».")
            return qayt
        with transaction.atomic():
            q.status = "adm"
            q.requested_by = q.requested_by or request.user
            q.save(update_fields=["status", "requested_by"])
            q.approve(request.user)
            lim.items.filter(tahrir_ruxsat=True).update(tahrir_ruxsat=False)   # qator ruxsatlari ham bir martalik
            if lim.tahrir_ruxsat:
                lim.tahrir_ruxsat = False
                lim.save(update_fields=["tahrir_ruxsat"])
        p.refresh_from_db()
        messages.success(request, f"Умумий limit qo'llandi: {_money(p.budget_total)}.")
        return qayt
    if amal == "send":
        _st = _limit_boshlangich(p)
        # ADMIN zanjirni istalgan bosqichga yuboradi (2026-12-05, foydalanuvchi: «админ занжирни хоҳлаган
        # узерга ўтказиш имконияти бўлиши керак»)
        _tanl = (bosqich if bosqich is not None else request.POST.get("bosqich")) or ""
        if _tanl and is_admin(request.user):
            if _tanl not in LIM_JARAYON:
                messages.error(request, "Bosqich noto'g'ri.")
                return qayt
            _st = _tanl
        _paket_bogla(lim)
        with transaction.atomic():
            _lj_qoralama_yubor(request, lim, q, _st)
            wk = _paket_hafta_yubor(lim, q, _st)
        if wk is not None:
            messages.success(request, _paket_xabar(request, wk, _st))
        else:
            messages.success(request, _limit_yubor_xabar(_st))
        return qayt
    messages.error(request, "Noma'lum amal.")
    return qayt


@login_required
def limit_jadval(request, pk):
    """Bitta katta jadval: UMUMIY | BAJARILGAN | QOLGAN | tanlangan HAFTA.
    Hafta tablari: tasdiqlangan/yuborilganlar qulflangan, qoralama tahrirlanadi.
    Qoralama ustuni shu yerdan to'ldiriladi -> oddiy haftalik so'rov bo'lib
    direktor-admin zanjiridan o'tadi. Narx o'zgarsa qator bo'linadi (bo'lak)."""
    import json as _json
    from .roles import is_snab as _is_snab, is_asosiy_admin as _asosiy_adm
    p = get_object_or_404(Project, pk=pk)
    _firma_yoki_403(request, p)
    lim = _lj_joriy(p, request)          # RAQAMLI limit (?limit=N; bo'lmasa joriy)
    can_edit = is_pto(request.user) or is_admin(request.user)
    # УМУМИЙ ustunini tahrirlash huquqi — zanjirning HAR BIR ishtirokchisi
    # (PTO/snab/direktor). LEKIN limit ADMIN TOMONIDAN TASDIQLANGACH qulflanadi:
    # faqat admin `limit_tahrir_ruxsat` bergandagina qайта тahrirlanadi
    # (ruxsat bir martalik — so'rov yuborilgach o'zi o'chadi). Admin doim erkin.
    zanjir_ishtirokchi = (is_pto(request.user) or _is_snab(request.user)
                          or is_director(request.user))
    limit_bor = (p.budget_total or Decimal("0")) > 0
    # Limit QATORLARI bormi. Eski usulda faqat SUMMA kiritilgan obyektlarda
    # (budget > 0, qator yo'q) qulflaydigan narsa yo'q — qatorlar shu jadvalda
    # kiritiladi va tasdiqlangach eski summa o'rnini bosadi.
    amaldagi_bor = lim.items.exists()
    # Tasdiqlangan limit zanjir ishtirokchilari uchun qulf — faqat admin bergan «Таҳрирга рухсат» bilan
    # ochiladi. ADMIN esa doim tahrirlaydi va «Лимитни қўллаш» to'g'ridan qo'llanadi — zanjir orqaga
    # qaytmaydi (2026-12-17, foydalanuvchi: «админ тасдиқланган лимитни таҳрирлай олсин, занжир орқага
    # қайтиб кетиб қолмасин»)
    lim_edit_huquq = is_admin(request.user) or (zanjir_ishtirokchi and (
        not amaldagi_bor or lim.tahrir_ruxsat))
    # QATOR RUXSATI (2026-10-24): admin alohida qator(lar)ga ruxsat bergan — qulf limitda
    # faqat o'sha qatorlar tahrirlanadi (JS: LIM_QATOR, serverda lim_edits/lim_del filtrlanadi)
    ruxsat_ids = set(lim.items.filter(tahrir_ruxsat=True).values_list("id", flat=True)) if amaldagi_bor else set()
    qator_rejim = (bool(ruxsat_ids) and not lim_edit_huquq and (is_admin(request.user) or zanjir_ishtirokchi)
                   and not lim.requests.filter(status__in=LIM_JARAYON).exists())   # zanjirda — ruxsat taklifda ishlaydi
    if qator_rejim:
        lim_edit_huquq = True
    # Tasdiqlangan (qulf) limitga ham YANGI blok/qator qo'shish mumkin — faqat
    # zanjir orqali (admin ham), mavjud qatorlar tegilmaydi
    lim_qosh_huquq = (is_admin(request.user) or zanjir_ishtirokchi) and not lim_edit_huquq

    haftalar = list(WeeklyRequest.objects.filter(limit=lim)
                    .exclude(status="rejected")
                    .order_by("week_start", "id")
                    .select_related("paket_limit")
                    .prefetch_related("items"))
    draft = next((w for w in haftalar if w.status == "draft"), None)
    # BOSQICH EGASI TAHRIRI (2026-12-05, foydalanuvchi: «админ ва проверчик қисмида тўлиқ таҳрирлаш ва
    # ўзгартириб тасдиқлаш»): o'z bosqichidagi haftani 🔓 ruxsatsiz tahrirlaydi — proverchik «prov»,
    # admin «submitted» bosqichida. Saqlash ruxsat rejimi bilan bir xil (hafta holati o'zgarmaydi).
    from .roles import is_prov as _is_prov_w0
    if is_admin(request.user):
        egasi_ids = {w.id for w in haftalar if w.status == "submitted"}
    elif _is_prov_w0(request.user) and not is_pto(request.user):
        # 2026-12-17: HAMMA proverchiklar (faqat asosiysi emas) o'z bosqichidagi haftani tahrirlaydi;
        # adminga o'tkazish hamon asosiy proverchikda
        egasi_ids = {w.id for w in haftalar if w.status == "prov"}
    elif _is_snab(request.user) and not is_pto(request.user):
        # 2026-12-17, foydalanuvchi: «ҳафталик ўтказишда снабжения ҳафталикни таҳрирлай олсин» —
        # Снабжения o'z bosqichidagi («snab») haftani ruxsatsiz tahrirlaydi
        egasi_ids = {w.id for w in haftalar if w.status == "snab"}
    else:
        egasi_ids = set()
    # HAFTA PROVERCHIK BOSQICHIDA (2026-12-17, foydalanuvchi: «проверчик ҳафталик ўтказишда умумий
    # таҳрирлай олмасин»): proverchik faqat HAFTALIKni tahrirlaydi — tasdiqlangan Умумий limit qulf
    # (admin 🔓 ruxsati / qator ruxsati / yangi qator ham yo'q); ish turini o'chirsa — faqat haftalikdan
    prov_bosqich = bool(_is_prov_w0(request.user) and not is_admin(request.user) and not is_pto(request.user)
                        and any(w.status == "prov" for w in haftalar))
    if prov_bosqich:
        lim_edit_huquq, lim_qosh_huquq, qator_rejim = False, False, False
    # Proverchik — FAQAT o'z bosqichidagi haftani (yangi hafta ochmaydi, haftani yopmaydi)
    wk_faqat_egasi = bool(egasi_ids) and not can_edit
    if wk_faqat_egasi:
        can_edit = True

    def _ochiq_hafta(w):
        return w.tahrir_ruxsat or w.id in egasi_ids

    # Zanjirdagi limit so'rovi (taklif) — shu jadvalning o'zida ko'rinadi/tahrirlanadi
    lim_pend_obj = lim.requests.filter(status__in=LIM_JARAYON).order_by("-id").first()
    # Zanjirga yuborilmagan QORALAMA (tugallanmagan kiritish) — xuddi taklif kabi ochiladi
    qoralama_obj = (None if lim_pend_obj
                    else lim.requests.filter(status="draft").order_by("-id").first())
    taklif_obj = lim_pend_obj or qoralama_obj
    taklif_huquq = _lj_taklif_huquq(request.user, taklif_obj)
    taklif_bor = bool(taklif_obj) and taklif_obj.proposed_items.exists()
    # Ko'rinish: zanjir payti odatda TAKLIF ko'rsatiladi; amaldagi limit qatorlari
    # bo'lsa «?korinish=amaldagi» bilan haftalik ishga o'tiladi
    # Jarayondagi (tasdiqlanmagan) hafta havolasi (Тасдиқлар «Жадвалда очиш», Telegram) — yangi ish ko'rinishida
    # ochiladi: u yerda oldinga/orqaga tugmalari bor; amaldagi ko'rinish — faqat TASDIQLANGAN hafta (2026-12-11)
    _h_par = request.GET.get("hafta") if request.method == "GET" else None
    _h_jarayon = bool(_h_par and _h_par.isdigit() and
                      WeeklyRequest.objects.filter(pk=int(_h_par), limit=lim).exclude(status="approved").exists())
    taklif_view = bool(taklif_obj) and (taklif_bor or taklif_huquq) and (
        request.GET.get("korinish") != "amaldagi" or _h_jarayon)
    _qs = "" if taklif_view or not taklif_obj else "?korinish=amaldagi"
    # ESKI HAFTA ko'rinishi (2026-12-11, foydalanuvchi: «эски ҳафталикни очганимда умумий лимит қисмида занжир
    # тўлиқ тасдиқланган бўлиб туриши керак, ҳамма иш янги ҳафталик + қисмида»): qoralama/zanjir bor, lekin
    # amaldagi ko'rinish tanlangan — chap karta tasdiqlangan holatni ko'rsatadi, qoralama ishi «+ Янги ҳафта»da
    amaldagi_rejim = bool(taklif_obj) and (taklif_bor or taklif_huquq) and not taklif_view

    # Admin ruxsati bilan YOPIQ hafta tahrirlansa — saqlangach (yoki xato bo'lsa) sahifa
    # o'sha haftada ochiladi; aks holda qoralama haftaga o'tib, «saqlanmadi» tuyulardi
    _qayt_hafta = []

    def _qayt():
        url = _lj_url(lim) + (_qs.replace("?", "&") if _qs else "")
        if _qayt_hafta:
            url += ("&" if "?" in url else "?") + f"hafta={_qayt_hafta[0]}"
        return redirect(url)

    # ---------- POST: qoralamani saqlash / tasdiqqa yuborish ----------
    if request.method == "POST":
        if request.POST.get("qoralama_amal"):
            return _lj_qoralama_amal(request, lim, request.POST.get("qoralama_amal"))
        try:
            payload = _json.loads(request.POST.get("payload") or "{}")
        except ValueError:
            messages.error(request, "Ma'lumot o'qilmadi — qayta urinib ko'ring.")
            return _qayt()
        if not isinstance(payload, dict):
            payload = {}
        paket = None      # (limit so'rovi, bosqich) — haftalik u bilan BIRGA zanjirga ketadi (2026-12-10)
        # Zanjirdagi TAKLIFni saqlash — bosqich egasi (snab/PTO xulosa/admin)
        if payload.get("action") == "req_save":
            return _lj_taklif_saqla(request, lim, payload)
        # Taklif/qoralama tahririda yashil «Сақлаш» / «Ҳафтани ёпиш»: avval taklif
        # qatorlari saqlanadi, keyin HAFTALIK (xato bo'lsa — to'xtaydi)
        if (payload.get("action") in ("save", "submit") and taklif_view and taklif_huquq
                and isinstance(payload.get("req_items"), list)):
            r_ = _lj_taklif_saqla(request, lim, payload, qayt_kerak=False)
            if r_ is not None:
                return r_
        if payload.get("action") == "draft_save":
            if not (lim_edit_huquq or lim_qosh_huquq):
                raise PermissionDenied("Умумий limitni tahrirlash huquqi yo'q.")
            r_ = _lj_qoralama_yarat(request, lim, payload, qayt_kerak=not (payload.get("items") and can_edit))
            if r_ is not None:
                return r_
            # Qoralama bilan birga HAFTALIK ustundagilar ham saqlanadi (2026-12-01, foydalanuvchi:
            # «умумий лимитни қораламага сақлаган пайтда ҳафталик сақланганлар ўчиб кетаяпти»)
            payload = {k: payload.get(k) for k in ("items", "week_start", "week_end", "hafta_id", "wk_token")
                       if k in payload}
            payload["action"] = "save"
        if not (can_edit or lim_edit_huquq):
            raise PermissionDenied("Bu jadvalni tahrirlash huquqi yo'q.")
        # Haftalik qatorlar/yopish — faqat PTO yoki admin
        if (payload.get("items") or payload.get("action") == "submit") and not can_edit:
            raise PermissionDenied("Haftalik ustunini faqat PTO yoki admin to'ldiradi.")
        # Faqat Умумий tahrirlanayotgan bo'lsa (snab/direktor) — hafta sanasi shart emas
        faqat_limit = not payload.get("items") and payload.get("action") != "submit"
        # Admin ruxsat bergan YOPIQ hafta tahrirlanmoqdami (qoralama o'rniga)?
        ruxsat_hafta = None
        try:
            _hid = int(payload.get("hafta_id") or 0)
        except (TypeError, ValueError):
            _hid = 0
        if _hid:
            ruxsat_hafta = next((w for w in haftalar if w.id == _hid and w.status != "draft"
                                 and _ochiq_hafta(w)), None)
            if ruxsat_hafta is not None:
                _qayt_hafta.append(ruxsat_hafta.id)
        if wk_faqat_egasi and (ruxsat_hafta is None or payload.get("action") == "submit"):
            raise PermissionDenied("Bosqich egasi faqat o'z bosqichidagi haftani tahrirlaydi.")
        # Bir obyektda IKKI PTO (2026-11-27): sahifa ochilgandan keyin qoralamani BOSHQA xodim saqlagan
        # bo'lsa — ustidan yozilmaydi; sahifa yangilanadi, kiritilganlar brauzerda tiklanadi (?ziddiyat=1)
        if (not faqat_limit and ruxsat_hafta is None and "wk_token" in payload
                and str(payload.get("wk_token") or "") != _wk_draft_token(draft)):
            kim_ = _kim(draft.edited_by or draft.created_by) if draft else "бошқа ходим"
            messages.error(request, f"Бу ҳафталик қораламани сиз саҳифани очгандан кейин {kim_} ўзгартирди. "
                                    "Унинг маълумоти ўчиб кетмаслиги учун СИЗНИКИ САҚЛАНМАДИ. Саҳифа янгиланди — "
                                    "сиз киритган қийматлар қайта қўйилди: текшириб, қайта сақланг.")
            _qs = (_qs + "&" if _qs else "?") + "ziddiyat=1"
            return _qayt()
        ws_ = we_ = None
        if not faqat_limit:
            try:
                ws_ = datetime.date.fromisoformat(str(payload.get("week_start") or ""))
                we_ = datetime.date.fromisoformat(str(payload.get("week_end") or ""))
            except ValueError:
                messages.error(request, "Hafta boshi va oxiri sanasini kiriting.")
                return _qayt()
            xato = _hafta_sana_xatosi(lim, ws_, we_, exclude_id=(ruxsat_hafta.id if ruxsat_hafta
                                                                else (draft.id if draft else None)))
            if xato and not payload.get("items"):
                # Haftalikda miqdor yo'q — faqat Умумий limit yuborilmoqda/saqlanmoqda (2026-12-17: tanlangan
                # zanjirdagi haftaning sanasi kelib, ПТО qoralamasi «davr mavjud» deb zanjirga KETMAS edi)
                ws_ = we_ = None
            elif xato:
                messages.error(request, xato)
                return _qayt()

        # ---- Umumiy limit DAVRI (boshlanish/tugash sanasi) — pul emas, zanjirsiz ----
        sana_ozgardi = False
        if (lim_edit_huquq or (can_edit and not wk_faqat_egasi)) and ("lim_start" in payload or "lim_end" in payload):
            def _sana(v):
                try:
                    return datetime.date.fromisoformat(str(v)) if v else None
                except ValueError:
                    return None
            ls_, le_ = _sana(payload.get("lim_start")), _sana(payload.get("lim_end"))
            if ls_ and le_ and le_ < ls_:
                messages.error(request, "Umumiy limit tugash sanasi boshlanishidan oldin bo'lmasin.")
                return _qayt()
            if ls_ != lim.start or le_ != lim.end:
                lim.start, lim.end = ls_, le_
                lim.save(update_fields=["start", "end"])
                sana_ozgardi = True
                messages.success(request, "Umumiy limit davri saqlandi.")

        # ---- Умумий ustunini SHU jadvaldan tahrirlash + yangi blok/qator ----
        # Admin — to'g'ridan-to'g'ri qo'llanadi; PTO — snab→PTO→dir→admin
        # zanjiriga LimitChangeRequest bo'lib ketadi (eski forma bilan bir xil).
        # limit_edits: [{id, name, unit, kind, note, bolim, masul, vol, price}] — mavjud
        # qator TO'LIQ tahrirlanadi (yangi qatorlar bilan bir xil); limit_del: [id, ...]
        # Proverchik o'z bosqichida — Умумий limit o'zgarishlari qabul qilinmaydi (faqat haftalik)
        lim_edits = [] if prov_bosqich else [e for e in (payload.get("limit_edits") or []) if isinstance(e, dict)]
        lim_new = [] if prov_bosqich else [e for e in (payload.get("limit_new") or []) if isinstance(e, dict)]
        lim_del = set()
        for x in ([] if prov_bosqich else payload.get("limit_del") or []):
            try:
                lim_del.add(int(x))
            except (TypeError, ValueError):
                pass
        if lim_del:
            _tolovli = list(LimitItem.objects.filter(id__in=lim_del, moliyalar__bekor=False)
                            .distinct().values_list("name", flat=True))
            if _tolovli:
                messages.error(request, "To'lov yozilgan qator(lar) o'chirilmaydi: «" + "», «".join(_tolovli[:5])
                               + "». Avval buxgalter to'lovni bekor qiladi (admin ruxsati bilan).")
                return _qayt()
        # QO'SHISH rejimi: qulf, lekin yangi qatorlar — zanjir orqali (tahrir/o'chirish yo'q)
        qosh_rejim = (not lim_edit_huquq) and lim_qosh_huquq and bool(lim_new)
        if qator_rejim:
            # Qator ruxsati: faqat ruxsat berilgan qatorlar tahrirlanadi / o'chiriladi
            _e0, _d0 = len(lim_edits), len(lim_del)
            lim_edits = [e for e in lim_edits if str(e.get("id") or "").isdigit() and int(e["id"]) in ruxsat_ids]
            lim_del = {d for d in lim_del if d in ruxsat_ids}
            if (_e0, _d0) != (len(lim_edits), len(lim_del)):
                messages.warning(request, "Ruxsat berilmagan qatorlar qulf — ularning o'zgarishi e'tiborga olinmadi.")
        if qosh_rejim:
            if lim_edits or lim_del:
                messages.warning(request, "Mavjud qatorlar qulf — ularning o'zgarishi e'tiborga olinmadi, "
                                          "faqat YANGI qatorlar zanjirga yuborildi.")
            lim_edits, lim_del = [], set()
        lim_ozgarish = bool(lim_edits or lim_new or lim_del)
        lim_ozgardi = sana_ozgardi
        if lim_ozgarish and (lim_edit_huquq or qosh_rejim):
            if lim.requests.filter(status__in=LIM_JARAYON).exists():
                messages.error(request, "Limit o'zgartirish so'rovi zanjirda turibdi — "
                                        "avval u yakunlansin, keyin Умумийni tahrirlaysiz.")
                return _qayt()
        if lim_ozgarish and not (lim_edit_huquq or qosh_rejim):
            messages.error(request, "Умумий limit tasdiqlangan (qulf) — tahrirlash uchun "
                                    "admin «Таҳрирга рухсат бериш»ni bosishi kerak.")
        # Admin ham «Занжирга юбориш»ни tanlasa — to'g'ridan emas, so'rov bo'lib ketadi
        admin_zanjir = bool(payload.get("lim_zanjir")) and is_admin(request.user)
        # Eski usulda (faqat summa) TASDIQLANGAN limit ham qulf qoidasiga bo'ysunadi:
        # admin ruxsat bermagan bo'lsa, uning tahriri ham to'g'ridan emas — zanjir orqali
        if is_admin(request.user) and limit_bor and not amaldagi_bor and not lim.tahrir_ruxsat:
            admin_zanjir = True
        if qosh_rejim:
            admin_zanjir = True   # qulfdagi limitga qo'shish — admin ham zanjir orqali
        edits, yangilar = {}, []
        qayta_nom = {}   # eski nom|bo'lim -> yangi {name, bolim, unit, kind} (admin to'g'ridan)
        if lim_ozgarish and (lim_edit_huquq or qosh_rejim):
            # Tozalash — xato bo'lsa hech narsa yozilmaydi
            for e in lim_edits:
                try:
                    eid = int(e.get("id"))
                except (TypeError, ValueError):
                    continue
                it, xato = _lj_qator(e)
                if xato:
                    messages.error(request, xato)
                    return _qayt()
                if it is not None:
                    edits[eid] = it
            for e in lim_new:
                it, xato = _lj_qator(e)
                if xato:
                    messages.error(request, xato)
                    return _qayt()
                if it is not None:
                    yangilar.append(it)
        lim_qoralama = bool(payload.get("lim_qoralama")) and not payload.get("lim_zanjir")
        if lim_ozgarish and (lim_edit_huquq or qosh_rejim) and lim_qoralama:
            # Yashil «Сақлаш»: Умумий o'zgarishlari (joriy tarkib + tahrir + yangi) ZANJIRGA
            # EMAS — QORALAMA bo'lib saqlanadi, keyin davom ettiriladi / yuboriladi
            t_items, t_sums = [], {k: Decimal("0") for k in KINDS}
            for li in lim.items.all().order_by("id"):
                if li.id in lim_del:
                    continue
                it = _lj_qator_dict(li)
                if li.id in edits:
                    edits[li.id]["asl_id"] = li.id
                    it = edits[li.id]
                t_items.append(it)
                if it["kind"] in t_sums:
                    t_sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
            for it in yangilar:
                it["asl_id"] = None
                t_items.append(it)
                if it["kind"] in t_sums:
                    t_sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
            if not t_items:
                messages.error(request, "Qoralama uchun kamida bitta qator kiriting.")
                return _qayt()
            _lj_qoralama_yoz(request, lim, t_items, t_sums)
            lim_ozgardi = True
            if payload.get("items"):
                # haftalik ham saqlanmoqda — o'sha ko'rinishda qolsin, lekin Умумий qayerdaligini aytamiz
                _qs = "?korinish=amaldagi"
                messages.info(request, "Умумий устундаги ўзгаришлар ҚОРАЛАМАга сақланди (жадвалда кўринмайди) — "
                                       "кўриш/давом эттириш учун тепадаги «📝 Қораламани очиш →» тугмасини босинг.")
        elif lim_ozgarish and (lim_edit_huquq or qosh_rejim) and (not is_admin(request.user) or admin_zanjir):
            # PTO/snab/direktor (yoki admin «Занжирга»): joriy tarkib + o'zgarishlar =
            # TAKLIF -> tasdiqlash zanjiri
            t_items, t_sums = [], {k: Decimal("0") for k in KINDS}
            ozgardi_soni = 0
            for li in lim.items.all().order_by("id"):
                if li.id in lim_del:
                    ozgardi_soni += 1
                    continue
                it = _lj_qator_dict(li)
                if li.id in edits:
                    edits[li.id]["asl_id"] = li.id
                    if edits[li.id] != it:
                        it = edits[li.id]
                        ozgardi_soni += 1
                t_items.append(it)
                if it["kind"] in t_sums:
                    t_sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
            for it in yangilar:
                it["asl_id"] = None
                t_items.append(it)
                if it["kind"] in t_sums:
                    t_sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
                ozgardi_soni += 1
            if not t_items:
                messages.error(request, "Kamida bitta limit qatori bo'lishi kerak.")
            elif not ozgardi_soni:
                messages.info(request, "Умумий limitda o'zgarish yo'q — so'rov yuborilmadi.")
            else:
                _st = _limit_boshlangich(p)
                with transaction.atomic():
                    req0 = LimitChangeRequest.objects.create(
                        project=p, limit=lim,
                        old_material=p.limit_material, old_labor=p.limit_labor,
                        old_machinery=p.limit_machinery, old_other=p.limit_other,
                        new_material=t_sums["material"], new_labor=t_sums["labor"],
                        new_machinery=t_sums["machinery"], new_other=t_sums["other"],
                        reason="Limit jadvalidan tahrir",
                        requested_by=request.user, status=_st,
                    )
                    LimitChangeItem.objects.bulk_create(
                        [LimitChangeItem(request=req0, **it) for it in t_items])
                    lim.items.filter(tahrir_ruxsat=True).update(tahrir_ruxsat=False)   # qator ruxsatlari ham bir martalik
                    if lim.tahrir_ruxsat:
                        # Admin ruxsati BIR MARTALIK — so'rov yuborilgach yopiladi
                        lim.tahrir_ruxsat = False
                        lim.save(update_fields=["tahrir_ruxsat"])
                paket = None if PAKET_YOQ else (req0, _st)   # haftalikka miqdor yozilgan bo'lsa — u ham shu bilan birga ketadi
                if PAKET_YOQ or not payload.get("items"):
                    messages.success(request, _limit_yubor_xabar(_st))
        elif lim_ozgarish and is_admin(request.user) and lim_edit_huquq:
            # Admin (va Проверчик bosqichidagi proverchik) — to'g'ridan-to'g'ri qo'llanadi
            qoladi = lim.items.exclude(id__in=lim_del).count() + len(yangilar)
            if qoladi == 0:
                messages.error(request, "Kamida bitta limit qatori qolishi kerak — o'chirilmadi.")
                return _qayt()
            with transaction.atomic():
                for li in lim.items.all().order_by("id"):
                    if li.id in lim_del:
                        if li.moliyalar.filter(bekor=False).exists():
                            continue   # to'lovli qator o'chirilmaydi (yuqorida xabar berilgan)
                        li.delete()
                        lim_ozgardi = True
                        continue
                    it = edits.get(li.id)
                    if it is not None:
                        it["asl_id"] = li.id
                    if it is not None and it != _lj_qator_dict(li):
                        eski = {"name": li.name, "bolim": li.bolim or "", "unit": li.unit or "", "kind": li.kind}
                        for f, v in it.items():
                            if f != "asl_id":
                                setattr(li, f, v)
                        li.save()
                        # Qayta nomlangan qatorga bog'liq haftalik qatorlar ham ergashadi;
                        # shu POSTdagi (eski nomli) haftalik qatorlar ham yangi nomga o'tadi
                        yangi_nom = {k: it[k] for k in ("name", "bolim", "unit", "kind")}
                        if hafta_qatorlarini_qayta_nomla(lim, eski, yangi_nom) is not None:
                            qayta_nom[_lj_key(eski["name"], eski["bolim"], eski["kind"])] = yangi_nom
                        lim_ozgardi = True
                if yangilar:
                    LimitItem.objects.bulk_create([LimitItem(project=p, limit=lim, **{k: v for k, v in it.items() if k != "asl_id"})
                                                   for it in yangilar])
                    lim_ozgardi = True
                if lim_ozgardi:
                    p.recompute_limits()
                    lim.items.filter(tahrir_ruxsat=True).update(tahrir_ruxsat=False)   # qator ruxsatlari ham bir martalik
                    if lim.tahrir_ruxsat:
                        lim.tahrir_ruxsat = False   # ruxsat bir martalik
                        lim.save(update_fields=["tahrir_ruxsat"])
            if lim_ozgardi:
                messages.success(request, "Умумий limit yangilandi.")

        # Qoldiq (tasdiqlanganlar bo'yicha) — server tomonda qayta tekshiramiz
        qoldiq = {}
        for li in lim.items.all():
            d = qoldiq.setdefault(_lj_key(li.name, li.bolim, li.kind),
                                  {"qty": Decimal("0"), "sum": Decimal("0"), "unit": li.unit, "nom": li.name, "kind": li.kind})
            d["qty"] += li.quantity - (li.boshlangich_qty or 0)
            d["sum"] += li.quantity * li.unit_price - (li.boshlangich_sum or 0)
        if taklif_view and taklif_obj is not None:
            # Hali tasdiqlanmagan taklif qatorlari — chegara sifatida ularning hajmi
            for it in taklif_obj.proposed_items.all():
                k_ = _lj_key(it.name, it.bolim, it.kind)
                if k_ not in qoldiq:
                    qoldiq[k_] = {"qty": it.quantity - (it.boshlangich_qty or 0),
                                  "sum": it.quantity * it.unit_price - (it.boshlangich_sum or 0),
                                  "unit": it.unit, "nom": it.name, "kind": it.kind}
        for w in haftalar:
            if w.status == "rejected" or (draft is not None and w.id == draft.id) or _ochiq_hafta(w):
                continue
            for it in w.items.all():
                k = _lj_key(it.name, it.bolim, it.kind)
                if k in qoldiq:
                    qoldiq[k]["qty"] -= it.quantity
                    qoldiq[k]["sum"] -= it.total

        valid_kind = set(KINDS_ALL)
        yangi_items, sorov, sorov_sum = [], {}, {}
        avans_yangi = []                      # (bolim, li|None, summa, izoh)
        li_map_ = {li.pk: li for li in lim.items.all()}
        blok_masul = {}
        for li in li_map_.values():
            b0 = (li.bolim or "").strip()
            if (li.masul or "").strip() and not blok_masul.get(b0):
                blok_masul[b0] = li.masul.strip()
        for row in payload.get("items") or []:
            if not isinstance(row, dict):
                continue
            if str(row.get("kind") or "") == "avans":
                # AVANS — alohida: miqdor 1, narx = summa; blok yoki aniq qatorga bog'lanadi
                a_sum = _to_dec(str(row.get("price") or row.get("sum") or "0")) or Decimal("0")
                if a_sum <= 0:
                    continue
                a_bolim = bolim_toza(row.get("bolim"))[:200]
                a_li = li_map_.get(int(row["avans_id"])) if str(row.get("avans_id") or "").isdigit() else None
                if a_li is not None:
                    a_bolim = (a_li.bolim or "").strip()
                avans_yangi.append((a_bolim, a_li, a_sum.quantize(Decimal("0.01")),
                                    " ".join(str(row.get("izoh") or "").split())[:500]))
                continue
            nm = " ".join(str(row.get("name") or "").split())[:300]
            if not nm:
                continue
            yn = qayta_nom.get(_lj_key(nm, bolim_toza(row.get("bolim")), str(row.get("kind") or "material")))
            if yn:
                row = dict(row, name=yn["name"], bolim=yn["bolim"], unit=yn["unit"], kind=yn["kind"])
                nm = yn["name"]
            q = _to_dec(str(row.get("qty") or "0")) or Decimal("0")
            pr = _to_dec(str(row.get("price") or "0")) or Decimal("0")
            # «NaN» / «Infinity» / haddan katta son — xabar bilan rad (aks holda 500 xatosi, audit M5)
            if not (q.is_finite() and pr.is_finite()) or q >= _LJ_CHEGARA or pr >= _LJ_CHEGARA:
                messages.error(request, f"«{nm}»: miqdor yoki narx noto'g'ri (son emas yoki juda katta) — saqlanmadi.")
                return _qayt()
            if q <= 0:
                continue
            # Narx MAJBURIY EMAS (2026-11-21, foydalanuvchi): material ombordan, texnika o'zimizniki
            # bo'lishi mumkin — faqat soni yoziladi, narx 0. Manfiy narx — xato.
            if pr < 0:
                messages.error(request, f"«{nm}»: narx manfiy bo'lmasin — saqlanmadi.")
                return _qayt()
            bolim = bolim_toza(row.get("bolim"))[:200]
            kind = str(row.get("kind") or "material")
            if kind not in valid_kind:
                kind = "material"
            yangi_items.append(WeeklyRequestItem(
                kind=kind, name=nm,
                unit=" ".join(str(row.get("unit") or "").split())[:50],
                quantity=q, unit_price=pr,
                note=" ".join(str(row.get("izoh") or "").split())[:500],
                bolim=bolim))
            k = _lj_key(nm, bolim, kind)
            sorov[k] = sorov.get(k, Decimal("0")) + q
            sorov_sum[k] = sorov_sum.get(k, Decimal("0")) + (q * pr)
        for a_bolim, a_li, a_sum, a_izoh in avans_yangi:
            yangi_items.append(WeeklyRequestItem(
                kind="avans", name=_avans_nom(a_bolim, blok_masul.get(a_bolim, ""), a_li),
                unit="сўм", quantity=Decimal("1"), unit_price=a_sum, note=a_izoh,
                bolim=a_bolim, avans_qator=a_li))
        # ---- AVANS NAZORATI: bajarilgan + so'ralgan + avans ≤ limit (blok va qator bo'yicha) ----
        _otkaz = lambda w: (w.status == "rejected" or (draft is not None and w.id == draft.id)
                            or _ochiq_hafta(w) or (ruxsat_hafta is not None and w.id == ruxsat_hafta.id))
        av_prev = _avans_yigindi(haftalar, _otkaz)
        av_blok_all, av_qator_all = dict(av_prev["blok"]), dict(av_prev["qator"])
        for a_bolim, a_li, a_sum, _ in avans_yangi:
            if a_li is not None:
                av_qator_all[a_li.pk] = av_qator_all.get(a_li.pk, Decimal("0")) + a_sum
            else:
                av_blok_all[a_bolim] = av_blok_all.get(a_bolim, Decimal("0")) + a_sum
        if av_blok_all or av_qator_all:
            T_blok, F_blok, R_blok, T_row, F_row, R_row = {}, {}, {}, {}, {}, {}
            for li in li_map_.values():
                b0 = (li.bolim or "").strip()
                k0 = _lj_key(li.name, li.bolim, li.kind)
                T_blok[b0] = T_blok.get(b0, Decimal("0")) + li.total
                T_row[li.pk] = li.total
                F_row[li.pk] = (li.boshlangich_sum or Decimal("0"))
                F_blok[b0] = F_blok.get(b0, Decimal("0")) + F_row[li.pk]
            for w in haftalar:
                if _otkaz(w):
                    continue
                for it in w.items.all():
                    if it.kind == "avans":
                        continue
                    b0 = (it.bolim or "").strip()
                    if b0 in T_blok:
                        F_blok[b0] = F_blok.get(b0, Decimal("0")) + it.total
                    for li in li_map_.values():
                        if _lj_key(li.name, li.bolim, li.kind) == _lj_key(it.name, it.bolim, it.kind):
                            F_row[li.pk] = F_row.get(li.pk, Decimal("0")) + it.total
                            break
            for y in yangi_items:
                if y.kind == "avans":
                    continue
                b0 = (y.bolim or "").strip()
                if b0 in T_blok:
                    R_blok[b0] = R_blok.get(b0, Decimal("0")) + y.total
                for li in li_map_.values():
                    if _lj_key(li.name, li.bolim, li.kind) == _lj_key(y.name, y.bolim, y.kind):
                        R_row[li.pk] = R_row.get(li.pk, Decimal("0")) + y.total
                        break
            # qator bo'yicha
            for li_id, av in av_qator_all.items():
                if av <= 0 or li_id not in T_row:
                    continue
                jami = F_row.get(li_id, Decimal("0")) + R_row.get(li_id, Decimal("0")) + av
                if jami > T_row[li_id] + Decimal("0.5"):
                    li = li_map_[li_id]
                    mumkin = T_row[li_id] - F_row.get(li_id, Decimal("0")) - av
                    messages.error(request,
                        f"«{li.name}»: аванс {_money(av)} берилган — бажарилган + сўралган + аванс "
                        f"({_money(jami)}) қатор лимитидан ({_money(T_row[li_id])}) ортиқ. "
                        f"Кўпи билан {_money(max(mumkin, Decimal('0')))} ёзиш мумкин. Сақланмади.")
                    return _qayt()
            # blok bo'yicha (qatorga bog'langan avanslar ham shu blokka kiradi)
            blok_av = dict(av_blok_all)
            for li_id, av in av_qator_all.items():
                li = li_map_.get(li_id)
                if li is not None:
                    b0 = (li.bolim or "").strip()
                    blok_av[b0] = blok_av.get(b0, Decimal("0")) + av
            for b0, av in blok_av.items():
                if av <= 0:
                    continue
                if b0 not in T_blok:
                    messages.error(request, f"«{b0 or 'блок'}» блоки умумий лимитда йўқ — аванс ёзилмади.")
                    return _qayt()
                jami = F_blok.get(b0, Decimal("0")) + R_blok.get(b0, Decimal("0")) + av
                if jami > T_blok[b0] + Decimal("0.5"):
                    mumkin = T_blok[b0] - F_blok.get(b0, Decimal("0")) - av
                    messages.error(request,
                        f"«{b0 or 'Бўлимсиз'}» блоки: аванс {_money(av)} билан бажарилган + сўралган "
                        f"({_money(jami)}) блок лимитидан ({_money(T_blok[b0])}) ортиқ. "
                        f"Кўпи билан {_money(max(mumkin, Decimal('0')))} ёзиш мумкин. Сақланмади.")
                    return _qayt()
        # Qolgandan oshmasin (shu sahifaning qat'iy nazorati)
        for k, jq in sorov.items():
            d = qoldiq.get(k)
            if d is None:
                continue
            if d.get("kind") == "avans":
                # Avans — SUMMA bo'yicha (bo'lib-bo'lib beriladi: miqdor 1 bo'lsa ham)
                js = sorov_sum.get(k, Decimal("0"))
                if js > d["sum"] + Decimal("0.01"):
                    messages.error(request,
                        f"«{d['nom']}» (avans): so'ralgan summa {_money(js)} — qolgan "
                        f"{_money(d['sum'])} dan ORTIQ. Saqlanmadi.")
                    return _qayt()
            elif jq > d["qty"] + Decimal("0.001"):
                messages.error(request,
                    f"«{d['nom']}»: so'ralgan {_qty(jq)} {d['unit']} — qolgan "
                    f"{_qty(d['qty'])} {d['unit']} dan ORTIQ. Saqlanmadi.")
                return _qayt()
        # ---- QATOR SUMMASI (2026-11-26, foydalanuvchi qarori): haftalik narx limit narxidan qimmat bo'lsa
        # XATO EMAS, lekin har bir ish turi (qator) o'z umumiy limit SUMMASIDAN oshmasin:
        # boshlang'ich + rad etilmagan haftaliklar + shu hafta ≤ qator summasi. Bir qator boshqasiga
        # ta'sir qilmaydi. Limit narxi 0 (narxlanmagan) qator — summa chegarasi yo'q. Admin — ogohlantirish bilan.
        T_q, F_q, nom_q = {}, {}, {}
        for li in li_map_.values():
            if li.kind == "avans":
                continue
            k0 = _lj_key(li.name, li.bolim, li.kind)
            T_q[k0] = T_q.get(k0, Decimal("0")) + li.total
            F_q[k0] = F_q.get(k0, Decimal("0")) + (li.boshlangich_sum or Decimal("0"))
            nom_q[k0] = li.name + (f" ({li.bolim})" if (li.bolim or "").strip() else "")
        for w in haftalar:
            if _otkaz(w):
                continue
            for it in w.items.all():
                k0 = _lj_key(it.name, it.bolim, it.kind)
                if k0 in F_q:
                    F_q[k0] += it.total
        R_q = {}
        for y in yangi_items:
            k0 = _lj_key(y.name, y.bolim, y.kind)
            if k0 in T_q:
                R_q[k0] = R_q.get(k0, Decimal("0")) + y.total
        _oshgan_q = []
        for k0, r0 in R_q.items():
            if r0 > 0 and T_q[k0] > 0 and F_q[k0] + r0 > T_q[k0] + Decimal("0.5"):
                _oshgan_q.append(f"«{nom_q[k0]}»: қатор суммаси {_money(T_q[k0])} — бажарилган {_money(F_q[k0])} + "
                                 f"шу ҳафта {_money(r0)} = {_money(F_q[k0] + r0)}, {_money(F_q[k0] + r0 - T_q[k0])} ортиқ. "
                                 f"Кўпи билан {_money(max(T_q[k0] - F_q[k0], Decimal('0')))} ёзиш мумкин")
        if _oshgan_q:
            if not request.user.is_superuser:
                messages.error(request, "; ".join(_oshgan_q) + ". Сақланмади.")
                return _qayt()
            messages.warning(request, "ДИҚҚАТ (админ): " + "; ".join(_oshgan_q))
        # PAKET (2026-12-10): «Юбориш» bosilganda limit QORALAMASI bo'lsa — haftalik u bilan BIRGA ketadi
        paket_q = None
        if (paket is None and payload.get("action") == "submit" and ruxsat_hafta is None
                and (not PAKET_YOQ or "bosqich" in payload)):
            paket_q = lim.requests.filter(status="draft").order_by("-id").first()
            if paket_q is not None and not paket_q.proposed_items.exists():
                paket_q = None
            if paket_q is not None and not _lj_taklif_huquq(request.user, paket_q):
                paket_q = None
        if not yangi_items:
            if paket is not None:
                messages.success(request, _limit_yubor_xabar(paket[1]))   # haftalikda miqdor yo'q — faqat limit
                return _qayt()
            if paket_q is not None:
                return _lj_qoralama_amal(request, lim, "send", bosqich=str(payload.get("bosqich") or ""))   # haftasiz — faqat limit
            if (lim_ozgardi or lim_ozgarish) and payload.get("action") != "submit":
                # Faqat Умумий tahrirlandi (natija xabari yuqorida) — haftalikka tegilmaydi
                return _qayt()
            if payload.get("action") == "submit" or ruxsat_hafta is not None or draft is None:
                messages.error(request, "Kamida bitta qatorga miqdor kiriting.")
                return _qayt()
            # BO'SH qoralama saqlanadi (foydalanuvchi talabi, 2026-10-24): barcha qatorlar o'chadi,
            # hafta qoralama bo'lib qoladi — keyin to'ldiriladi yoki o'chiriladi
            with transaction.atomic():
                draft.items.all().delete()
                draft.edited_by, draft.edited_at = request.user, _tz_now()
                draft.save(update_fields=["edited_by", "edited_at"])
                if ws_ and we_:          # faqat_limit rejimida sanalar o'qilmagan bo'lishi mumkin
                    draft.week_start, draft.week_end = ws_, we_
                    draft.save(update_fields=["week_start", "week_end"])
                _paket_bogla(lim)
            messages.success(request, "Qoralama bo'sh saqlandi — barcha qatorlari o'chirildi (0 qator).")
            return _qayt()

        if ruxsat_hafta is not None:
            # YOPIQ haftani (admin ruxsati bilan) tahrirlash: qatorlar O'RNIDA yangilanadi —
            # to'lov yozilgan qator o'chirilmaydi/kamaytirilmaydi; status o'zgarmaydi
            if ruxsat_hafta.status == WeeklyRequest.Status.APPROVED:
                # Tasdiqlangan hafta summasi O'SSA — tur bo'yicha limit tekshiriladi (qayta tasdiq yo'q,
                # shuning uchun limitdan oshirib bo'lmaydi). Faqat admin ongli ravishda oshira oladi.
                _eski_k = _items_by_kind([i for i in ruxsat_hafta.items.all() if i.kind in KINDS])
                _yangi_k = _items_by_kind([i for i in yangi_items if i.kind in KINDS])
                _oshgan = []
                for _k in KINDS:
                    if _yangi_k[_k] > _eski_k[_k]:
                        _oshgan += _limit_oshish(ruxsat_hafta.limit or lim, {_k: _yangi_k[_k]},
                                                 exclude_request_id=ruxsat_hafta.id)
                if _oshgan and not request.user.is_superuser:
                    messages.error(request, "Tasdiqlangan hafta summasi limitdan oshadi — saqlanmadi. "
                                            + "; ".join(_oshgan) + ". Limitni oshiring yoki admin tahrirlasin.")
                    return _qayt()
                if _oshgan:
                    messages.warning(request, "DIQQAT: tahrirdan keyin sarf limitdan oshdi — " + "; ".join(_oshgan))
            xato = _hafta_qatorlarini_yangila(ruxsat_hafta, yangi_items, ws_, we_, request.user)
            if xato:
                messages.error(request, xato)
            else:
                messages.success(request, f"{ruxsat_hafta.week_start:%d.%m}–{ruxsat_hafta.week_end:%d.%m} "
                                          f"haftasi tahrirlandi ({len(yangi_items)} qator). Ruxsat yopildi.")
            return _qayt()
        _lt_ok, _lt_sabab = _limit_tasdiq_holati(lim)
        lim_yubor_keyin = None
        if paket_q is not None:
            if lim.requests.filter(status__in=LIM_JARAYON).exists():
                messages.error(request, "Limit so'rovi zanjirda turibdi — avval u yakunlansin.")
                return _qayt()
            payload["action"] = "save"
            paket = (paket_q, _limit_boshlangich(p))
            _tanl = str(payload.get("bosqich") or "")
            if _tanl and is_admin(request.user) and _tanl in LIM_JARAYON:
                paket = (paket_q, _tanl)       # admin zanjirni istalgan bosqichdan boshlaydi
            if PAKET_YOQ:
                lim_yubor_keyin, paket = _tanl, None   # haftalik qoralama saqlanadi, limit alohida zanjirga
        elif (not PAKET_YOQ and paket is None and payload.get("action") == "submit" and lim_pend_obj is not None
              and lim_pend_obj.status in LIM_JARAYON):
            # Limit so'rovi ALLAQACHON zanjirda (2026-12-10, foydalanuvchi qarori «жорий босқичга»): hafta
            # o'sha so'rov turgan bosqichga qo'shiladi va keyingi bosqichlardan u bilan BIRGA o'tadi
            paket = (lim_pend_obj, lim_pend_obj.status)
            payload["action"] = "save"
        elif payload.get("action") == "submit" and not _lt_ok:
            payload["action"] = "save"
            messages.warning(request, f"{_lt_sabab} — ҳафталик кейинги фойдаланувчига ЮБОРИЛМАДИ, "
                                      "фақат қоралама бўлиб сақланди. Умумий лимит тўлиқ тасдиқлангач юборинг.")
        with transaction.atomic():
            if draft is None:
                draft = WeeklyRequest.objects.create(
                    project=p, limit=lim, week_start=ws_, week_end=we_,
                    status="draft", created_by=request.user,
                    edited_by=request.user, edited_at=_tz_now())
            else:
                draft.week_start, draft.week_end = ws_, we_
                draft.edited_by, draft.edited_at = request.user, _tz_now()
                draft.save(update_fields=["week_start", "week_end", "edited_by", "edited_at"])
                draft.items.all().delete()   # qoralama — unga to'lov yozilmaydi
            for it in yangi_items:
                it.request = draft
            WeeklyRequestItem.objects.bulk_create(yangi_items)
            _paket_bogla(lim)
            if paket is not None:
                if paket[0].status == "draft":
                    _lj_qoralama_yubor(request, lim, paket[0], paket[1])
                _paket_hafta_yubor(lim, paket[0], paket[1], wk=draft)
            elif payload.get("action") == "submit":
                draft.status = _wk_keyingi(p, "draft")
                draft.save(update_fields=["status"])
        if paket is not None:
            messages.success(request, _paket_xabar(request, draft, paket[1]))
        elif payload.get("action") == "submit":
            _hamkasbga_xabar(request, draft, "draft",
                             f"✓ {p.code} — {draft.week_start:%d.%m}–{draft.week_end:%d.%m} haftalik so'rovini "
                             f"{_kim(request.user)} yubordi — sizdan amal kerak emas.")
            _xb = _wk_xabar(request, draft, draft.status,
                            f"📋 {p.code} — {draft.week_start:%d.%m}–{draft.week_end:%d.%m} haftalik so'rovi "
                            f"sizga keldi ({WK_BOSQICH_NOM.get(draft.status, draft.status)} bosqichi). Yubordi: {_kim(request.user)}.")
            messages.success(request, f"Hafta yopildi — so'rov {WK_BOSQICH_NOM.get(draft.status, draft.status)}ga yuborildi." + _xb)
        else:
            messages.success(request, f"Qoralama saqlandi ({len(yangi_items)} qator).")
        if lim_yubor_keyin is not None:
            return _lj_qoralama_amal(request, lim, "send", bosqich=lim_yubor_keyin)
        return _qayt()

    # ---------- GET ----------
    # Fakt nom+bo'lim kesimida: yozilgan haftalik = olingan (rad etilgandan tashqari
    # hammasi); hozirgi QORALAMA hafta jadvalda jonli qo'shiladi (serverda emas)
    fakt = {}
    fakt_tas = {}         # фақат admin тасдиқлаган ҳафталар — «Бажарилган» устуни
    for w in haftalar:
        if w.status == "rejected" or (draft is not None and w.id == draft.id) or _ochiq_hafta(w):
            continue
        for it in w.items.all():
            if it.kind == "avans":
                continue          # avans — bajarilgan emas, alohida (av_fakt)
            k = _lj_key(it.name, it.bolim, it.kind)
            for m_ in ((fakt, fakt_tas) if w.status == "approved" else (fakt,)):
                d = m_.setdefault(k, {"qty": Decimal("0"), "sum": Decimal("0")})
                d["qty"] += it.quantity
                d["sum"] += it.total
    _av = _avans_yigindi(haftalar, lambda w: (w.status == "rejected" or (draft is not None and w.id == draft.id)
                                             or _ochiq_hafta(w)))
    av_fakt = {"blok": {b: float(v) for b, v in _av["blok"].items()},
               "qator": {str(i): float(v) for i, v in _av["qator"].items()}}

    # Limit qatorlari bo'lim guruhlari bilan (fakt taqsimoti — _lj_guruhlar ichida).
    # TAKLIF ko'rinishida amaldagi limit o'rniga ZANJIRDAGI taklif qatorlari chiqadi.
    taklif_json, taklif_ochirilgan = None, []
    taklif_keys, taklif_tarix = set(), []
    if taklif_view:
        guruhlar = _lj_guruhlar(taklif_obj.proposed_items.all().order_by("id"), fakt, fakt_tas)
        # O'zgarishlar tarixi (2026-12-08): qator ustida 📜, pastda to'liq ro'yxat
        taklif_tarix = list(taklif_obj.tarix.select_related("user")) if taklif_obj.status in LIM_JARAYON else []
        _tq, _oiz = {}, {}
        for t in reversed(taklif_tarix):          # eski -> yangi tartibda
            _tq.setdefault(t.kalit, []).append(_lj_tarix_matn(t))
            if t.amal in ("ozgardi", "qoshildi"):
                # Qator ostida: kim o'zgartirdi va izohi (2026-12-14) — izoh yozilmasa ism turadi
                _oiz.setdefault(t.kalit, []).append({
                    "kim": _kim(t.user) if t.user_id else "—", "bosqich": LIM_BOSQICH_NOMI.get(t.bosqich, t.bosqich),
                    "tafsil": t.tafsil, "izoh": t.izoh})
        for g in guruhlar:
            for r in g["rows"]:
                if r["key"] in _tq:
                    r["tarix"] = "\n".join(_tq[r["key"]])
                if r["key"] in _oiz:
                    r["oiz"] = _oiz[r["key"]][-3:]
        if amaldagi_bor:
            # Amaldagi limitdan farqi: yangi / o'zgargan / o'chirilayotgan qatorlar.
            # Tasdiq (limit_qatorlarini_qolla) qatorni ASL_ID bo'yicha bog'laydi — farq ham shunday
            # hisoblanadi. Avval nom+bo'lim kaliti bilan solishtirilardi: nomi/bloki o'zgargan qator
            # «Ўчирилаётган» bo'lib ko'rinardi, aslida tasdiqda u o'rnida yangilanadi (2026-12-01).
            joriy = {li.pk: li for li in lim.items.all().order_by("id")}
            t_asl = set()
            for g in guruhlar:
                for r in g["rows"]:
                    j = joriy.get(r.get("asl"))
                    if j is None:
                        r["ozg"] = "yangi"
                        continue
                    t_asl.add(j.pk)
                    if ((float(j.quantity), float(j.unit_price)) != (r["vol"], r["price"])
                            or _lj_key(j.name, j.bolim, j.kind) != r["key"]):
                        r["ozg"] = "ozgardi"
            taklif_ochirilgan = [li.name for pk0, li in joriy.items()
                                 if pk0 not in t_asl and not tolovli_limit_qatori(li)]
        if taklif_huquq:
            # Bosqich egasi — qatorlar JS tomonda to'liq tahrirlanadigan bloklar bo'ladi
            taklif_json = [{
                "bolim": g["bolim"], "masul": g["masul"],
                "rows": [{"name": r["name"], "unit": r["unit"], "kind": r["kind"],
                          "vol": r["vol"], "price": r["price"], "izoh": r["izoh"],
                          "asl": r.get("asl"), "tid": r.get("id"), "bq": r["bq"], "bs": r["bs"], "sana": r.get("sana", ""),
                          "fq": r["wq"], "fs": r["ws"], "tf": r.get("tf") or [], "ozg": r.get("ozg", ""), "tarix": r.get("tarix", ""),
                          "oiz": r.get("oiz") or []} for r in g["rows"]],
            } for g in guruhlar]
            # Haftalik qatorlar taklif qatorlariga KALIT bo'yicha bog'lanadi (aks holda ular
            # «Лимитда йўқ ишлар»ga ham tushib, jadvalda ikki marta chiqib/saqlanib qolardi)
            taklif_keys = {r["key"] for g in guruhlar for r in g["rows"]}
            guruhlar = []
    else:
        guruhlar = _lj_guruhlar(lim.items.all().order_by("id"), fakt, fakt_tas)

    limit_keys = {r["key"] for g in guruhlar for r in g["rows"]} | taklif_keys

    # Hafta tablari ma'lumoti (JSONga)
    hafta_data = []
    for i, w in enumerate(haftalar, start=1):
        items_map, boshqa, avans_ = {}, [], []
        for it in w.items.all():
            if it.kind == "avans":
                avans_.append({"qator": it.avans_qator_id, "name": it.name, "bolim": (it.bolim or "").strip(),
                               "sum": float(it.total), "izoh": it.note or ""})
                continue
            k = _lj_key(it.name, it.bolim, it.kind)
            row = {"qty": float(it.quantity), "price": float(it.unit_price),
                   "sum": float(it.total), "izoh": it.note or "",
                   "name": it.name, "bolim": it.bolim or "",
                   "unit": it.unit or "", "kind": it.kind}
            if k in limit_keys:
                items_map.setdefault(k, []).append(row)
            else:
                boshqa.append(row)
        from django.utils.timezone import localtime as _lt0
        hafta_data.append({
            "id": w.id, "raqam": i,
            "sana": f"{w.week_start:%d.%m}-{w.week_end:%d.%m.%Y}",
            "ws": w.week_start.isoformat(), "we": w.week_end.isoformat(),
            "status": w.status, "locked": w.status != "draft" and not _ochiq_hafta(w),
            "ruxsat": bool(_ochiq_hafta(w)), "egasi": w.id in egasi_ids,
            "number": w.number or "", "items": items_map, "boshqa": boshqa, "avans": avans_,
            # Zanjir holati banneri uchun imzolar
            "kiritdi": _kim(w.created_by) if w.created_by_id else "",
            "kiritdi_at": f"{_lt0(w.created_at):%d.%m %H:%M}" if w.created_at else "",
            "snab_by": _kim(w.snab_by) if w.snab_by_id else "",
            "pto2_by": _kim(w.pto2_by) if w.pto2_by_id else "",
            "dir_by": _kim(w.director_by) if w.director_by_id else "",
            "dir_at": f"{_lt0(w.director_at):%d.%m %H:%M}" if w.director_at else "",
            "prov_by": _kim(w.prov_by) if w.prov_by_id else "",
            "adm_by": _kim(w.approved_by) if w.approved_by_id else "",
            "adm_at": f"{_lt0(w.approved_at):%d.%m %H:%M}" if w.approved_at else "",
            "qaytarish": (w.reject_note or "") if (w.reject_note or "").startswith("↩") and w.status != "approved" else "",
            # PAKET (2026-12-10): umumiy limit so'rovi bilan birga zanjirda — amallar limit kartasida
            "paket": bool(not PAKET_YOQ and w.paket_limit_id and w.paket_limit.status in LIM_JARAYON),
        })

    # Yangi hafta uchun taklif sanalar
    if haftalar:
        oxirgi = max(w.week_end for w in haftalar)
        t_ws = oxirgi + datetime.timedelta(days=1)
    else:
        t_ws = datetime.date.today()
    t_we = t_ws + datetime.timedelta(days=6)

    # UMUMIY LIMIT zanjir holati — sahifa tepasida doim ko'rinadi
    from django.utils.timezone import localtime as _lt1

    def _v(dt):
        return f"{_lt1(dt):%d.%m %H:%M}" if dt else ""

    lim_holat = None
    if lim_pend_obj:
        r0 = lim_pend_obj
        # Bosqichlar TARTIB bo'yicha: joriy bosqichdan KEYINGILARI — hali kutilmoqda
        # (orqaga qaytarilgan bo'lsa, ilgari imzolangan bo'lsa ham kulrang)
        TARTIB = ["snab", "pto2", "dir", "prov", "adm"]
        joriy_i = TARTIB.index(r0.status) if r0.status in TARTIB else -1
        steps = [{"nom": "ПТО киритди", "holat": "ok",
                  "kim": r0.requested_by.username if r0.requested_by_id else "",
                  "vaqt": _v(r0.created_at)}]
        BOSQ = [("snab", "Снабжение нархлади", "СНАБЖЕНИЕ нархлашида", r0.snab_by, r0.snab_at),
                ("pto2", "ПТО хулосаси", "ПТО хулосасида", r0.pto2_by, r0.pto2_at),
                ("dir", "Директор", "ДИРЕКТОР тасдиғида", r0.director_by, r0.director_at),
                ("prov", "Проверчик", "ПРОВЕРЧИК текширувида", r0.prov_by, r0.prov_at),
                ("adm", "Админ", "АДМИН тасдиғида", None, None)]
        prov_bor = _prov_bor(p.firma) or bool(r0.prov_by_id)
        for st_, ok_nom, kut_nom, kim, vaqt in BOSQ:
            i_ = TARTIB.index(st_)
            if i_ < joriy_i and (kim is not None or st_ == "pto2"):
                steps.append({"nom": ok_nom, "holat": "ok",
                              "kim": kim.username if kim else "", "vaqt": _v(vaqt)})
            elif i_ == joriy_i:
                steps.append({"nom": kut_nom, "holat": "joriy", "kim": "", "vaqt": ""})
            elif i_ > joriy_i:
                steps.append({"nom": ok_nom, "holat": "keyin", "kim": "", "vaqt": ""})
        lim_holat = {"mode": "pending", "steps": steps,
                     # orqaga qaytarilgan bo'lsa — sababi bannerda
                     "qaytarish": (r0.decision_note or "")
                     if (r0.decision_note or "").startswith("↩") else ""}
        from .roles import is_snab as _is_snab0, is_prov as _is_prov_u, is_asosiy_prov as _asos_prov_u
        # Shu bosqich egasi jadvalning O'ZIDA oldinga o'tkazadi yoki ORQAGA qaytaradi
        _u, _st = request.user, r0.status
        _dir_actor = (is_director(_u) and not _u.is_superuser) or _asosiy_adm(_u)
        _amal = None
        if _st == "snab" and (_is_snab0(_u) or is_admin(_u)):
            _amal = {"oldinga": ("snab_return", "✓ Нархланди — ПТОга юбориш"), "orqaga": [("draft", "ПТОга (қоралама)")]}
        elif _st == "pto2" and (is_pto(_u) or is_admin(_u)):
            _amal = {"oldinga": ("pto_send_dir", "▶ Директорга юбориш"),
                     "orqaga": [("snab", "Снабжениега")]}
        elif _st == "dir" and _dir_actor:
            _amal = {"oldinga": ("dir_approve", "✓ Тасдиқлаш (директор) — проверчикга"),
                     "orqaga": [("pto2", "ПТО хулосасига")]}
        elif _st == "prov" and (_asos_prov_u(_u) or is_admin(_u)):
            _amal = {"oldinga": ("prov_approve", "✓ Текширилди — админга"),
                     # 2026-12-19: proverchik PTO 1-bosqichigacha qaytaradi (adminga o'tgach — yo'q)
                     "orqaga": [("dir", "Директорга"), ("pto2", "ПТО хулосасига"), ("snab", "Снабжениега"),
                                ("draft", "ПТОга (1-босқич — қоралама)")]}
        elif _st == "adm" and is_admin(_u):
            _amal = {"oldinga": ("approve", "✓ Тасдиқлаш (админ)"),
                     "orqaga": [("pto2", "ПТОга"), ("dir", "Директорга")]}
        if _amal and is_admin(_u):
            # Admin — snab / PTO / direktor / proverchikning istalganiga qaytaradi (joriy bosqichdan tashqari)
            _amal["orqaga"] = [("draft", "ПТОга (1-босқич — қоралама)")] + [
                (k, n) for k, n in (("snab", "Снабжениега"), ("pto2", "ПТО хулосасига"), ("dir", "Директорга"), ("prov", "Проверчикга"), ("adm", "Админга"))
                if k != _st]
        if _amal:
            _amal["id"] = r0.id
            _qj = _lim_qaytgan_joy(r0)
            if _qj:
                _amal["qaytgan"] = (_qj, LIM_BOSQICH_NOMI.get(_qj, _qj))
        lim_holat["amal"] = _amal
    else:
        oxt = (lim.requests.filter(status="approved")
               .order_by("-decided_at", "-id").first())
        if oxt:
            lim_holat = {"mode": "ok",
                         "kim": oxt.decided_by.username if oxt.decided_by_id else "admin",
                         "vaqt": _v(oxt.decided_at)}
        elif limit_bor:
            lim_holat = {"mode": "ok", "kim": "тўғридан киритилган", "vaqt": ""}
    # Eski usul: faqat SUMMA kiritilgan (qatorsiz) limit — jadvalda ogohlantirish chiqadi
    eski_sum = None
    if limit_bor and not amaldagi_bor:
        eski_sum = [(nom, _money(v)) for nom, v in (
            ("Материал", p.limit_material), ("Иш ҳақи", p.limit_labor),
            ("Машина части", p.limit_machinery), ("Кўзда тутилмаган", p.limit_other),
        ) if v]
    # Taklif qatorsiz (eski usuldagi, faqat summali) so'rov bo'lsa — summasi ko'rsatiladi
    taklif_sum = (_money(lim_pend_obj.new_total)
                  if lim_pend_obj and not taklif_bor else "")
    qoralama = None
    if qoralama_obj:
        qoralama = {"kim": qoralama_obj.requested_by.username if qoralama_obj.requested_by_id else "",
                    "vaqt": _v(qoralama_obj.edited_at or qoralama_obj.created_at),
                    "soni": qoralama_obj.proposed_items.count(),
                    "qaytarildi": (qoralama_obj.decision_note
                                   if (qoralama_obj.decision_note or "").startswith("↩ 1-BOSQICH") else ""),
                    "huquq": taklif_huquq, "apply": is_admin(request.user) and taklif_huquq,
                    "farq": _taklif_farq_soni(qoralama_obj, lim)}
    # ---- Sahifa tepasidagi KARTALAR: zanjir qadamlari, keyingi qabul qiluvchi, holat ----
    _ism = _kim

    def _rol_user(rol, firma_boyicha=False):
        from django.contrib.auth import get_user_model
        qs_ = get_user_model().objects.filter(is_active=True, profile__role=rol)
        qs_ = qs_.filter(profile__firma=p.firma) if firma_boyicha else qs_.filter(profile__projects=p)
        return qs_.order_by("username").first()

    _nomlar = [("pto", "ПТО"), ("snab", "Снабжения"), ("pto2", "ПТО хулосаси"),
               ("dir", "Директор"), ("prov", "Проверчик"), ("adm", "Админ")]
    # Zanjir DOIM to'liq ko'rsatiladi (foydalanuvchi talabi): ПТО → Снабжения → ПТО хулосаси →
    # Директор → Проверчик → Админ; xodimi yo'q bosqich o'tkazib yuborilsa ham qadam ko'rinadi
    _tartib = [k for k, _ in _nomlar]
    lj_qadamlar, lj_pill, lj_keyingi = [], None, ""
    _oxt = (lim.requests.filter(status="approved").order_by("-decided_at", "-id").first())
    if lim_pend_obj:
        r0_ = lim_pend_obj
        meta = {"pto": (_ism(r0_.requested_by), _v(r0_.created_at)),
                "snab": (_ism(r0_.snab_by), _v(r0_.snab_at)),
                "pto2": (_ism(r0_.pto2_by), _v(r0_.pto2_at)),
                "dir": (_ism(r0_.director_by), _v(r0_.director_at)),
                "prov": (_ism(r0_.prov_by), _v(r0_.prov_at)), "adm": ("", "")}
        ji = _tartib.index(r0_.status) if r0_.status in _tartib else len(_tartib)
        for i_, (k, n) in enumerate(_nomlar):
            holat = "ok" if i_ < ji else ("joriy" if i_ == ji else "keyin")
            kim, vaqt = meta.get(k, ("", ""))
            # Xodimi yo'q bosqich (snabjeniye/proverchik biriktirilmagan) o'tkazib yuborilgan — «✓ bajarildi»
            # emas, «ўтказилди» ko'rinsin (2026-11-27: PTO yuborganda «birdan direktorga o'tdi» deb o'yladi)
            if holat == "ok" and ((k == "snab" and not r0_.snab_by_id)
                                  or (k == "pto2" and not r0_.pto2_by_id and not r0_.snab_by_id)
                                  or (k == "prov" and not r0_.prov_by_id)):
                holat, kim, vaqt = "otkaz", "ўтказилди", ""
            lj_qadamlar.append({"nom": n, "holat": holat, "kim": kim if holat in ("ok", "otkaz") else "",
                                "vaqt": vaqt if holat == "ok" else ""})
        _jnom = dict(_nomlar).get(r0_.status, r0_.get_status_display())
        lj_pill = {"tur": "chain", "matn": "Занжирда · " + _jnom}
        if ji + 1 < len(_tartib):
            k2 = _tartib[ji + 1]
            u2 = (_rol_user("snab") if k2 == "snab" else r0_.requested_by if k2 == "pto2"
                  else _rol_user("director", True) if k2 == "dir" else None)
            if k2 == "prov":
                _pn = ", ".join(u.username for u in _provlar())
                lj_keyingi = "Проверчик" + (" · " + _pn if _pn else "")
            else:
                lj_keyingi = dict(_nomlar)[k2] + (" · " + _ism(u2) if u2 else "")
    else:
        for k, n in _nomlar:
            lj_qadamlar.append({"nom": n, "holat": "keyin", "kim": "", "vaqt": ""})
        if qoralama_obj:
            lj_qadamlar[0]["holat"] = "joriy"
            meniki = (qoralama_obj.requested_by_id == request.user.id
                      or (qoralama_obj.requested_by_id and not qoralama_obj.requested_by.is_active))
            lj_pill = {"tur": "draft", "matn": "Қоралама сизда" if meniki else "Қоралама · " + _ism(qoralama_obj.requested_by)}
        elif _oxt or limit_bor:
            for q_ in lj_qadamlar:
                q_["holat"] = "ok"
            if _oxt:
                lj_qadamlar[0]["kim"], lj_qadamlar[0]["vaqt"] = _ism(_oxt.requested_by), _v(_oxt.created_at)
                lj_qadamlar[-1]["kim"], lj_qadamlar[-1]["vaqt"] = (_ism(_oxt.decided_by) or "admin"), _v(_oxt.decided_at)
            lj_pill = {"tur": "ok", "matn": "Тасдиқланган"}
        else:
            lj_qadamlar[0]["holat"] = "joriy"
            lj_pill = {"tur": "none", "matn": "Лимит киритилмаган"}
        k1 = _limit_boshlangich(p)
        u1 = _rol_user("snab") if k1 == "snab" else _rol_user("director", True)
        lj_keyingi = ("Снабжения" if k1 == "snab" else "Директор") + (" · " + _ism(u1) if u1 else "")
    if amaldagi_rejim or (not lim_pend_obj and not qoralama_obj):
        # Oxirgi TASDIQLANGAN so'rov zanjiri — hammasi ✓ (imzolar o'sha so'rovdan)
        if amaldagi_rejim:
            lj_qadamlar = []
        if _oxt or limit_bor:
            lj_qadamlar = []
            _m = ({"pto": (_ism(_oxt.requested_by), _v(_oxt.created_at)), "snab": (_ism(_oxt.snab_by), _v(_oxt.snab_at)),
                   "pto2": (_ism(_oxt.pto2_by), _v(_oxt.pto2_at)), "dir": (_ism(_oxt.director_by), _v(_oxt.director_at)),
                   "prov": (_ism(_oxt.prov_by), _v(_oxt.prov_at)),
                   "adm": (_ism(_oxt.decided_by) or "admin", _v(_oxt.decided_at))} if _oxt else {})
            for k, n in _nomlar:
                kim, vaqt = _m.get(k, ("", ""))
                lj_qadamlar.append({"nom": n, "holat": "ok", "kim": kim, "vaqt": vaqt})
            lj_pill = {"tur": "ok", "matn": "Тасдиқланган"}
    _dir_u = _rol_user("director", True)
    from django.conf import settings as _st_
    from django.contrib.auth import get_user_model as _gum
    _adm_u = (_gum().objects.filter(is_active=True, is_superuser=True,
                                    username=getattr(_st_, "ASOSIY_ADMIN_LOGIN", "admin")).first())
    from .roles import is_asosiy_prov as _is_prov_w, is_snab as _is_snab_w
    _wk1 = _wk_keyingi(p, "draft")
    _wk1_u = (_rol_user("snab") if _wk1 == "snab" else _dir_u if _wk1 == "dir" else _adm_u)
    # Obyektning RAQAMLI limitlari — tablar (jami summa bilan); keyingisini faqat admin ochadi
    limitlar = [{"raqam": l_.raqam, "nom": l_.nom, "joriy": l_.pk == lim.pk,
                 "jami_q": _money(l_.jami())} for l_ in p.limitlar.order_by("raqam")]
    return render(request, "projects/limit_jadval.html", {
        "lim": lim, "limitlar": limitlar, "is_asosiy_adm": _asosiy_adm(request.user),
        "lj_qadamlar": lj_qadamlar, "lj_pill": lj_pill, "lj_keyingi": lj_keyingi,
        "wk_dir_nom": _ism(_dir_u), "wk_adm_nom": _ism(_adm_u),
        "wk_keyingi": WK_BOSQICH_NOM.get(_wk1, _wk1) + (" · " + _ism(_wk1_u) if _wk1_u else ""),
        "wk_snab_actor": _is_snab_w(request.user) and not request.user.is_superuser,
        "wk_prov_actor": _is_prov_w(request.user) and not request.user.is_superuser,
        "p": p, "guruhlar": guruhlar,
        "lim_qator": qator_rejim, "qator_ruxsat_ids": sorted(ruxsat_ids),
        # Qator qulfchasi zanjirdagi taklifda ham (2026-12-05) — o'sha qator bosqich egasiga ochiladi
        "qr_admin": bool(is_admin(request.user) and amaldagi_bor and not lim.tahrir_ruxsat),
        # Taklif ko'rinishida haftalik va Умумий (amaldagi) tahriri o'chiq
        "can_edit": can_edit, "wk_faqat_egasi": wk_faqat_egasi,
        "lim_edit_huquq": lim_edit_huquq and not taklif_view and not amaldagi_rejim,
        "lim_qosh_huquq": lim_qosh_huquq and not taklif_view and not lim_pend_obj and not amaldagi_rejim,
        "amaldagi_rejim": amaldagi_rejim,
        "yangi_ish": ("Қоралама" if qoralama_obj else
                      "Занжирда · " + LIM_BOSQICH_NOMI.get(lim_pend_obj.status, lim_pend_obj.status) if lim_pend_obj else ""),
        # Qoralama tahririda qulf: asl qatorlar faqat o'qiladi
        # Zanjirda ham (tasdiqlangan limitga qo'shimcha): bosqich egasi asl qatorlarni o'zgartirmaydi
        "taklif_qulf": bool(taklif_view and ((qoralama_obj and _lj_qulf(lim)) or (
            lim_pend_obj and taklif_huquq and _lj_zanjir_qulf(request.user, lim_pend_obj, lim)))),
        "taklif_view": taklif_view, "taklif_edit": taklif_view and taklif_huquq,
        "taklif_narx": bool(taklif_view and taklif_huquq and _lj_narx_faqat(request.user, taklif_obj)),
        "taklif_nom": bool(taklif_view and taklif_huquq and _lj_nom_ham(request.user, taklif_obj)),
        "taklif_hajm": bool(taklif_view and taklif_huquq and _lj_hajm_ham(request.user, taklif_obj)),
        "taklif_json": taklif_json, "taklif_ochirilgan": taklif_ochirilgan,
        "taklif_tarix": [{"bosqich": LIM_BOSQICH_NOMI.get(t.bosqich, t.bosqich), "kim": t.user.username if t.user_id else "—",
                          "vaqt": t.vaqt, "qator": t.qator, "amal": t.amal, "tafsil": t.tafsil,
                          "izoh": t.izoh, "kim_tolik": _kim(t.user) if t.user_id else "—"} for t in taklif_tarix],
        "taklif_zanjir": bool(taklif_obj and taklif_obj.status in LIM_JARAYON),
        "taklif_token": _lj_taklif_token(taklif_obj) if taklif_obj else "",
        "qoralama": qoralama,
        # Admin tahriri to'g'ridan qo'llanadimi (eski summali limitda — faqat ruxsat bilan)
        "adm_togri": (is_admin(request.user) and not (
            limit_bor and not amaldagi_bor and not lim.tahrir_ruxsat)),
        "prov_bosqich": prov_bosqich,
        "taklif_sum": taklif_sum,
        "amaldagi_bor": amaldagi_bor, "eski_sum": eski_sum,
        # 2026-12-03: tasdiqlangan limitga qo'shimcha so'rov — zanjirda faqat YANGI/O'ZGARGAN qatorlar
        # ko'rinadi, qolganlari yashirin («Ҳаммасини кўрсатиш» bilan ochiladi)
        "farq_rejim": bool(taklif_view and amaldagi_bor),
        "zanjir_farq": _taklif_farq_soni(lim_pend_obj, lim) if lim_pend_obj else None,
        "lim_ruxsat": lim.tahrir_ruxsat,
        # 📋 tasdiqlangan qatorda faqat ko'rish (admin va ruxsatli qator bundan mustasno)
        "tf_qulf": not is_admin(request.user) and _lj_qulf(lim),
        "lim_start": lim.start.isoformat() if lim.start else "",
        "lim_end": lim.end.isoformat() if lim.end else "",
        "lim_qulf": ((zanjir_ishtirokchi or is_admin(request.user))
                     and amaldagi_bor and not lim.tahrir_ruxsat),
        "wk_dir_actor": ((is_director(request.user) and not request.user.is_superuser)
                         or _asosiy_adm(request.user)),
        "lim_holat": lim_holat,
        "is_adm": is_admin(request.user),
        "lim_pending": bool(lim_pend_obj),
        "wk_yubor_ok": _limit_tasdiq_holati(lim)[0],
        # PAKET (2026-12-10): haftalik umumiy limit bilan BIRGA yuboriladi — limit qoralamasi bor yoki
        # birinchi limit hali kiritilmoqda. Bu holda alohida «Ҳафтани юбориш» yo'q, bitta «Занжирга юбориш»
        # Limit zanjirda — hafta «Ҳафтани юбориш» bilan o'sha bosqichga qo'shiladi (bosqich nomi)
        "wk_qosh": "" if PAKET_YOQ else (LIM_BOSQICH_NOMI.get(lim_pend_obj.status, lim_pend_obj.status)
                    if lim_pend_obj is not None and lim_pend_obj.status in LIM_JARAYON and not amaldagi_rejim else ""),
        # BITTA ZANJIR (2026-12-10, foydalanuvchi: «занжир битта бўлиб турсин»): limit jarayonda (qoralama /
        # zanjir / birinchi kiritish) — faqat limit kartasidagi zanjir; aks holda — faqat haftalik zanjiri
        "zanjir_limitda": bool(not PAKET_YOQ and not amaldagi_rejim and (lim_pend_obj or qoralama_obj or (lim_edit_huquq and not _limit_tasdiq_holati(lim)[0]))),
        # Zanjir doim ko'rinadi: jarayonda — joriy holat; tasdiqlangan — hammasi ✓ (2026-12-11)
        "limzanjir_kor": bool(amaldagi_rejim or lim_pend_obj or qoralama_obj or (lj_pill and lj_pill.get("tur") == "ok")
                              or (lim_edit_huquq and not _limit_tasdiq_holati(lim)[0])),
        "lim_tasdiqlangan": bool(amaldagi_rejim or (not lim_pend_obj and qoralama_obj is None and _limit_tasdiq_holati(lim)[0])),
        "paket_zanjir": bool(not PAKET_YOQ and lim_pend_obj and lim_pend_obj.paket_haftalar.exclude(status__in=["draft", "approved"]).exists()),
        # eski usuldagi (faqat summa) limit — tasdiqlangan: hafta alohida yuboriladi
        "paket_rejim": (not PAKET_YOQ) and (not lim_pend_obj) and not amaldagi_rejim and (qoralama_obj is not None
                                               or (lim_edit_huquq and not _limit_tasdiq_holati(lim)[0])),
        "snab_yoq": not _snab_bor(p),
        "wk_yubor_sabab": _limit_tasdiq_holati(lim)[1],
        "hafta_json": hafta_data, "av_fakt_json": av_fakt,
        "draft_id": draft.id if draft else None,
        "wk_token": _wk_draft_token(draft),
        "lim_token": _lim_token(lim),
        "taklif_ws": t_ws.isoformat(), "taklif_we": t_we.isoformat(),
        "yig_bosqich": _lj_yig_bosqich(p, lim),
    })


def _lj_yig_bosqich(p, lim):
    """Blok yig'ish (+/−) holatining «bosqich» belgisi (2026-12-08, foydalanuvchi: «сақлаганда қандай ёпган
    бўлса шундай турсин, фақат кейинги фойдаланувчига юборганда очиқ кўриниши керак»). Saqlashda o'zgarmaydi
    (qoralama hisobga olinmaydi); limit yoki haftalik so'rov keyingi bosqichga ketsa/qaytsa/tasdiqlansa —
    o'zgaradi va hamma bloklar ochiq ko'rinadi."""
    lr = (LimitChangeRequest.objects.filter(project=p).exclude(status="draft")
          .order_by("-id").values_list("pk", "status").first())
    wr = (WeeklyRequest.objects.filter(project=p).exclude(status="draft")
          .order_by("-id").values_list("pk", "status").first())
    return "%s|%s|%s" % (lim.raqam, "%s:%s" % lr if lr else "-", "%s:%s" % wr if wr else "-")


def _lj_xabar_yubor(matn, oluvchi, yubordi):
    """Zanjir bildirishnomasi — FAQAT xodimning O'Z Telegram botiga (tizim banneri YO'Q:
    foydalanuvchi qarori, 2026-10-21 — «бундай хабарнома келиши шарт эмас»; sahifa
    tepasidagi banner faqat adminning «Xabar yuborish» xabarlari uchun). TG ketdi-mi -> bool."""
    x = None
    tg = False
    try:
        from .auth2fa import tg_send_fon
        prof = getattr(oluvchi, "profile", None)
        chat = (getattr(prof, "telegram_chat_id", "") or "").strip() if prof else ""
        if chat:
            tg = bool(tg_send_fon(chat, "❗ " + matn))
    except Exception:
        pass
    return x, tg


@login_required
def limit_navbat_eski(request, pk):
    """«Масъулга юбориш» (ketma-ket ko'rib chiqish navbati) OLIB TASHLANDI — u tasdiqlash
    zanjiri bilan chalkashtirilar edi. Eski Telegram havolalari jadvalga olib boradi."""
    p = get_object_or_404(Project, pk=pk)
    _firma_yoki_403(request, p)
    messages.info(request, "«Масъулга юбориш» навбати олиб ташланган — лимит фақат тасдиқлаш занжири орқали юради.")
    return redirect("limit_jadval", pk=pk)


XL_SHRIFT = "Times New Roman"


def _xl_tnr(ws, jadval_boshi, ncol=None, olcham=14):
    """Excel varag'i: barcha matn Times New Roman, jadval ma'lumotlari 14 o'lcham, jadvalning har
    katagida TO'LIQ chegara (все границы) — 2026-11-18, foydalanuvchi talabi. Qalin/rang/kursiv saqlanadi."""
    from openpyxl.styles import Border, Font, Side
    ncol = ncol or ws.max_column
    qora = Side(style="thin", color="000000")
    chegara = Border(left=qora, right=qora, top=qora, bottom=qora)
    shriftlar = {}   # TEZLIK: bir xil shrift — bitta obyekt (har katakka yangi Font yaratilmaydi)
    for qator in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=ncol):
        for x in qator:
            f = x.font
            if x.row < jadval_boshi:
                s = 16 if x.row == 1 else 12
            else:
                s = olcham
                x.border = chegara
            k = (s, f.bold, f.italic, repr(f.color))
            yf = shriftlar.get(k)
            if yf is None:
                yf = shriftlar[k] = Font(name=XL_SHRIFT, size=s, bold=f.bold, italic=f.italic, color=f.color)
            x.font = yf


@login_required
def limit_qator_tafsilot(request, pk, li_id):
    """📋 Qator ichi — PTO (va admin) TASDIQLANGAN limitda ham darhol yozadi (2026-12-01, foydalanuvchi:
    «ПТОда ичига ёзиш имконияти бўлиши керак»). Saqlagach ASOSIY qator (miqdor/narx/birlik) 📋 jamisidan
    avtomatik hisoblanadi (2026-12-01, foydalanuvchi: «сақлагач автоматик асосий суммага ўтсин»).
    Zanjirdagi/qoralamadagi shu qator nusxasi ham yangilanadi (tasdiqda eskisi ustidan yozmasin)."""
    from django.http import JsonResponse
    p = get_object_or_404(Project, pk=pk)
    _firma_yoki_403(request, p)
    if request.method != "POST":
        return JsonResponse({"ok": False, "xato": "POST kerak"}, status=405)
    if not (is_pto(request.user) or is_admin(request.user)):
        raise PermissionDenied("Батафсилни фақат ПТО ёки админ ёзади.")
    li = get_object_or_404(LimitItem, pk=li_id, project=p)
    # TASDIQLANGAN qator o'zgarmaydi (2026-12-19, foydalanuvchi: «тасдиқланган маълумот бўлса ўзгартириб
    # бўлмаслиги керак»): faqat admin yoki admin shu qatorga/limitga ruxsat bergan bo'lsa
    if not is_admin(request.user) and li.limit_id and _lj_qulf(li.limit) and not li.tahrir_ruxsat:
        return JsonResponse({"ok": False, "xato": "Тасдиқланган қатор — ўзгартириш учун админ рухсати керак"}, status=403)
    try:
        tf = _lj_tafsilot(json.loads(request.body.decode("utf-8") or "{}").get("tf"))
    except (ValueError, AttributeError):
        return JsonResponse({"ok": False, "xato": "маълумот нотўғри"}, status=400)
    asosiy = _tf_asosiy(tf)
    with transaction.atomic():
        li.tafsilot = tf
        maydon = ["tafsilot", "updated_at"]
        if asosiy:
            for k, v in asosiy.items():
                setattr(li, k, v)
            maydon += list(asosiy)
        li.save(update_fields=maydon)
        LimitChangeItem.objects.filter(asl=li, request__status__in=LIM_JARAYON + ["draft"]).update(
            tafsilot=tf, **(asosiy or {}))
        if asosiy:
            p.recompute_limits()
    return JsonResponse({"ok": True, "tf": tf,
                         "asosiy": {"vol": float(li.quantity), "price": float(li.unit_price), "unit": li.unit}})


@login_required
def limit_jadval_export(request, pk):
    """Limit jadvalini Excelga yuklab olish — sahifadagi ko'rinishda:
    УМУМИЙ | БАЖАРИЛГАН | ҚОЛГАН | (tanlangan ҲАФТА), JONLI formulalar bilan:
    Сумма=Объём*Нархи, Қолган=Умумий-Бажарилган, Блок якуни/ЖАМИ=SUM."""
    p = get_object_or_404(Project, pk=pk)
    _firma_yoki_403(request, p)
    lim = _lj_joriy(p, request)
    data, fn, zaxira = lim_excel_fayl(p, lim, request.GET.get("hafta") or "",
                                      request.GET.get("haftasiz") == "1",
                                      taklif=request.GET.get("korinish") == "taklif")
    resp = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    from urllib.parse import quote as _q
    resp["Content-Disposition"] = (
        f'attachment; filename="{zaxira}"; ' + f"filename*=UTF-8''{_q(fn)}")
    return resp


TF_XL_BELGI = "📋"   # Excelда 📋 тафсилот қатори (А устуни) — смета юклашда ўтказиб юборилади


def lim_excel_fayl(p, lim, hid="", haftasiz=False, taklif=False):
    """«Эксел» тугмасидаги файл: (bytes, кирилча ном, лотинча захира ном).
    Сайтдаги юклаш ҳам, кунлик архив боти ҳам ШУ функцияни ишлатади — иккаласи бир хил (2026-11-28).
    taklif=True — админ ҳали ТАСДИҚЛАМАГАН умумий лимит (қоралама ёки занжирдаги таклиф) қаторлари
    билан (2026-11-30, фойдаланувчи: «тасдиқланмаса ҳам бор маълумотни юклаб олиш»)."""
    # Манба: тасдиқланган лимит қаторлари ёки тасдиқланмаган ТАКЛИФ (қоралама / занжирдаги сўров)
    tak_req = (lim.requests.filter(status__in=LIM_JARAYON + ["draft"]).order_by("-id").first()
               if taklif else None)
    manba = (list(tak_req.proposed_items.all().order_by("id")) if tak_req is not None
             else list(lim.items.all().order_by("id")))
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as _L
    from openpyxl.formatting.rule import FormulaRule
    from django.utils.timezone import localtime as _lt

    # --- BARCHA haftalar (saytdagidek); tanlangani ochiq, qolganlari YASHIRIN ---
    haftalar = list(WeeklyRequest.objects.filter(limit=lim)
                    .order_by("week_start", "id"))
    hid = str(hid or "")
    vis_id = int(hid) if hid.isdigit() else None
    if haftalar:
        if vis_id not in {w.pk for w in haftalar}:
            vis_id = haftalar[-1].pk    # tanlanmagan bo'lsa — eng oxirgi hafta ochiq
    HOLAT = {"draft": "қоралама", "snab": "снабженияда", "pto2": "ПТО хулосасида", "dir": "директорда",
             "prov": "проверчикда", "submitted": "админда", "approved": "тасдиқланган"}
    # Ustun tartibi: ҚОЛГАН ... [eski haftalar — YASHIRIN] ... [tanlangan hafta]
    raqam = {w.pk: i + 1 for i, w in enumerate(haftalar)}   # xronologik raqam
    haftalar = ([w for w in haftalar if w.pk != vis_id]
                + [w for w in haftalar if w.pk == vis_id])
    hmaps, havans = [], []
    for w in haftalar:
        m, av = {}, {}
        for wi in w.items.all():
            if wi.kind == "avans":
                b_ = (wi.bolim or "").strip()
                av[b_] = av.get(b_, Decimal("0")) + wi.total
                continue
            k = _lj_key(wi.name, wi.bolim, wi.kind)
            d = m.setdefault(k, [Decimal("0"), Decimal("0"), []])
            d[0] += wi.quantity
            d[1] += wi.total
            _n = (wi.note or "").strip()
            if _n and _n not in d[2]:
                d[2].append(_n)          # ҳафталик изоҳ (бир нечта бўлак бўлса — ҳаммаси)
        hmaps.append(m); havans.append(av)
    hafta = next((w for w in haftalar if w.pk == vis_id), None)
    # Tanlangan haftada SO'RALMAGAN qatorlar Excelda YASHIRIN (qator guruhi, «+» bilan ochiladi) —
    # 2026-11-18, foydalanuvchi talabi: «ўша ҳафтага сўралган материаллар қатори кўринсин, қолганлари
    # скритда турсин». Hafta bo'sh yoki haftasiz=1 (saqlanmagan yangi hafta) — hamma qator ochiq.
    vi = len(haftalar) - 1 if hafta is not None else None
    sorov_rejim = (vi is not None and not haftasiz
                   and (any(v[0] > 0 or v[1] > 0 for v in hmaps[vi].values())
                        or any(havans[vi].values())))
    yashir = set()

    # --- fakt (tasdiqlangan haftalar) + dublikatlarga taqsimot (sahifadagidek) ---
    fakt = {}
    for wi in (WeeklyRequestItem.objects.filter(request__limit=lim)
               .exclude(request__status__in=["rejected", "draft"]).exclude(kind="avans")):
        k = _lj_key(wi.name, wi.bolim, wi.kind)
        d = fakt.setdefault(k, {"qty": Decimal("0"), "sum": Decimal("0")})
        d["qty"] += wi.quantity
        d["sum"] += wi.total
    dubl = {}
    for li in manba:
        k0 = _lj_key(li.name, li.bolim, li.kind)
        dubl[k0] = dubl.get(k0, 0) + 1
    rem = {k0: {"qty": v["qty"], "sum": v["sum"]} for k0, v in fakt.items()}
    korilgan = {}
    guruhlar = {}
    for li in manba:
        kal = AVANS_BLOK if li.kind == "avans" else (li.bolim or "").strip()
        g = guruhlar.get(kal)
        if g is None:
            g = guruhlar[kal] = {"bolim": kal, "masul": (li.masul or "").strip(),
                                 "rows": []}
        if not g["masul"] and (li.masul or "").strip():
            g["masul"] = li.masul.strip()
        k = _lj_key(li.name, li.bolim, li.kind)
        korilgan[k] = korilgan.get(k, 0) + 1
        oxirgi = korilgan[k] == dubl.get(k, 1)
        r0 = rem.get(k)
        f_qty = Decimal("0")
        f_sum = Decimal("0")
        if r0 is not None and (r0["qty"] > 0 or r0["sum"] > 0):
            if oxirgi:
                f_qty, f_sum = r0["qty"], r0["sum"]
            else:
                f_qty = min(li.quantity, r0["qty"])
                f_sum = (r0["sum"] * f_qty / r0["qty"]).quantize(Decimal("0.01")) \
                    if r0["qty"] else Decimal("0")
            r0["qty"] -= f_qty
            r0["sum"] -= f_sum
        g["rows"].append({"name": li.name, "izoh": li.note or "", "kind": li.kind,
                          "unit": li.unit or "", "key": k,
                          "qty": li.quantity, "price": li.unit_price,
                          "f_qty": f_qty + (li.boshlangich_qty or 0),
                          "f_sum": f_sum + (li.boshlangich_sum or 0),
                          "bq": li.boshlangich_qty or Decimal("0"), "bs": li.boshlangich_sum or Decimal("0"),
                          "tf": getattr(li, "tafsilot", None) or []})

    guruhlar = {g["bolim"]: g for g in blok_tartibla(list(guruhlar.values()))}   # blokchalar o'z bloki ichida

    # --- Excel ---
    # Бажарилган = бошланғич (қўлда) + РАД ЭТИЛМАГАН ҳафталар устунлари — ФОРМУЛА (2026-10-26):
    # Excelда ҳафталик объём/нарх ўзгартирилса Бажарилган, Қолган, Блок якуни, ЖАМИ ўзи янгиланади
    # Бажарилган = фақат ТАСДИҚЛАНГАН ҳафталар (2026-12-05); занжирдаги/қоралама ҳафталар Қолганни камайтиради
    hisob_haftalar = [i for i, w in enumerate(haftalar) if w.status == "approved"]
    jarayon_haftalar = [i for i, w in enumerate(haftalar) if w.status not in ("rejected", "approved")]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Лимит"
    AR = XL_SHRIFT
    thin = Side(style="thin", color="C8CCD0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    money = '#,##0'
    qtyf = '#,##0.###'
    right = Alignment(horizontal="right")
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    F_MAIN = PatternFill("solid", fgColor="1A5FB4")
    F_MAIN2 = PatternFill("solid", fgColor="3584E4")
    F_DONE = PatternFill("solid", fgColor="26A269")
    F_DONE2 = PatternFill("solid", fgColor="33B579")
    F_LEFT = PatternFill("solid", fgColor="E66100")
    F_LEFT2 = PatternFill("solid", fgColor="F57900")
    F_HAF = PatternFill("solid", fgColor="813D9C")
    F_HAF2 = PatternFill("solid", fgColor="9450AB")
    F_BLOK = PatternFill("solid", fgColor="FDE8B0")
    F_SUB = PatternFill("solid", fgColor="E8F0FE")
    F_GRAND = PatternFill("solid", fgColor="D1E7DD")
    hdr_font = Font(name=AR, bold=True, color="FFFFFF", size=10)
    blok_font = Font(name=AR, bold=True, size=11)
    tot_font = Font(name=AR, bold=True, size=10)
    # TEZLIK (2026-12-03): kataklar sikl ichida bir xil stil OBYEKTINI oladi (har katakka yangi Font emas)
    FN10 = Font(name=AR, size=10)
    FN11B = Font(name=AR, bold=True, size=11)
    FN12B = Font(name=AR, bold=True, size=12)
    FN_IZ = Font(name=AR, size=10, italic=True, color="0F766E")
    FN_JAMI = Font(name=AR, bold=True, size=12, color="0B6E4F")
    A_MARKAZ = Alignment(horizontal="center", vertical="top", wrap_text=False)
    A_MARKAZ_W = Alignment(horizontal="center", vertical="top", wrap_text=True)
    A_WRAP = Alignment(wrap_text=True, vertical="top")
    F_OTA2 = PatternFill("solid", fgColor="FBE3A6")
    FN_TF = Font(name=AR, size=9, italic=True, color="475569")
    F_TF = PatternFill("solid", fgColor="F8FAFC")

    # Устунлар: № | Иш тури | Тури | Изоҳ | Умумий (4) | Бажарилган (2) | Қолган (2) |
    #           ҳар ҳафта 5 тадан: Бирл., Объём, Нархи, Сумма, Изоҳ (ҳафталик изоҳ)
    W0, WN = 13, 5

    def wc(i, j=0):
        return W0 + WN * i + j

    NCOL = W0 - 1 + WN * len(haftalar)

    ws["A1"] = f"{p.code} — {p.name}"
    ws["A1"].font = Font(name=AR, bold=True, size=14)
    sub = "Умумий лимит ва ҳафталик лимитлар: УМУМИЙ · БАЖАРИЛГАН · ҚОЛГАН"
    if tak_req is not None:
        _h = {"draft": "қоралама", "snab": "снабженияда", "pto2": "ПТО хулосасида", "dir": "директорда",
              "prov": "проверчикда", "adm": "админда"}.get(tak_req.status, tak_req.status)
        sub = f"⚠ УМУМИЙ ЛИМИТ — ТАСДИҚЛАНМАГАН ТАКЛИФ ({_h}) · " + sub
        ws["A1"] = f"{p.code} — {p.name} — ТАКЛИФ (тасдиқланмаган)"
    if lim.start or lim.end:
        sub += (f" · Умумий лимит даври: "
                f"{lim.start:%d.%m.%Y}" if lim.start else " · Умумий лимит даври: ...")
        sub += f" — {lim.end:%d.%m.%Y}" if lim.end else " — ..."
    if haftalar:
        sub += (f" · {len(haftalar)} ҳафта (эскилари яширин устунларда,"
                " «+» билан очилади)")
    sub += " · Бажарилган/Қолган — формула: ҳафталик объём ёки нарх ўзгартирилса ўзи қайта ҳисобланади"
    sub += f" · юкланди: {_lt().strftime('%d.%m.%Y %H:%M')}"
    ws["A2"] = sub
    ws["A2"].font = Font(name=AR, size=10, color="64748B")

    h1, h2 = 4, 5
    ws.cell(h1, 1, "№")
    ws.cell(h1, 2, "Иш тури")
    ws.cell(h1, 3, "Тури")
    ws.cell(h1, 4, "Изоҳ")
    ws.cell(h1, 5, "Умумий")
    ws.cell(h1, 9, "Бажарилган")
    ws.cell(h1, 11, "Қолган")
    for wi_, w in enumerate(haftalar):
        c0 = wc(wi_)
        ws.cell(h1, c0, (f"{raqam[w.pk]}-ҳафта {w.week_start:%d.%m}-{w.week_end:%d.%m}"
                         f" · {HOLAT.get(w.status, w.status)}"))
        for j, t in enumerate(("Бирл.", "Объём", "Нархи", "Сумма", "Изоҳ")):
            ws.cell(h2, c0 + j, t)
        ws.merge_cells(start_row=h1, start_column=c0, end_row=h1, end_column=c0 + WN - 1)
    for j, t in enumerate(("Бирл.", "Объём", "Нархи", "Сумма")):
        ws.cell(h2, 5 + j, t)
    ws.cell(h2, 9, "Объём"); ws.cell(h2, 10, "Сумма")
    ws.cell(h2, 11, "Объём"); ws.cell(h2, 12, "Сумма")
    for cc in ("A", "B", "C", "D"):
        ws.merge_cells(f"{cc}{h1}:{cc}{h2}")
    ws.merge_cells(f"E{h1}:H{h1}")
    ws.merge_cells(f"I{h1}:J{h1}")
    ws.merge_cells(f"K{h1}:L{h1}")
    GF = {**{c: (F_MAIN, F_MAIN2) for c in range(1, 9)},
          **{c: (F_DONE, F_DONE2) for c in (9, 10)},
          **{c: (F_LEFT, F_LEFT2) for c in (11, 12)},
          **{c: (F_HAF, F_HAF2) for c in range(W0, NCOL + 1)}}
    for c in range(1, NCOL + 1):
        f1, f2 = GF[c]
        x = ws.cell(h1, c); x.fill = f1; x.font = hdr_font
        x.border = border; x.alignment = center
        x = ws.cell(h2, c); x.fill = f2; x.font = hdr_font
        x.border = border; x.alignment = center

    r = h2
    yakun_qatorlar = []
    avans_yakun = None
    if AVANS_BLOK in guruhlar:
        guruhlar[AVANS_BLOK] = guruhlar.pop(AVANS_BLOK)   # oxirida
    hafta_korildi = [set() for _ in haftalar]
    F_OTA = PatternFill("solid", fgColor="F6C760")
    ota_yakunlar = []
    ota_qatorlar, ota_bor = [], False
    for g in guruhlar.values():
        if g.get("ota_bosh"):
            # Асосий блок (ичида блокчалар бор) — сарлавҳа
            r += 1
            ws.cell(r, 2, g["ota"])
            ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=NCOL)
            for c in range(1, NCOL + 1):
                ws.cell(r, c).fill = F_OTA
                ws.cell(r, c).font = FN12B
                ws.cell(r, c).border = border
            ota_yakunlar = []
            ota_qatorlar, ota_bor = [r], False
        r += 1
        g_qatorlar, g_bor = [r], False          # yashirish uchun: blok sarlavhasi, qatorlar, yakun
        nom = ("    ↳ " + g["bola"]) if g.get("bola") else (g["bolim"] or "Бўлимсиз қаторлар")
        if g["masul"]:
            nom += f"  ·  Масъул: {g['masul']}"
        ws.cell(r, 2, nom)
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=NCOL)
        for c in range(1, NCOL + 1):
            ws.cell(r, c).fill = F_BLOK
            ws.cell(r, c).font = blok_font
            ws.cell(r, c).border = border
        boshi = r + 1
        tf_bor = False
        for i, it in enumerate(g["rows"], start=1):
            r += 1
            ws.cell(r, 1, i)
            ws.cell(r, 2, it["name"])
            ws.cell(r, 3, KIND_KIRILL.get(it["kind"], it["kind"]))
            ws.cell(r, 4, it["izoh"])
            ws.cell(r, 5, it["unit"])
            ws.cell(r, 6, float(it["qty"]))
            ws.cell(r, 7, float(it["price"]))
            ws.cell(r, 8).value = f"=F{r}*G{r}"
            _bq, _bs = float(it["bq"]), float(it["bs"])
            _q = "".join(f"+{_L(wc(i, 1))}{r}" for i in hisob_haftalar)
            _s = "".join(f"+{_L(wc(i, 3))}{r}" for i in hisob_haftalar)
            ws.cell(r, 9).value = f"={_bq:g}{_q}" if _q else _bq
            ws.cell(r, 10).value = f"={_bs:.2f}{_s}" if _s else _bs
            _jq = "".join(f"-{_L(wc(i, 1))}{r}" for i in jarayon_haftalar)
            _js = "".join(f"-{_L(wc(i, 3))}{r}" for i in jarayon_haftalar)
            ws.cell(r, 11).value = f"=F{r}-I{r}{_jq}"
            ws.cell(r, 12).value = f"=H{r}-J{r}{_js}"
            qv = {6: it["qty"], 9: it["f_qty"], 11: it["qty"] - it["f_qty"]}   # miqdor formati uchun
            sorildi = False
            for wi_ in range(len(haftalar)):
                c0 = wc(wi_)
                ws.cell(r, c0).value = f"=E{r}"
                hd = (hmaps[wi_].get(it["key"])
                      if it["key"] not in hafta_korildi[wi_] else None)
                hafta_korildi[wi_].add(it["key"])
                if wi_ == vi and hd and (hd[0] > 0 or hd[1] > 0):
                    sorildi = True
                if hd:
                    hq, hs, hn = hd
                    ws.cell(r, c0 + 1, float(hq))
                    qv[c0 + 1] = hq
                    narx = (hs / hq) if hq else Decimal("0")
                    ws.cell(r, c0 + 2, float(narx))
                    if hn:
                        ws.cell(r, c0 + 4, "; ".join(hn))       # ҳафталик изоҳ
                ws.cell(r, c0 + 3).value = f"={_L(c0+1)}{r}*{_L(c0+2)}{r}"
            for c in range(1, NCOL + 1):
                cell = ws.cell(r, c)
                cell.border = border
                cell.font = FN10
                qism = (c - W0) % WN if c >= W0 else None
                if c in (6, 9, 11) or qism == 1:
                    cell.number_format = _qfmt(qv.get(c)); cell.alignment = right
                if c in (7, 8, 10, 12) or qism in (2, 3):
                    cell.number_format = money; cell.alignment = right
                if c in (1, 3, 5) or qism == 0:
                    cell.alignment = A_MARKAZ_W if c == 3 else A_MARKAZ
                if c in (2, 4) or qism == 4:       # nom / izoh — katak ichida, qatorga bo'linib
                    cell.alignment = A_WRAP
            if sorildi:
                g_bor = True
            else:
                yashir.add(r)
            # 📋 тафсилот (қатор ичидаги ёзувлар) — асосий қатор остида, курсив; «Блок якуни»га кирмайди
            # (2026-12-04, фойдаланувчи: «Паталок» ичидаги материаллар Excelда ҳам кўринсин)
            for t in it["tf"]:
                r += 1
                tf_bor = True
                ws.cell(r, 1, TF_XL_BELGI)
                ws.cell(r, 2, "      • " + (t.get("name") or ""))
                ws.cell(r, 3, KIND_KIRILL.get(t.get("kind"), t.get("kind") or ""))
                ws.cell(r, 4, " ".join(x for x in ((t.get("sana") or ""), (t.get("note") or "")) if x))
                ws.cell(r, 5, t.get("unit") or "")
                ws.cell(r, 6, float(t.get("qty") or 0))
                ws.cell(r, 7, float(t.get("price") or 0))
                ws.cell(r, 8).value = f"=F{r}*G{r}"
                for c in range(1, NCOL + 1):
                    cell = ws.cell(r, c)
                    cell.border = border
                    cell.font = FN_TF
                    cell.fill = F_TF
                    if c == 6:
                        cell.number_format = _qfmt(Decimal(str(t.get("qty") or 0))); cell.alignment = right
                    elif c in (7, 8):
                        cell.number_format = money; cell.alignment = right
                    elif c in (1, 3, 5):
                        cell.alignment = A_MARKAZ
                    elif c in (2, 4):
                        cell.alignment = A_WRAP
                if not sorildi:
                    yashir.add(r)
        # Аванс (масъулга) — фақат ҳафта устунларида; умумий жамига кирмайди
        if any(havans[wi_].get(g["bolim"]) for wi_ in range(len(haftalar))):
            r += 1
            if vi is not None and havans[vi].get(g["bolim"]):
                g_bor = True
            else:
                yashir.add(r)
            ws.cell(r, 2, "Аванс (масъулга берилган)")
            ws.cell(r, 3, KIND_KIRILL["avans"])
            ws.cell(r, 5, "сўм")
            for wi_ in range(len(haftalar)):
                a_ = havans[wi_].get(g["bolim"])
                if a_:
                    c0 = wc(wi_)
                    ws.cell(r, c0, "сўм"); ws.cell(r, c0 + 1, 1); ws.cell(r, c0 + 2, float(a_))
                    ws.cell(r, c0 + 3).value = f"={_L(c0+1)}{r}*{_L(c0+2)}{r}"
            for c in range(1, NCOL + 1):
                cell = ws.cell(r, c)
                cell.border = border
                cell.font = FN_IZ
                qism = (c - W0) % WN if c >= W0 else None
                if qism in (2, 3):
                    cell.number_format = money; cell.alignment = right
        # Blok yakuni
        r += 1
        ws.cell(r, 2, "Блок якуни:").font = tot_font
        ws.cell(r, 2).alignment = right
        yak_cols = [(8, "H"), (10, "J"), (12, "L")] + \
            [(wc(i, 3), _L(wc(i, 3))) for i in range(len(haftalar))]
        for c, harf in yak_cols:
            cell = ws.cell(r, c)
            cell.value = f"=SUM({harf}{boshi}:{harf}{r-1})"
            if tf_bor:      # 📋 тафсилот қаторлари асосий қаторда аллақачон бор — иккинчи марта қўшилмайди
                cell.value += f'-SUMIF($A{boshi}:$A{r-1},"{TF_XL_BELGI}",{harf}{boshi}:{harf}{r-1})'
            cell.number_format = money
            cell.font = tot_font
            cell.alignment = right
        for c in range(1, NCOL + 1):
            ws.cell(r, c).fill = F_SUB
            ws.cell(r, c).border = border
        if g["bolim"] == AVANS_BLOK:
            avans_yakun = r
        else:
            yakun_qatorlar.append(r)
            ota_yakunlar.append(r)
        g_qatorlar.append(r)
        if g_bor:
            ota_bor = True
        else:
            yashir.update(g_qatorlar)          # haftada hech narsa so'ralmagan blok — butunlay yashirin
        if g.get("ota_oxir") and ota_yakunlar:
            # Асосий блок жами = блокчалар якунлари йиғиндиси (ЖАМИга алоҳида қўшилмайди)
            r += 1
            ota_qatorlar.append(r)
            if not ota_bor:
                yashir.update(ota_qatorlar)
            ws.cell(r, 2, f"{g['ota']} — жами:").font = Font(name=AR, bold=True, size=11)
            ws.cell(r, 2).alignment = right
            for c, harf in yak_cols:
                cell = ws.cell(r, c)
                cell.value = "=" + "+".join(f"{harf}{j}" for j in ota_yakunlar)
                cell.number_format = money
                cell.font = FN11B
                cell.alignment = right
            for c in range(1, NCOL + 1):
                ws.cell(r, c).fill = F_OTA2
                ws.cell(r, c).border = border
            ota_yakunlar = []

    # ЖАМИ (umumiy ustunlar — avans bloksiz; hafta ustunlari — avans bilan)
    r += 1
    ws.cell(r, 2, "ЖАМИ:").font = Font(name=AR, bold=True, size=12)
    ws.cell(r, 2).alignment = right
    jami_cols = [(8, "H"), (10, "J"), (12, "L")] + \
        [(wc(i, 3), _L(wc(i, 3))) for i in range(len(haftalar))]
    for c, harf in jami_cols:
        cell = ws.cell(r, c)
        qatorlar_ = yakun_qatorlar + ([avans_yakun] if (avans_yakun and c >= W0) else [])
        cell.value = ("=" + "+".join(f"{harf}{j}" for j in qatorlar_)) \
            if qatorlar_ else 0
        cell.number_format = money
        cell.font = FN_JAMI
        cell.alignment = right
    for c in range(1, NCOL + 1):
        ws.cell(r, c).fill = F_GRAND
        ws.cell(r, c).border = border

    # Shartli formatlar: Qolgan minus -> qizil; Bajarilgan Umumiydan oshsa -> qizil
    if r > h2 + 1:
        d0, d1 = h2 + 1, r - 1
        ws.conditional_formatting.add(
            f"K{d0}:L{d1}",
            FormulaRule(formula=[f"AND(ISNUMBER(K{d0}),K{d0}<0)"],
                        font=Font(name=AR, color="CC0000", bold=True)))
        ws.conditional_formatting.add(
            f"I{d0}:I{d1}",
            FormulaRule(formula=[f"AND(ISNUMBER(I{d0}),ISNUMBER(F{d0}),I{d0}>F{d0})"],
                        font=Font(name=AR, color="CC0000", bold=True),
                        fill=PatternFill("solid", bgColor="FBE4E6")))

    _xl_tnr(ws, h1, NCOL)
    if sorov_rejim:
        for rr in sorted(yashir):
            ws.row_dimensions[rr].outlineLevel = 1
            ws.row_dimensions[rr].hidden = True
        ws.sheet_properties.outlinePr.summaryBelow = False
        ws["A3"] = (f"Фақат {raqam[hafta.pk]}-ҳафтада сўралган қаторлар кўрсатилган; қолган {len(yashir)}"
                    " та қатор яширин (чапдаги «+» билан очилади). Йиғиндилар — бутун блок бўйича.")
        ws["A3"].font = Font(name=AR, bold=True, size=12, color="5B21B6")

    # Kengliklar (Times New Roman 14): ЖАМИ sig'ishi uchun summa 22, nom 55 (wrap), «Тури» to'liq so'z
    kengliklar = [6, 55, 22, 40, 10, 14, 17, 22, 14, 22, 14, 22] + \
        [10, 14, 17, 22, 36] * len(haftalar)
    for i, w_ in enumerate(kengliklar, start=1):
        ws.column_dimensions[_L(i)].width = w_
    # Tanlangan haftadan boshqa haftalar YASHIRIN guruh (Excelda «+» bilan ochiladi)
    for wi_, w in enumerate(haftalar):
        if w.pk != vis_id:
            c0 = wc(wi_)
            ws.column_dimensions.group(_L(c0), _L(c0 + WN - 1), hidden=True)
    ws.freeze_panes = f"D{h2+1}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = f"{h1}:{h2}"

    # Алоҳида «N-ҳафта сўрови» варағи ОЛИБ ТАШЛАНДИ (2026-11-18, фойдаланувчи: «худди шу») —
    # «Лимит» варағининг ўзида фақат танланган ҳафтада сўралганлар очиқ, қолган қаторлар ва
    # эски ҳафта устунлари яширин гуруҳда.

    import io as _io
    buf = _io.BytesIO()
    xl_saqla(wb, buf)
    # Fayl nomi: Лимит_<obyekt nomi>_<hafta sanasi>.xlsx (kirillcha nom RFC 5987)
    import re as _re
    sana = ""
    ox = hafta or (WeeklyRequest.objects.filter(limit=lim)
                   .order_by("-week_start", "-id").first())
    if ox:
        sana = f"_{ox.week_start:%d.%m}-{ox.week_end:%d.%m.%Y}"
    toza = _re.sub(r'[\\/:*?"<>|]+', " ", p.name)
    toza = "_".join(toza.split())
    fn = f"Лимит_{toza}{sana}{'_таклиф' if tak_req is not None else ''}.xlsx"
    zaxira = f"limit_{p.code}{sana}.xlsx".replace(" ", "_")
    return buf.getvalue(), fn, zaxira


@login_required
def limit_tahrir_ruxsat_toggle(request, pk):
    """ADMIN: tasdiqlangan limitni tahrirlashga BIR MARTALIK ruxsat berish/olish.
    Ruxsat berilganda zanjir ishtirokchilari jadvalda Умумийni tahrirlab
    «Лимитни юбориш» bilan zanjirga so'rov yuboradi; so'rov yaratilgach
    ruxsat avtomatik yopiladi."""
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    lim = _lj_joriy(p, request)
    if not is_admin(request.user):
        raise PermissionDenied("Ruxsatni faqat admin beradi.")
    if request.method == "POST":
        lim.tahrir_ruxsat = not lim.tahrir_ruxsat
        lim.save(update_fields=["tahrir_ruxsat"])
        if lim.tahrir_ruxsat:
            messages.success(request, "🔓 Limit tahririga ruxsat berildi — zanjir "
                                      "ishtirokchilari Умумийni tahrirlab yuborishi mumkin.")
        else:
            messages.info(request, "🔒 Limit tahriri yana yopildi.")
    if request.GET.get("korinish") == "taklif":
        return redirect(_lj_url(lim, korinish="taklif"))   # zanjirdagi taklifdan bosilgan — o'sha ko'rinishda qolamiz
    return redirect(_lj_url(lim))


@login_required
def limit_qator_ruxsat_toggle(request, li_id):
    """ADMIN: tasdiqlangan limitning BITTA QATORIGA tahrir ruxsati berish/olish (2026-10-24).
    Ruxsatli qatorni PTO/snab/direktor jadvalda tahrirlab zanjirga yuboradi (admin — to'g'ridan);
    so'rov yuborilgach / qo'llangach ruxsat o'zi yopiladi."""
    from .models import LimitItem
    li = get_object_or_404(LimitItem.objects.select_related("project", "limit"), pk=li_id)
    _firma_yoki_403(request, li.project)
    if not is_admin(request.user):
        raise PermissionDenied("Ruxsatni faqat admin beradi.")
    lim = li.limit or li.project.joriy_limit()
    if request.method == "POST":
        li.tahrir_ruxsat = not li.tahrir_ruxsat
        li.save(update_fields=["tahrir_ruxsat"])
        if li.tahrir_ruxsat:
            messages.success(request, f"🔓 «{li.name}» qatoriga tahrir ruxsati berildi — jadvalda shu qator ochiq.")
        else:
            messages.info(request, f"🔒 «{li.name}» qatori yana qulflandi.")
    if request.GET.get("korinish") == "taklif":
        return redirect(_lj_url(lim, korinish="taklif"))
    return redirect(_lj_url(lim))


@login_required
def limit_yangi(request, pk):
    """ASOSIY ADMIN obyektda KEYINGI raqamli umumiy limitni ochadi — Telegram tasdiqlash
    KODI bilan (xuddi PTOga qaytarish kabi). Yangi limit bo'sh — PTO kiritadi;
    oldingi limitlar faol qoladi."""
    from .models import Limit
    from .roles import is_asosiy_admin
    p = _firma_yoki_403(request, get_object_or_404(Project, pk=pk))
    if not is_asosiy_admin(request.user):
        raise PermissionDenied("Keyingi limitni faqat ASOSIY admin ochadi.")
    joriy = p.joriy_limit()
    keyingi_raqam = (p.limitlar.order_by("-raqam").values_list("raqam", flat=True).first() or 0) + 1
    nomi = f"{p.code} — {p.name}"
    ctx0 = {"sarlavha": f"{keyingi_raqam}-умумий лимитни очиш", "obj_nomi": nomi,
            "action_url": reverse("limit_yangi", args=[pk]), "bekor_url": _lj_url(joriy),
            "rejim": "limit_yangi",
            "sub_sabab": f"Янги лимит номини (ихтиёрий, масалан «{keyingi_raqam}-босқич») ёзинг — кейин Telegram'ингизга тасдиқлаш коди юборилади. "
                         f"Ҳозирги {joriy.raqam}-лимит фаол қолади.",
            "label_sabab": "Янги лимит номи (ихтиёрий)", "tugma": f"{keyingi_raqam}-лимитни очиш"}
    if request.method != "POST":
        return render(request, "projects/qaytarish_kod.html", dict(ctx0, sabab="", bosqich="sabab"))
    kod = (request.POST.get("kod") or "").strip()
    if not kod:
        nom = " ".join((request.POST.get("sabab") or request.POST.get("nom") or "").split())[:120]
        if not _qayt_kod_yubor(request, "limit_yangi", pk, nomi, nom,
                               matn=f"{nomi} — {keyingi_raqam}-умумий лимитни очиш"
                                    + (f" («{nom}»)" if nom else "") + "."):
            messages.error(request, "Telegramga kod yuborib bo'lmadi — bot bog'lanishini tekshiring.")
            return redirect(_lj_url(joriy))
        return render(request, "projects/qaytarish_kod.html", dict(ctx0, sabab=nom, bosqich="kod"))
    nom, xato = _qayt_kod_tekshir(request, "limit_yangi", pk, kod)
    if xato:
        messages.error(request, xato)
        if "qaytadan" in xato:
            return redirect(_lj_url(joriy))
        return render(request, "projects/qaytarish_kod.html",
                      dict(ctx0, sabab=request.POST.get("sabab", ""), bosqich="kod"))
    with transaction.atomic():
        raqam = (p.limitlar.order_by("-raqam").values_list("raqam", flat=True).first() or 0) + 1
        lim = Limit.objects.create(project=p, raqam=raqam, nom=nom or "", created_by=request.user)
    messages.success(request, f"{raqam}-лимит ochildi (bo'sh). PTO qatorlarni kiritib zanjirga yuboradi; "
                              f"{joriy.raqam}-лимит ham faol qoladi.")
    return redirect(_lj_url(lim))


_PAKET_IMZO = ("snab", "pto2", "director", "prov")      # *_by / *_at — ikkala modelda bir xil nomli


def _paket_imzo_kochir(manba, nishon):
    """Bosqich imzolari (kim/qachon) paketning bir qismidan ikkinchisiga ko'chiriladi."""
    fields = []
    for f in _PAKET_IMZO:
        for suf in ("_by_id", "_at"):
            if getattr(nishon, f + suf) != getattr(manba, f + suf):
                setattr(nishon, f + suf, getattr(manba, f + suf))
                fields.append(f + suf.replace("_id", ""))
    return fields


def _paket_hafta_tasdiqla(request, wk):
    """Paketdagi haftalikni admin tasdig'i (limit tasdiqlangach). Limitdan oshish tekshiruvi yo'q — limit
    hozirgina shu haftalik bilan birga tasdiqlandi; Excel Telegrami limit tasdig'ida yuborilgan."""
    from django.utils import timezone
    wk.status = "approved"
    wk.approved_by = request.user
    wk.approved_at = timezone.now()
    wk.pto_notified = False
    wk.save(update_fields=["status", "approved_by", "approved_at", "pto_notified"])
    _limitga_yangi_materiallar(wk)


def _paket_limitdan(request, req, eski):
    """PAKET 3-bosqich (2026-12-10): limit so'rovi bosqichi o'zgardi — bog'langan haftalik ham ergashadi
    (oldinga, orqaga, qoralamaga, tasdiq, rad). Xabar asl amalning o'zida (bitta) yuboriladi."""
    if req.status == eski or PAKET_YOQ:
        return
    for wk in req.paket_haftalar.exclude(status="approved"):
        with transaction.atomic():
            if req.status == "approved":
                _paket_hafta_tasdiqla(request, wk)
                messages.success(request, f"{wk.week_start:%d.%m}–{wk.week_end:%d.%m} ҳафталик ҳам БИРГА тасдиқланди.")
                continue
            if req.status == "rejected":
                wk.status, wk.paket_limit = "draft", None     # limit rad etildi — hafta PTOga, alohida
                wk.reject_note = ("↩ Умумий лимит рад этилди: " + (req.decision_note or ""))[:500]
                wk.save(update_fields=["status", "paket_limit", "reject_note"])
                continue
            yangi = "draft" if req.status == "draft" else _paket_wk_status(req.status)
            fields = _paket_imzo_kochir(req, wk)
            if wk.status != yangi:
                wk.status = yangi
                fields.append("status")
            if fields:
                wk.save(update_fields=fields)
        if (req.status in ("snab", "pto2", "dir") and eski in (["draft"] + LIM_JARAYON)
                and LIM_JARAYON.index(req.status) > (LIM_JARAYON.index(eski) if eski in LIM_JARAYON else -1)):
            # limit oldinga o'tishida Telegram yo'q edi — paket egasiga bitta xabar
            _wk_xabar(request, wk, wk.status, f"📋 {wk.project.code} — умумий лимит ва {wk.week_start:%d.%m}–"
                                              f"{wk.week_end:%d.%m} ҳафталик сўрови сизга келди "
                                              f"({WK_BOSQICH_NOM.get(wk.status, wk.status)} босқичи). Юборди: {_kim(request.user)}.")


def _paket_haftadan(request, wk, eski):
    """PAKET 3-bosqich: haftalik bosqichi o'zgardi — bog'langan limit so'rovi ham ergashadi."""
    req = wk.paket_limit
    if PAKET_YOQ or wk.status == eski or req is None or req.status in ("approved", "rejected"):
        return
    from django.utils import timezone
    with transaction.atomic():
        yangi = "adm" if wk.status == "submitted" else wk.status
        if yangi not in (["draft"] + LIM_JARAYON):
            return
        fields = _paket_imzo_kochir(wk, req)
        if req.status != yangi:
            req.status = yangi
            fields.append("status")
        if yangi == "draft":
            req.decision_note = (wk.reject_note or "↩ Ҳафталик билан қораламага қайтди")[:500]
            fields.append("decision_note")
        if fields:
            req.edited_by, req.edited_at = request.user, timezone.now()
            req.save(update_fields=fields + ["edited_by", "edited_at"])


@login_required
def limit_request_action(request, pk):
    """Asl amal + «next=jadval» bo'lsa limit jadvaliga qaytarish. PAKET: bog'langan haftalik ergashadi."""
    _r = LimitChangeRequest.objects.filter(pk=pk).first()
    _eski = _r.status if _r else None
    resp = _limit_request_action_asl(request, pk)
    if _r is not None and request.method == "POST":
        _r.refresh_from_db()
        _paket_limitdan(request, _r, _eski)
    if request.POST.get("next") == "jadval" and getattr(resp, "status_code", 0) in (301, 302):
        r0 = LimitChangeRequest.objects.filter(pk=pk).first()
        if r0 is not None:
            return redirect(_lj_url(r0.limit or r0.project.joriy_limit()))
    return resp


@login_required
def weekly_action(request, pk):
    """Asl amal + «next=jadval» bo'lsa limit jadvaliga qaytarish."""
    w0 = WeeklyRequest.objects.filter(pk=pk).first()
    pid = w0.project_id if w0 else None
    _eski = w0.status if w0 else None
    _pq = w0.paket_limit if (w0 and not PAKET_YOQ) else None
    if (request.method == "POST" and request.POST.get("action") == "approve" and _pq is not None
            and _pq.status == "adm" and w0.status == "submitted"):
        # PAKET 3-bosqich: admin haftalikdan tasdiqlasa ham — AVVAL umumiy limit qo'llanadi, keyin haftalik
        _firma_yoki_403(request, w0.project)
        if not is_admin(request.user):
            raise PermissionDenied("Faqat admin tasdiqlaydi.")
        _pq.approve(request.user)
        _pq.refresh_from_db()
        if _pq.status == "approved":
            w0.refresh_from_db()
            if w0.status == "submitted":
                _paket_hafta_tasdiqla(request, w0)
            messages.success(request, f"Умумий лимит ва {w0.week_start:%d.%m}–{w0.week_end:%d.%m} ҳафталик БИРГА тасдиқланди.")
        if request.POST.get("next") == "jadval":
            return redirect(_lj_url(w0.limit or w0.project.joriy_limit()))
        return redirect(reverse("dashboard") + "?tab=tasdiqlar")
    resp = _weekly_action_asl(request, pk)
    if w0 is not None and request.method == "POST":
        w0.refresh_from_db()
        _paket_haftadan(request, w0, _eski)
    if (request.POST.get("next") == "jadval" and pid
            and getattr(resp, "status_code", 0) in (301, 302)):
        return redirect(_lj_url(w0.limit or w0.project.joriy_limit()))
    return resp


@login_required
def limit_request_edit(request, pk):
    """Eski alohida tahrir formasi o'rniga — taklif endi limit jadvalining o'zida
    tahrirlanadi (eski havolalar/xatcho'plar ishlashda davom etsin)."""
    r0 = get_object_or_404(LimitChangeRequest, pk=pk)
    _firma_yoki_403(request, r0.project)
    return redirect(_lj_url(r0.limit or r0.project.joriy_limit()))


@login_required
def weekly_edit(request, pk):
    """Eski alohida haftalik tahrir formasi o'rniga — limit jadvali."""
    w0 = get_object_or_404(WeeklyRequest, pk=pk)
    _firma_yoki_403(request, w0.project)
    return redirect(_lj_url(w0.limit or w0.project.joriy_limit(), korinish="amaldagi"))


@login_required
def xodim_faoliyat(request, pk):
    """FAQAT ADMIN: xodim (shu jumladan bo'shatilgan) tizimga nima kiritganini ko'rish —
    limit so'rovlari, haftalik so'rovlar, to'lovlar, prorab so'rovlari (2026-10-22)."""
    from django.contrib.auth import get_user_model
    from .models import MaterialRequest, Moliya
    if not is_admin(request.user):
        raise PermissionDenied("Faqat admin ko'radi.")
    u = get_object_or_404(get_user_model(), pk=pk)
    prof = getattr(u, "profile", None)
    lim_req = []
    for r in (LimitChangeRequest.objects.filter(requested_by=u).select_related("project", "limit")
              .prefetch_related("proposed_items").order_by("-created_at")[:200]):
        items = list(r.proposed_items.all())
        lim_req.append({"r": r, "soni": len(items), "summa": _money(sum((it.total for it in items), Decimal("0"))),
                        "url": _lj_url(r.limit or r.project.joriy_limit(), korinish="taklif") if r.status in LIM_JARAYON or r.status == "draft"
                        else _lj_url(r.limit or r.project.joriy_limit())})
    haftalar = []
    for w in (WeeklyRequest.objects.filter(created_by=u).select_related("project", "limit")
              .prefetch_related("items").order_by("-week_start")[:300]):
        items = list(w.items.all())
        haftalar.append({"w": w, "soni": len(items), "summa": _money(sum((it.total for it in items), Decimal("0"))),
                         "url": _lj_url(w.limit or w.project.joriy_limit(), hafta=w.id)})
    tolovlar = list(Moliya.objects.filter(yozdi=u).select_related("limit_item__project", "item__request__project").order_by("-created_at")[:200])
    try:
        sorovlar = list(MaterialRequest.objects.filter(created_by=u).select_related("project").order_by("-id")[:200])
    except Exception:
        sorovlar = []
    return render(request, "projects/xodim_faoliyat.html", {
        "u": u, "prof": prof, "lim_req": lim_req, "haftalar": haftalar, "tolovlar": tolovlar, "sorovlar": sorovlar,
        "obyektlar": list(prof.projects.all()) if prof else [],
        "jami": {"lim": len(lim_req), "hafta": len(haftalar), "tolov": len(tolovlar), "sorov": len(sorovlar)},
    })


# ------------------------------------------------------------------ Xodimlar nazorati (2026-11-23)

XODIM_FILTR = (("faol", "Faol"), ("tgsiz", "Botga ulanmagan"), ("kutish", "Tasdiq kutmoqda"),
               ("bosh", "Bo'shatilgan"), ("hammasi", "Hammasi"))


@login_required
def xodimlar(request):
    """FAQAT ADMIN: kim faol, kim bo'shatilgan, kim botga ulanmagan, oxirgi kirish.
    Bo'shatish / qayta tiklash — faqat ASOSIY admin (adminkadagi «Faol» belgisi qoidasi bilan bir xil)."""
    from django.contrib.auth import get_user_model
    from .models import TelegramBindState
    from .roles import is_asosiy_admin
    if not is_admin(request.user):
        raise PermissionDenied("Faqat admin ko'radi.")
    U = get_user_model()
    kutish_ids = set(TelegramBindState.objects.filter(pending_user__isnull=False)
                     .values_list("pending_user_id", flat=True))
    qatorlar = []
    for u in (U.objects.select_related("profile", "profile__firma")
              .prefetch_related("profile__projects").order_by("-is_active", "username")):
        prof = getattr(u, "profile", None)
        tg = bool(prof and (prof.telegram_chat_id or "").strip())
        if u.is_superuser:
            rol = "Admin"
        else:
            rol = (prof.get_role_display() if prof and prof.role else "") or "—"
        qatorlar.append({
            "u": u, "ism": u.get_full_name(), "rol": rol, "tg": tg,
            "kutish": u.pk in kutish_ids,
            "firma": (prof.firma.name if prof and prof.firma_id else ""),
            "obyektlar": [p.code for p in prof.projects.all()] if prof else [],
            "bosh_sana": prof.bosh_sana if prof else None,
            "bosh_sabab": prof.bosh_sabab if prof else "",
        })
    sanoq = {
        "faol": sum(1 for q in qatorlar if q["u"].is_active),
        "tgsiz": sum(1 for q in qatorlar if q["u"].is_active and not q["tg"]),
        "kutish": sum(1 for q in qatorlar if q["kutish"]),
        "bosh": sum(1 for q in qatorlar if not q["u"].is_active),
        "hammasi": len(qatorlar),
    }
    h = request.GET.get("h") or "faol"
    if h not in sanoq:
        h = "faol"
    tanla = {
        "faol": lambda q: q["u"].is_active,
        "tgsiz": lambda q: q["u"].is_active and not q["tg"],
        "kutish": lambda q: q["kutish"],
        "bosh": lambda q: not q["u"].is_active,
        "hammasi": lambda q: True,
    }[h]
    return render(request, "projects/xodimlar.html", {
        "qatorlar": [q for q in qatorlar if tanla(q)],
        "filtrlar": [(k, nom, sanoq[k]) for k, nom in XODIM_FILTR], "h": h,
        "asosiy": is_asosiy_admin(request.user),
    })


@login_required
def xodim_holat(request, pk):
    """POST: amal=bosh (sabab majburiy) — nofaol + Telegram uziladi + sana/sabab yoziladi;
    amal=tikla — qayta faol (Telegram bo'sh qoladi: botda qaytadan ro'yxatdan o'tadi)."""
    from django.contrib.admin.models import CHANGE, LogEntry
    from django.contrib.auth import get_user_model
    from django.contrib.contenttypes.models import ContentType
    from django.utils import timezone
    from .models import TelegramBindState, UserProfile
    from .roles import is_asosiy_admin
    if request.method != "POST":
        return redirect("xodimlar")
    if not is_asosiy_admin(request.user):
        raise PermissionDenied("Xodimni bo'shatish/tiklash — faqat asosiy admin.")
    U = get_user_model()
    u = get_object_or_404(U, pk=pk)
    qayt = redirect(reverse("xodimlar") + "?h=" + (request.POST.get("h") or "faol"))
    if u.pk == request.user.pk:
        messages.error(request, "O'zingizni bo'shata olmaysiz.")
        return qayt
    amal = request.POST.get("amal")
    prof, _ = UserProfile.objects.get_or_create(user=u)
    if amal == "bosh":
        sabab = " ".join((request.POST.get("sabab") or "").split())[:300]
        if not sabab:
            messages.error(request, f"«{u.username}»: bo'shatish sababini yozing.")
            return qayt
        with transaction.atomic():
            u.is_active = False
            u.save(update_fields=["is_active"])
            prof.telegram_chat_id = ""
            prof.bosh_sana = timezone.now()
            prof.bosh_sabab = sabab
            prof.save(update_fields=["telegram_chat_id", "bosh_sana", "bosh_sabab"])
            TelegramBindState.objects.filter(pending_user=u).update(pending_user=None)
        izoh = f"Ishdan bo'shatildi: {sabab}"
        messages.success(request, f"«{u.username}» bo'shatildi — tizimga kira olmaydi, Telegram uzildi.")
    elif amal == "tg_uz":
        # Telegram bog'lanishini uzish (telefon yo'qolgan/almashgan, yoki allaqachon nofaol xodim)
        prof.telegram_chat_id = ""
        prof.save(update_fields=["telegram_chat_id"])
        TelegramBindState.objects.filter(pending_user=u).update(pending_user=None)
        izoh = "Telegram bog'lanishi uzildi"
        messages.success(request, f"«{u.username}»: Telegram uzildi."
                         + (" Qayta kirish uchun botda /start bilan ro'yxatdan o'tadi." if u.is_active else ""))
    elif amal == "tikla":
        with transaction.atomic():
            u.is_active = True
            u.save(update_fields=["is_active"])
            prof.bosh_sana = None
            prof.bosh_sabab = ""
            prof.save(update_fields=["bosh_sana", "bosh_sabab"])
        izoh = "Qayta faollashtirildi (Telegram — qaytadan ro'yxatdan o'tadi)"
        messages.success(request, f"«{u.username}» qayta faol. Kirishdan oldin botda /start bilan "
                                  "qaytadan ro'yxatdan o'tishi kerak.")
    else:
        return qayt
    LogEntry.objects.log_actions(request.user.pk, [u], CHANGE, change_message=izoh, single_object=True)
    return qayt


# ------------------------------------------------------------------ Doimiy yangilik nazorati (2026-11-26)
# Foydalanuvchi talabi: «nima o'zgarish qilsam, hamma o'ziga tegishli userda ko'rinishi kerak — doimiy
# audit qilib tur». Ochiq sahifa har daqiqada /holat/ ga so'rov yuboradi: dastur versiyasi va
# foydalanuvchi ko'radigan obyekt(lar) ma'lumotining «izi» (imzo). O'zgarsa — «yangilang» yozuvi chiqadi.

def _holat_imzo(projs):
    """Obyekt(lar) ma'lumotining qisqa izi: haftalik/limit so'rovlari holati va vaqtlari, limit
    qatorlari, to'lovlar, grafik. Birortasi o'zgarsa — imzo o'zgaradi (arzon aggregate so'rovlar)."""
    import hashlib
    from django.db.models import Count, Max, Q
    from .models import (GrafikKunlik, GrafikRow, GrafikTasdiq, Limit, LimitChangeItem, LimitChangeRequest,
                         Moliya, WeeklyRequest, WeeklyRequestItem)
    qism = []
    wr = WeeklyRequest.objects.filter(project__in=projs)
    qism.append(wr.aggregate(n=Count("id"), m=Max("id"), e=Max("edited_at"), a=Max("approved_at"),
                             d=Max("director_at"), s=Max("snab_at"), p=Max("prov_at"), t=Max("pto2_at")))
    qism.append(sorted(wr.values_list("status").annotate(n=Count("id"))))
    qism.append(WeeklyRequestItem.objects.filter(request__project__in=projs)
                .aggregate(n=Count("id"), m=Max("id")))
    lr = LimitChangeRequest.objects.filter(project__in=projs)
    qism.append(lr.aggregate(n=Count("id"), m=Max("id"), e=Max("edited_at"), d=Max("decided_at"),
                             r=Max("director_at"), p=Max("prov_at"), s=Max("snab_at")))
    qism.append(sorted(lr.values_list("status").annotate(n=Count("id"))))
    qism.append(LimitItem.objects.filter(project__in=projs).aggregate(
        n=Count("id"), u=Max("updated_at"), r=Count("id", filter=Q(tahrir_ruxsat=True))))
    # 2026-12-02: «bitta xodim o'zgartirsa hammada bir xil ko'rinsin» — taklif qatorlari, limit ruxsati, grafik
    qism.append(LimitChangeItem.objects.filter(request__project__in=projs).aggregate(n=Count("id"), m=Max("id")))
    qism.append(Limit.objects.filter(project__in=projs).aggregate(
        n=Count("id"), m=Max("id"), r=Count("id", filter=Q(tahrir_ruxsat=True))))
    mq = Moliya.objects.filter(Q(item__request__project__in=projs) | Q(limit_item__project__in=projs))
    qism.append(mq.aggregate(n=Count("id"), m=Max("id"), t=Max("tahrir_at"), b=Max("bekor_at")))
    qism.append(GrafikRow.objects.filter(project__in=projs).aggregate(n=Count("id"), m=Max("id"), u=Max("updated_at")))
    gt = GrafikTasdiq.objects.filter(project__in=projs)
    qism.append(gt.aggregate(n=Count("id"), m=Max("id"), d=Max("director_at"), p=Max("prov_at"), a=Max("decided_at"),
                             o=Count("id", filter=Q(ochildi=True))))
    qism.append(sorted(gt.values_list("status").annotate(n=Count("id"))))
    qism.append(GrafikKunlik.objects.filter(project__in=projs).aggregate(
        n=Count("id"), y=Max("yuborildi_at"), t=Max("pto_at"), d=Max("dir_at"), p=Max("prov_at"), a=Max("adm_at"),
        r=Max("rad_at")))
    return hashlib.md5(repr(qism).encode("utf-8")).hexdigest()[:16]


@login_required
def holat(request):
    """JSON: {"v": dastur versiyasi, "s": ma'lumot izi}. ?p=<obyekt> — faqat o'sha obyekt (ruxsat bo'lsa)."""
    from django.http import JsonResponse
    from .context_processors import kod_versiya
    from .roles import can_access_project
    projs = visible_projects(request.user)
    pid = request.GET.get("p") or ""
    if pid.isdigit():
        pr = Project.objects.filter(pk=int(pid)).first()
        if pr is not None and can_access_project(request.user, pr):
            projs = Project.objects.filter(pk=pr.pk)
    r = JsonResponse({"v": kod_versiya(), "s": _holat_imzo(projs)})
    r["Cache-Control"] = "no-store"
    return r
