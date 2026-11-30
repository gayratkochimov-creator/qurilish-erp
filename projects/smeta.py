"""Smeta (Excel) -> UMUMIY LIMIT QORALAMASI (2026-11-30).

Oqim: «📥 Смета юклаш» -> fayl -> OLDINDAN KO'RISH (qaysi qatorlar, bloklar, o'tkazilganlar)
-> «Қораламага қўшиш» -> qatorlar umumiy limit qoralamasiga QO'SHILADI (mavjud qoralama/limit
qatorlari saqlanadi) -> PTO tekshirib odatdagidek zanjirga yuboradi. Amaldagi limit tasdiqlanmaguncha
o'zgarmaydi.

Excel formati erkin: sarlavha qatori kalit so'zlar bo'yicha topiladi (ikki qatorli sarlavha ham —
saytning o'z «Эксел» fayli ham o'qiladi):
  nomi:   наименование / иш тури / номи        miqdor: кол-во / число / объём / миқдор
  narx:   цена / нархи                         birlik: ед.изм / бирл.
  izoh:   примечание / изоҳ                    tur:    тури / тип / вид (Материал, Иш ҳақи, ...)
Miqdori/narxi yo'q qator — BO'LIM (blok) sarlavhasi; «Блок якуни / ЖАМИ / Итого» — o'tkaziladi.
Narx majburiy emas (0 — snabjeniye narxlaydi).
"""
import io
import json
import re
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render

KALIT = {
    "nom": ("наимен", "иш тури", "номи", "nomi", "ish turi"),
    "qty": ("кол", "число", "объём", "объем", "hajm", "миқдор", "miqdor"),
    "narx": ("цена", "нарх", "narx"),
    "birl": ("ед", "бирл", "birl", "изм"),
    "izoh": ("изоҳ", "изох", "izoh", "прим", "прем"),
    "tur": ("тури", "turi", "тип", "вид"),
}
JAMI = ("блок якуни", "жами", "итого", "всего", "jami", "blok yakuni")
MAX_QATOR = 3000
MAX_HAJM = 8 * 1024 * 1024


def _dec(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float, Decimal)):
        try:
            return Decimal(str(v))
        except InvalidOperation:
            return None
    s = str(v).replace(" ", "").replace("\xa0", "").replace(",", ".")
    try:
        d = Decimal(s)
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def _tur(v, sukut):
    t = str(v or "").strip().lower()
    if not t:
        return sukut
    if t.startswith(("мат", "mat")):
        return "material"
    if t.startswith(("иш", "ish", "зар", "труд")):
        return "labor"
    if t.startswith(("маш", "mash", "мех", "тех")):
        return "machinery"
    if t.startswith(("кўзда", "кузда", "ko'zda", "kozda", "проч", "бош", "boshqa")):
        return "other"
    return sukut


def _sarlavha(ws):
    """(oxirgi sarlavha qatori, {kalit: ustun}) yoki (None, {})."""
    oxir = min(ws.max_row, 30)
    for r in range(1, oxir + 1):
        q1 = [str(ws.cell(r, c).value or "").strip().lower() for c in range(1, ws.max_column + 1)]
        if not any(any(k in v for k in KALIT["nom"]) for v in q1):
            continue
        q2 = [str(ws.cell(r + 1, c).value or "").strip().lower() for c in range(1, ws.max_column + 1)] \
            if r + 1 <= ws.max_row else [""] * len(q1)
        kol = {}
        for qator in (q1, q2):
            for c, v in enumerate(qator, start=1):
                if not v or c in kol.values():
                    continue
                for k in ("nom", "qty", "narx", "birl", "izoh", "tur"):   # tartib muhim: «иш тури» — nom
                    if k not in kol and any(x in v for x in KALIT[k]):
                        kol[k] = c
                        break
        if "nom" in kol and "qty" in kol:
            ikki = any(any(x in v for ks in ("qty", "narx", "birl") for x in KALIT[ks]) for v in q2 if v)
            return (r + 1 if ikki else r), kol
    return None, {}


