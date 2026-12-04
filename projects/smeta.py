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
BLOKCHA_BELGI = ("↳", ">", "-", "–", "—", "»")   # bo'lim sarlavhasi shu belgi bilan boshlansa — blokcha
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
        q1 = [v if len(v) <= 80 else "" for v in q1]   # sarlavha katagi qisqa; uzun izoh jumlasi sarlavha emas
        if not any(any(k in v for k in KALIT["nom"]) for v in q1):
            continue
        q2 = ["" if c in yash else str(ws.cell(r + 1, c).value or "").strip().lower() for c in range(1, ws.max_column + 1)] \
            if r + 1 <= ws.max_row else [""] * len(q1)
        q2 = [v if len(v) <= 80 else "" for v in q2]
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


def _bk(b):
    """Blok nomi kaliti: katta-kichik harf va bo'sh joy farqi hisobga olinmaydi."""
    return " › ".join(" ".join(q.split()) for q in str(b or "").split("›") if q.strip()).lower()


def _noyob(nom, band):
    """Takrorlangan blok/blokcha (2026-12-01): «Nom» band bo'lsa — «Nom (2)», «Nom (3)» ...
    Foydalanuvchi: «янги блок ва блокча такрорланса битта деб дастур ҳисобламасин»."""
    s, n = nom, 1
    while _bk(s) in band:
        n += 1
        s = f"{nom} ({n})"
    band.add(_bk(s))
    return s[:200]


def noyob_bloklar(qatorlar, band=()):
    """Yangi qatorlardagi bloklarni mavjudlari (band) bilan solishtiradi: bir xil nomli blok — alohida
    «(2)» bo'ladi, uning blokchalari ham ergashadi. Faylning o'zida ham har bir blok allaqachon noyob."""
    band = {_bk(x) for b in band for x in (b, str(b or "").split("›")[0]) if _bk(x)}
    xar = {}
    for q in qatorlar:
        b = q.get("bolim") or ""
        if not _bk(b):
            continue
        if b not in xar:
            ota, _, ich = b.partition("›")
            ota, ich = ota.strip(), ich.strip()
            if ota not in xar:
                xar[ota] = _noyob(ota, band)
            yangi = xar[ota] + (" › " + ich if ich else "")
            xar[b] = _noyob(yangi, band) if ich else xar[ota]
        q["bolim"] = xar[b]
    return qatorlar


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
    xom_b = ""
    band = set()          # faylda TAKRORLANGAN blok/blokcha — alohida «(2)» (2026-12-01)
    for r in range(hdr + 1, ws.max_row + 1):
        if ws.row_dimensions[r].hidden:
            continue
        if len(qatorlar) >= MAX_QATOR:
            raise ValueError(f"Жуда кўп қатор (>{MAX_QATOR}) — файлни бўлиб юкланг.")
        nom = " ".join(str(ws.cell(r, kol["nom"]).value or "").split())
        if bolim_kol:
            b = " ".join(str(ws.cell(r, bolim_kol).value or "").split())
            if b and not _dec(b) and b[:200] != xom_b:
                xom_b = b[:200]
                ota = bolim = _noyob(xom_b, band)
                masul = ""
        if not nom:
            continue
        if str(ws.cell(r, 1).value or "").strip() == "📋":
            continue                 # saytning o'z Exceli: 📋 tafsilot qatori (asosiy qatorda bor)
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
            if sarl.startswith(BLOKCHA_BELGI):
                # blokcha: «↳ Номи» — klaviaturada oson: «> Номи» yoki «- Номи» ham (2026-11-30)
                ich = sarl.lstrip("".join(BLOKCHA_BELGI) + " ").strip()
                bolim = _noyob((f"{ota} › {ich}" if ota else ich)[:200], band)
            else:
                ota = bolim = _noyob(sarl[:200], band)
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
                              boshlangich_qty=Decimal("0"), boshlangich_sum=Decimal("0"), tafsilot=[]) for q in d["q"]]
                # Mavjud qoralama bo'lsa — uning qatorlariga QO'SHILADI; bo'lmasa joriy limit qatorlariga
                dr = lim.requests.filter(status="draft").order_by("-id").first()
                if dr is not None:
                    mavjud = [{"asl_id": it.asl_id, "kind": it.kind, "name": it.name, "unit": it.unit or "",
                               "quantity": it.quantity, "unit_price": it.unit_price,
                               "boshlangich_qty": it.boshlangich_qty or Decimal("0"),
                               "boshlangich_sum": it.boshlangich_sum or Decimal("0"),
                               "note": it.note or "", "bolim": it.bolim or "", "masul": it.masul or "",
                               "tafsilot": it.tafsilot or []}
                              for it in dr.proposed_items.all().order_by("id")]
                else:
                    mavjud = [_lj_qator_dict(li) for li in lim.items.all().order_by("id")]
                # Qoralamada shu nomli blok bo'lsa — yangisi ALOHIDA «(2)» blok (birlashib ketmaydi)
                noyob_bloklar(yangi, {it["bolim"] for it in mavjud})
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



