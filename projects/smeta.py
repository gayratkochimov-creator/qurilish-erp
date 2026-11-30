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
    "summa": ("сумма", "summa"),
}
JAMI = ("блок якуни", "жами", "итого", "всего", "jami", "blok yakuni")
MAX_QATOR = 6000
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


def _yashirin_ustun(ws):
    """Yashirin (скрыт) ustunlar raqamlari — smetada hisobga OLINMAYDI (2026-11-30)."""
    h = set()
    for d in ws.column_dimensions.values():
        if d.hidden and d.min:
            h.update(range(d.min, (d.max or d.min) + 1))
    return h


def _sarlavha(ws):
    """(oxirgi sarlavha qatori, {kalit: ustun}) yoki (None, {}). Yashirin ustunlar o'tkaziladi."""
    oxir = min(ws.max_row, 30)
    yash = _yashirin_ustun(ws)
    for r in range(1, oxir + 1):
        q1 = ["" if c in yash else str(ws.cell(r, c).value or "").strip().lower() for c in range(1, ws.max_column + 1)]
        if not any(any(k in v for k in KALIT["nom"]) for v in q1):
            continue
        q2 = ["" if c in yash else str(ws.cell(r + 1, c).value or "").strip().lower() for c in range(1, ws.max_column + 1)] \
            if r + 1 <= ws.max_row else [""] * len(q1)
        kol = {}
        for qator in (q1, q2):
            for c, v in enumerate(qator, start=1):
                if not v or c in kol.values():
                    continue
                for k in ("nom", "qty", "narx", "birl", "izoh", "tur", "summa"):   # tartib muhim: «иш тури» — nom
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
    ws, topildi = wb.worksheets[0], []
    for w in wb.worksheets:
        if w.sheet_state != "visible":
            continue
        h_, k_ = _sarlavha(w)
        if h_ is not None:
            topildi.append((w, h_, k_))
    # «Наименование РАБОТ» (ishlar varag'i, masalan «объём ишлаш учун») — resurslar varag'idan ustun
    for w, h_, k_ in topildi:
        if "работ" in str(w.cell(h_ - 1 if h_ > 1 else h_, k_["nom"]).value or "").lower() + \
                str(w.cell(h_, k_["nom"]).value or "").lower():
            ws = w
            break
    else:
        if topildi:
            ws = topildi[0][0]
    hdr, kol = _sarlavha(ws)
    if hdr is None:
        raise ValueError("Сарлавҳа топилмади: «Наименование / Иш тури» ва «Кол-во / Объём» устунлари бўлиши керак.")
    if _ierarxikmi(ws, hdr):
        q, otk = _ierarxik_oqi(ws, hdr, kol, sukut_tur)
        return q, otk, {"varaq": ws.title, "sarlavha": hdr, "ustunlar": kol, "rejim": "ierarxik"}
    bolim_kol = None
    if kol["nom"] >= 3:                              # № | Бўлим | Номи ... — 2-ustun bo'lim bo'lishi mumkin
        bolim_kol = kol["nom"] - 1 if (kol["nom"] - 1) not in kol.values() else None
    raqamli = [kol[k] for k in ("qty", "narx") if k in kol]
    qatorlar, otkazildi = [], []
    ota, bolim, masul = "", "", ""
    for r in range(hdr + 1, ws.max_row + 1):
        if ws.row_dimensions[r].hidden:
            continue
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


_ISH_RAQAM = re.compile(r"^\d+$")
_RES_RAQAM = re.compile(r"^\d+\.\d+")


def _ierarxikmi(ws, hdr):
    """Resursli smeta: № ustunida «7» — ISH, «7.11» — uning RESURSI (ishchi/mashina/material)."""
    n = 0
    for r in range(hdr + 1, min(ws.max_row, hdr + 400) + 1):
        if _RES_RAQAM.match(str(ws.cell(r, 1).value or "").strip()):
            n += 1
            if n >= 5:
                return True
    return False