def smeta_oqi(fayl, sukut_tur="material"):
    """Excel -> (qatorlar, otkazildi, info). qatorlar: [{kind,name,unit,quantity,unit_price,note,bolim,masul}]"""
    import openpyxl
    wb = openpyxl.load_workbook(fayl, data_only=True, read_only=False)
    ws = wb.worksheets[0]
    for w in wb.worksheets:                          # sarlavhasi bor birinchi varaq
        if _sarlavha(w)[0] is not None:
            ws = w
            break
    hdr, kol = _sarlavha(ws)
    if hdr is None:
        raise ValueError("Сарлавҳа топилмади: «Наименование / Иш тури» ва «Кол-во / Объём» устунлари бўлиши керак.")
    bolim_kol = None
    if kol["nom"] >= 3:                              # № | Бўлим | Номи ... — 2-ustun bo'lim bo'lishi mumkin
        bolim_kol = kol["nom"] - 1 if (kol["nom"] - 1) not in kol.values() else None
    raqamli = [kol[k] for k in ("qty", "narx") if k in kol]
    qatorlar, otkazildi = [], []
    ota, bolim, masul = "", "", ""
    for r in range(hdr + 1, ws.max_row + 1):
        if len(qatorlar) >= MAX_QATOR:
            raise ValueError(f"Жуда кўп қатор (>{MAX_QATOR}) — файлни бўлиб юкланг.")
        nom = " ".join(str(ws.cell(r, kol["nom"]).value or "").split())
        if bolim_kol:
            b = " ".join(str(ws.cell(r, bolim_kol).value or "").split())
            if b and not _dec(b):
                ota, bolim, masul = "", b[:200], ""
        if not nom:
            continue
        past = nom.lower()
        if past.startswith(JAMI) or "— жами" in past or "- жами" in past:
            continue
        qty = _dec(ws.cell(r, kol["qty"]).value)
        narx = _dec(ws.cell(r, kol["narx"]).value) if "narx" in kol else None
        if qty is None and narx is None and not any(_dec(ws.cell(r, c).value) for c in raqamli):
            # BO'LIM sarlavhasi (saytning o'z Exceli: «Блок · Масъул: X», blokcha «↳ ...»)
            m = re.split(r"\s*·\s*Масъул:\s*", nom, maxsplit=1)
            sarl = m[0].strip()
            masul = m[1].strip()[:120] if len(m) > 1 else ""
            if sarl.startswith("↳"):
                bolim = (f"{ota} › {sarl.lstrip('↳ ').strip()}" if ota else sarl.lstrip("↳ ").strip())[:200]
            else:
                ota = bolim = sarl[:200]
            continue
        if qty is None or qty <= 0:
            otkazildi.append({"qator": r, "bolim": bolim, "name": nom[:255], "sabab": "миқдор йўқ"})
            continue
        if narx is None:
            narx = Decimal("0")
        if narx < 0:
            otkazildi.append({"qator": r, "bolim": bolim, "name": nom[:255], "sabab": "нарх манфий"})
            continue
        qatorlar.append({
            "kind": _tur(ws.cell(r, kol["tur"]).value, sukut_tur) if "tur" in kol else sukut_tur,
            "name": nom[:255],
            "unit": " ".join(str(ws.cell(r, kol["birl"]).value or "").split())[:32] if "birl" in kol else "",
            "quantity": qty.quantize(Decimal("0.001")), "unit_price": narx.quantize(Decimal("0.01")),
            "note": " ".join(str(ws.cell(r, kol["izoh"]).value or "").split())[:500] if "izoh" in kol else "",
            "bolim": bolim, "masul": masul,
        })
    return qatorlar, otkazildi, {"varaq": ws.title, "sarlavha": hdr, "ustunlar": kol}


# --------------------------------------------------------------------------- sahifa

def _huquq(request, p, lim):
    from .roles import is_admin, is_pto
    from .views import LIM_JARAYON, _firma_yoki_403
    _firma_yoki_403(request, p)
    if not (is_pto(request.user) or is_admin(request.user)):
        raise PermissionDenied("Сметани ПТО ёки админ юклайди.")
    if lim.requests.filter(status__in=LIM_JARAYON).exists():
        return "Лимит сўрови занжирда турибди — аввал у якунлансин, кейин смета юкланади."
    return None


def _jsonla(qatorlar):
    return [dict(q, quantity=str(q["quantity"]), unit_price=str(q["unit_price"])) for q in qatorlar]


def _guruhla(qatorlar):
    from .views import _money, _qty
    gr, tartib = {}, []
    for q in qatorlar:
        b = q["bolim"] or ""
        if b not in gr:
            gr[b] = {"bolim": b, "rows": [], "jami": Decimal("0")}
            tartib.append(b)
        s = Decimal(str(q["quantity"])) * Decimal(str(q["unit_price"]))
        gr[b]["rows"].append(dict(q, summa_s=_money(s), qty_s=_qty(Decimal(str(q["quantity"]))),
                                  narx_s=_money(Decimal(str(q["unit_price"]))) if q["unit_price"] else ""))
        gr[b]["jami"] += s
    for b in tartib:
        gr[b]["jami_s"] = _money(gr[b]["jami"])
    return [gr[b] for b in tartib]