# --------------------------------------------------------------------------- qolip

QOLIP_TURLAR = ("Материал", "Иш ҳақи", "Машина части", "Кўзда тутилмаган")


def qolip_wb():
    """Dasturga MOS Excel qolipi (2026-11-30): «📥 Смета юклаш» shu faylni to'g'ridan o'qiydi.
    Shrift: Times New Roman 14 (foydalanuvchi talabi). Ustunlar: № | Иш тури | Тури | Бирл. | Объём | Нархи | Сумма (formula) | Изоҳ.
    Sariq qator — blok (« · Масъул: » bilan), «↳ ...» — blokcha; «Блок якуни / ЖАМИ» o'qilmaydi."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    SH = "Times New Roman"
    ingichka = Side(style="thin", color="9CA3AF")
    chegara = Border(left=ingichka, right=ingichka, top=ingichka, bottom=ingichka)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Лимит"
    ws.merge_cells("A1:H1")
    ws["A1"] = "УМУМИЙ ЛИМИТ — СМЕТА ҚОЛИПИ"
    ws["A1"].font = Font(name=SH, size=14, bold=True)
    ws["A2"] = "Объект:"
    ws["A2"].font = Font(name=SH, size=14, bold=True)
    ws.merge_cells("A3:H3")
    ws["A3"] = ("Сариқ қатор — БЛОК (номи «Иш тури» устунида, масъул: « · Масъул: Исм»); «> ...» (ёки «↳») — блокча. "
                "Нархи бўш бўлса ҳам бўлади (снабжения нархлайди). «Сумма» ўзи ҳисобланади. "
                "Намуна қаторлари ўрнига ўзингизникини ёзинг.")
    ws["A3"].font = Font(name=SH, size=14, italic=True, color="6B7280")
    ws["A3"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[3].height = 40
    sarl = ["№", "Иш тури", "Тури", "Бирл.", "Объём", "Нархи", "Сумма", "Изоҳ"]
    H = 4
    for c, t in enumerate(sarl, start=1):
        x = ws.cell(H, c, t)
        x.font = Font(name=SH, size=14, bold=True, color="FFFFFF")
        x.fill = PatternFill("solid", fgColor="1E3A8A")
        x.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        x.border = chegara
    namuna = [
        ("blok", "1-блок. Ер ишлари · Масъул: Сардор прораб"),
        ("ish", "Грунт қазиш (экскаватор)", "Машина части", "м3", 1200, 35000, ""),
        ("ish", "Қум", "Материал", "м3", 150, 90000, ""),
        ("ish", "Қўл билан грунт қазиш", "Иш ҳақи", "м3", 80, 25000, ""),
        ("yakun",),
        ("blok", "2-блок. Пардоз ишлари"),
        ("blok", "> Ички пардоз (2-қават)"),
        ("ish", "Шпатлёвка", "Материал", "кг", 500, None, "нархини снабжения қўяди"),
        ("ish", "Девор бўяш", "Иш ҳақи", "м2", 900, 18000, ""),
        ("yakun",),
    ]
    r, n, yak_bosh, yakunlar = H + 1, 0, H + 1, []
    sariq = PatternFill("solid", fgColor="FDE68A")
    for q in namuna:
        if q[0] == "blok":
            ws.cell(r, 2, q[1]).font = Font(name=SH, size=14, bold=True)
            for c in range(1, 9):
                ws.cell(r, c).fill = sariq
                ws.cell(r, c).border = chegara
            n = 0
            yak_bosh = r + 1
        elif q[0] == "ish":
            n += 1
            vals = [n, q[1], q[2], q[3], q[4], q[5], f"=E{r}*F{r}", q[6]]
            for c, v in enumerate(vals, start=1):
                x = ws.cell(r, c, v)
                x.font = Font(name=SH, size=14)
                x.border = chegara
                x.alignment = Alignment(vertical="top", wrap_text=(c in (2, 8)),
                                        horizontal="center" if c in (1, 3, 4) else None)
                if c in (5, 6, 7):
                    x.number_format = "General" if c == 5 else "#,##0"   # «1 200,» kabi ortiqcha vergul chiqmasin
        else:
            ws.cell(r, 2, "Блок якуни:").font = Font(name=SH, size=14, bold=True)
            x = ws.cell(r, 7, f"=SUM(G{yak_bosh}:G{r - 1})")
            x.font = Font(name=SH, size=14, bold=True)
            x.number_format = "#,##0"
            for c in range(1, 9):
                ws.cell(r, c).fill = PatternFill("solid", fgColor="E0E7FF")
                ws.cell(r, c).border = chegara
            yakunlar.append(f"G{r}")
        r += 1
    ws.cell(r, 2, "ЖАМИ:").font = Font(name=SH, size=14, bold=True)
    x = ws.cell(r, 7, "=" + "+".join(yakunlar))
    x.font = Font(name=SH, size=14, bold=True)
    x.number_format = "#,##0"
    for c in range(1, 9):
        ws.cell(r, c).fill = PatternFill("solid", fgColor="D1FAE5")
        ws.cell(r, c).border = chegara
    dv = DataValidation(type="list", formula1='"' + ",".join(QOLIP_TURLAR) + '"', allow_blank=True,
                        promptTitle="Тури", prompt="Рўйхатдан танланг")
    dv.add(f"C{H + 1}:C2000")
    ws.add_data_validation(dv)
    for col, w in zip("ABCDEFGH", (6, 55, 18, 10, 14, 16, 20, 36)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = f"C{H + 1}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    yo = wb.create_sheet("Йўриқнома")
    matn = [
        ("ҚОЛИПНИ ҚАНДАЙ ТЎЛДИРИШ", True),
        ("1. «Лимит» варағида ишлайсиз. Намуна қаторлари ўрнига ўзингизникини ёзинг (сарлавҳа қаторини ўзгартирманг).", False),
        ("2. БЛОК: «Иш тури» устунига блок номини ёзинг, Объём ва Нархи бўш қолсин. Масъул: «1-блок · Масъул: Исм».", False),
        ("3. БЛОКЧА: блок ичида номи олдига «>» белгисини қўйинг: «> Ички пардоз» («↳» ёки «-» ҳам бўлади). "
         "Блокча ўзидан олдинги БЛОКка тегишли бўлади. Янги блок — белгисиз ёзилган сариқ қатор.", False),
        ("4. ҚАТОР: Иш тури, Тури (рўйхатдан), Бирл., Объём — шарт. Нархи — ихтиёрий (бўш бўлса снабжения нархлайди).", False),
        ("5. Тури: Материал / Иш ҳақи / Машина части / Кўзда тутилмаган. Бўш бўлса — юклашда танланган тур.", False),
        ("6. «Блок якуни» ва «ЖАМИ» қаторлари фақат кўриш учун — дастур уларни ўқимайди.", False),
        ("7. Объёми йўқ қатор юкланмайди — кўриб чиқиш саҳифасида рўйхати кўрсатилади.", False),
        ("8. Юклаш: Лимит жадвали → «📥 Excel юклаш» → файл → кўриб чиқиш → «Қораламага қўшиш» → текшириб «Лимитни юбориш».", False),
        ("Амалдаги лимит тасдиқлангунча ўзгармайди — қаторлар фақат ҚОРАЛАМАГА қўшилади.", True),
    ]
    for i, (t, qalin) in enumerate(matn, start=1):
        x = yo.cell(i, 1, t)
        x.font = Font(name=SH, size=14, bold=qalin)
        x.alignment = Alignment(wrap_text=True, vertical="top")
    yo.column_dimensions["A"].width = 120
    return wb


@login_required
def smeta_qolip(request):
    """Dasturga mos limit/smeta Excel qolipini yuklab olish."""
    from urllib.parse import quote

    from django.http import HttpResponse

    from .xl import xl_saqla
    buf = io.BytesIO()
    xl_saqla(qolip_wb(), buf)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = "attachment; filename=\"limit_qolip.xlsx\"; filename*=UTF-8''" + quote("Лимит_қолип.xlsx")
    return resp