def _ierarxik_oqi(ws, hdr, kol, sukut_tur):
    """FAQAT ISHLAR olinadi (foydalanuvchi qarori, 2026-11-30): har ish — bitta limit qatori;
    narxi = ishning o'z narxi/summasi, bo'lmasa RESURSLARI summasi ÷ ish hajmi. Resurs qatorlari
    alohida chiqmaydi. «РАЗДЕЛ ...» — blok, ichidagi sarlavhalar («К-1 (2ШТ)») — blokcha.
    Takrorlangan bo'lim nomi «(2)» bilan ajratiladi (ishlar aralashmasin)."""
    yash = _yashirin_ustun(ws)
    qatorlar, otkazildi = [], []
    ota = bolim = ""
    korilgan, nomlar = {}, {}
    cur = None
    k_sum = kol.get("summa")

    def qiymat(r, k):
        c = kol.get(k)
        return None if (c is None or c in yash) else ws.cell(r, c).value

    def yop():
        nonlocal cur
        if cur is None:
            return
        q = cur["qty"]
        # Ish summasi = o'z summasi (yoki o'z narxi × hajm) + RESURSLARI summasi (smeta jami shunday)
        oz = cur["own_sum"] if cur["own_sum"] is not None else (
            (cur["own_narx"] * q) if (cur["own_narx"] and q is not None) else Decimal("0"))
        jami_ = oz + cur["sum"]
        # «ВЫЧИТАЕТСЯ ПОЗИЦИЯ» (manfiy hajm) — OLDINGI ishning summasidan ayiriladi (smeta jami mos tursin)
        if q is not None and q < 0 and qatorlar and qatorlar[-1]["bolim"] == cur["bolim"]:
            o = qatorlar[-1]
            yangi = max(o["quantity"] * o["unit_price"] + (jami_ or Decimal("0")), Decimal("0"))
            o["unit_price"] = (yangi / o["quantity"]).quantize(Decimal("0.01")) if o["quantity"] else o["unit_price"]
            o["note"] = (o["note"] + " · " if o["note"] else "") + "вычет ҳисобга олинди"
            cur = None
            return
        if q is None or q <= 0:
            otkazildi.append({"qator": cur["r"], "bolim": cur["bolim"], "name": cur["name"][:255], "sabab": "ҳажм йўқ"})
        else:
            # Hajm bazada 3 xonagacha — narx YAXLITLANGAN hajmdan hisoblanadi (summa smetadagidek qolsin)
            q = max(q.quantize(Decimal("0.001")), Decimal("0.001"))
            if cur["own_narx"] and cur["own_sum"] is None and not cur["bola"]:
                narx = cur["own_narx"]
            elif jami_:
                narx = jami_ / q
            else:
                narx = Decimal("0")
            if len(qatorlar) >= MAX_QATOR:
                raise ValueError(f"Жуда кўп иш (>{MAX_QATOR}) — файлни бўлиб юкланг.")
            nom = cur["name"]
            # bir blokda bir xil nomli ish — «(2)», «(3)» (limitda alohida qator bo'lsin)
            kk = (cur["bolim"], nom[:240])
            nomlar[kk] = nomlar.get(kk, 0) + 1
            if nomlar[kk] > 1:
                nom = f"{nom[:240]} ({nomlar[kk]})" + (nom[240:] if len(nom) > 240 else "")
            qatorlar.append({
                "kind": sukut_tur if cur["bola"] else ("material" if (cur["own_narx"] or cur["own_sum"]) else sukut_tur),
                "name": nom[:255], "unit": cur["unit"][:32],
                "quantity": q.quantize(Decimal("0.001")), "unit_price": narx.quantize(Decimal("0.01")),
                "note": (nom[255:].strip()[:500] if len(nom) > 255 else ""), "bolim": cur["bolim"], "masul": "",
            })
        cur = None

    for r in range(hdr + 1, ws.max_row + 1):
        if ws.row_dimensions[r].hidden:
            continue
        a = str(ws.cell(r, 1).value or "").strip()
        nom = " ".join(str(qiymat(r, "nom") or "").split())
        # ustun raqamlari qatori (1 | 2 | 3 ...) — o'tkaziladi
        if a == "1" and nom == str(kol["nom"]):
            continue
        if _RES_RAQAM.match(a):
            if cur is not None:
                s_ = _dec(ws.cell(r, k_sum).value) if (k_sum and k_sum not in yash) else None
                if s_ is None:
                    f_, g_ = _dec(ws.cell(r, kol["qty"] + 1).value), _dec(qiymat(r, "narx"))
                    s_ = (f_ * g_) if (f_ is not None and g_ is not None) else Decimal("0")
                cur["sum"] += s_
                cur["bola"] += 1
            continue
        if _ISH_RAQAM.match(a) and nom:
            yop()
            cur = {"r": r, "name": nom, "unit": " ".join(str(qiymat(r, "birl") or "").split()),
                   "qty": _dec(qiymat(r, "qty")), "own_narx": _dec(qiymat(r, "narx")),
                   "own_sum": _dec(ws.cell(r, k_sum).value) if (k_sum and k_sum not in yash) else None,
                   "sum": Decimal("0"), "bola": 0, "bolim": bolim}
            continue
        yop()
        if not a and nom and not nom.lower().startswith(JAMI) and _dec(qiymat(r, "qty")) is None \
                and (k_sum is None or _dec(ws.cell(r, k_sum).value) is None):
            if nom.upper().startswith(("РАЗДЕЛ", "БЎЛИМ", "BO'LIM")):
                n = korilgan.get(nom, 0) + 1
                korilgan[nom] = n
                ota = bolim = (nom if n == 1 else f"{nom} ({n})")[:200]
            else:
                bolim = (f"{ota} › {nom}" if ota else nom)[:200]
    yop()
    return qatorlar, otkazildi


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