@login_required
def smeta_yukla(request, pk):
    from .models import Project
    from .views import KINDS, _lj_joriy, _lj_qator_dict, _lj_qoralama_yoz, _lj_url
    p = get_object_or_404(Project, pk=pk)
    lim = _lj_joriy(p, request)
    xato = _huquq(request, p, lim)
    kalit = f"smeta_{p.pk}_{lim.pk}"
    ctx = {"p": p, "lim": lim, "xato": xato, "orqaga": _lj_url(lim),
           "turlar": [("material", "Материал"), ("labor", "Иш ҳақи"), ("machinery", "Машина части"), ("other", "Кўзда тутилмаган")]}
    if request.method == "POST" and not xato:
        amal = request.POST.get("amal")
        if amal == "korish":
            f = request.FILES.get("fayl")
            sukut = request.POST.get("tur") if request.POST.get("tur") in KINDS else "material"
            if not f or not f.name.lower().endswith((".xlsx", ".xlsm")):
                messages.error(request, "Excel файл (.xlsx) танланг.")
            elif f.size > MAX_HAJM:
                messages.error(request, "Файл жуда катта (8 MB дан ортиқ).")
            else:
                try:
                    qatorlar, otkazildi, info = smeta_oqi(io.BytesIO(f.read()), sukut)
                except ValueError as e:
                    messages.error(request, str(e))
                except Exception:
                    messages.error(request, "Файлни ўқиб бўлмади — у Excel (.xlsx) эканини текширинг.")
                else:
                    if not qatorlar:
                        messages.error(request, "Миқдори бор қатор топилмади.")
                    else:
                        request.session[kalit] = json.dumps({"q": _jsonla(qatorlar), "fayl": f.name[:120]})
                        jami = sum((Decimal(str(q["quantity"])) * q["unit_price"] for q in qatorlar), Decimal("0"))
                        from .views import _money
                        ctx.update({"guruhlar": _guruhla(qatorlar), "otkazildi": otkazildi, "info": info,
                                    "soni": len(qatorlar), "jami_s": _money(jami), "fayl": f.name,
                                    "narxsiz": sum(1 for q in qatorlar if not q["unit_price"])})
        elif amal == "qolla":
            raw = request.session.pop(kalit, None)
            if not raw:
                messages.error(request, "Олдин файлни юклаб, кўриб чиқинг (сессия эскирган).")
            else:
                d = json.loads(raw)
                yangi = [dict(q, quantity=Decimal(q["quantity"]), unit_price=Decimal(q["unit_price"]), asl_id=None,
                              boshlangich_qty=Decimal("0"), boshlangich_sum=Decimal("0")) for q in d["q"]]
                # Mavjud qoralama bo'lsa — uning qatorlariga QO'SHILADI; bo'lmasa joriy limit qatorlariga
                dr = lim.requests.filter(status="draft").order_by("-id").first()
                if dr is not None:
                    mavjud = [{"asl_id": it.asl_id, "kind": it.kind, "name": it.name, "unit": it.unit or "",
                               "quantity": it.quantity, "unit_price": it.unit_price,
                               "boshlangich_qty": it.boshlangich_qty or Decimal("0"),
                               "boshlangich_sum": it.boshlangich_sum or Decimal("0"),
                               "note": it.note or "", "bolim": it.bolim or "", "masul": it.masul or ""}
                              for it in dr.proposed_items.all().order_by("id")]
                else:
                    mavjud = [_lj_qator_dict(li) for li in lim.items.all().order_by("id")]
                items = mavjud + yangi
                sums = {k: Decimal("0") for k in KINDS}
                for it in items:
                    if it["kind"] in sums:
                        sums[it["kind"]] += (it["quantity"] * it["unit_price"]).quantize(Decimal("0.01"))
                _lj_qoralama_yoz(request, lim, items, sums)
                messages.info(request, f"📥 Сметадан {len(yangi)} та қатор қораламага қўшилди ({d.get('fayl', '')}). "
                                       "Текшириб, «Лимитни юбориш» билан занжирга юборинг.")
                return redirect(_lj_url(lim, korinish="taklif"))
    return render(request, "projects/smeta_yukla.html", ctx)
