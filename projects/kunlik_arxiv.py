"""Kunlik AVTO arxiv — har kuni arxiv botga o'zi yuboradi.

PythonAnywhere bepul tarifida rejalashtirilgan vazifalar yo'q, shuning
uchun «birinchi tashrif» usuli: saytga KUNNING BIRINCHI so'rovi kelganda
fon oqimida (threadda) admin chatiga yuboriladi:
  1) Baza zaxirasi (db.sqlite3 nusxasi)
  2) Hisobotlar ZIP — har obyekt: UMUMIY LIMIT ICHI (tarkibi) +
     HAFTALIK SO'ROVLAR + ombor qoldig'i
  3) HAR FIRMA va HAR OBYEKT limit Excel'i — saytdagi «Эксел» tugmasi bilan bir xil

Vaqti — Toshkent 21:00 (2026-12-08, foydalanuvchi: «21:00 маълумотлар келиши керак, 00:00 шарт эмас»):
`python manage.py kunlik_arxiv` — PythonAnywhere «Tasks» UTC 16:00 (= Toshkent 21:00).
Excel'lar: ADMIN — barcha obyektlar ZIP; DIREKTOR va PROVERCHIK — o'z obyektlari ZIP.
PTO va PRORAB — admin tasdiqlagan zahoti o'sha obyekt Excel'i (tasdiq_excel_yubor).

Oxirgi yuborilgan sana BASE_DIR/.kunlik_arxiv.txt da saqlanadi.
Lokal (DEBUG) rejimda ishlamaydi — faqat serverda.
"""
import threading

from django.conf import settings
from django.utils import timezone

_BELGI = None  # jarayon ichida keshlangan oxirgi sana


def _fayl():
    return settings.BASE_DIR / ".kunlik_arxiv.txt"


def _oxirgi_sana(yangila=False):
    """yangila=True — faylдан қайта ўқийди: бир неча web ishchi (pullik tarif) ва Tasks
    (manage.py kunlik_arxiv) сана ёзган бўлса, эски кеш туфайли архив ИККИ марта кетмасин (2026-11-29)."""
    global _BELGI
    if _BELGI is not None and not yangila:
        return _BELGI
    try:
        _BELGI = _fayl().read_text().strip()
    except OSError:
        _BELGI = ""
    return _BELGI


def _saqla(sana):
    global _BELGI
    _BELGI = sana
    try:
        _fayl().write_text(sana)
    except OSError:
        pass


def _hajm(yol):
    """Papka hajmi (bayt) — simlinklar sanalmaydi (PythonAnywhere umumiy paketlari)."""
    import os
    jami = 0
    for root, dirs, files in os.walk(yol):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for f in files:
            fp = os.path.join(root, f)
            try:
                if not os.path.islink(fp):
                    jami += os.path.getsize(fp)
            except OSError:
                pass
    return jami


def disk_holati():
    """Serverdagi joy: {'used_mb','quota_mb','pct','free_mb','matn','ogoh'} — kunlik xabar uchun
    (foydalanuvchi talabi, 2026-10-23). Kvota: env DISK_QUOTA_MB (sukut 512 — PythonAnywhere bepul)."""
    import os
    from pathlib import Path
    MB = 1024 * 1024
    quota = int(os.environ.get("DISK_QUOTA_MB") or getattr(settings, "DISK_QUOTA_MB", 512) or 512)
    base = Path(settings.BASE_DIR)
    home = Path.home()
    # Loyiha papkasi + foydalanuvchi keshlari (PythonAnywhere kvotasiga kiradi); butun home emas —
    # lokal kompyuterda home o'nlab GB bo'ladi
    used = _hajm(base)
    for q in (home / ".cache", home / ".local"):
        if q.exists() and not str(base).startswith(str(q)):
            used += _hajm(q)
    qism = []
    for nom, yol in (("baza", base / "db.sqlite3"), ("media", base / "media"), ("venv", base / "venv"),
                     ("git", base / ".git"), ("pip kesh", home / ".cache")):
        try:
            h = yol.stat().st_size if yol.is_file() else (_hajm(yol) if yol.exists() else 0)
        except OSError:
            h = 0
        if h >= MB:
            qism.append(f"{nom} {h / MB:.0f}")
    used_mb = used / MB
    pct = used_mb / quota * 100 if quota else 0
    free_mb = max(0.0, quota - used_mb)
    belgi = "🔴" if pct >= 90 else ("🟡" if pct >= 75 else "🟢")
    matn = (f"{belgi} Disk: {used_mb:.0f} / {quota} MB ({pct:.0f}%) · bo'sh {free_mb:.0f} MB"
            + (f"\n   ({', '.join(qism)} MB)" if qism else ""))
    return {"used_mb": used_mb, "quota_mb": quota, "pct": pct, "free_mb": free_mb, "matn": matn, "ogoh": pct >= 80}


def obyekt_exceller(qs=None):
    """Кунлик архив учун ҲАР ФИРМА ва ҲАР ОБЪЕКТ лимит Excel'и — сайтдаги «Эксел» тугмаси билан
    АЙНАН бир хил файл (lim_excel_fayl). Қайтаради: [(firma_nomi, [(Project, bytes, fayl_nomi), ...]), ...]
    Лимити ҳам, ҳафталиги ҳам йўқ (бўш) объектлар ўтказиб юборилади."""
    from projects.models import Project
    from projects.views import lim_excel_fayl
    guruh = {}
    for p in (qs if qs is not None else Project.objects.all()).select_related("firma").order_by("code"):
        lim = p.joriy_limit(yarat=False)
        if lim is None or not (lim.items.exists() or p.weekly_requests.filter(limit=lim).exists()):
            continue
        data, fn, _ = lim_excel_fayl(p, lim)
        firma = p.firma.name if p.firma_id else "Фирмасиз"
        guruh.setdefault(firma, []).append((p, data, fn))
    return sorted(guruh.items(), key=lambda x: x[0].lower())


def excel_zip(guruhlar):
    """obyekt_exceller() natijasi -> bitta ZIP (ichida firma papkalari, har obyekt «Эксел» fayli)."""
    import io as _io
    import zipfile
    buf = _io.BytesIO()
    bor = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for firma, obyektlar in guruhlar:
            papka = "".join(c for c in firma if c not in '\\/:*?"<>|').strip() or "Фирма"
            for p, data, fn in obyektlar:
                nom = f"{papka}/{fn}"
                if nom in bor:                          # ikki obyekt nomi bir xil bo'lsa
                    nom = f"{papka}/{p.code}_{fn}"
                bor.add(nom)
                z.writestr(nom, data)
    return buf.getvalue()


def kunlik_oluvchilar():
    """21:00 dagi Excel ZIP oluvchilari (adminlardan tashqari): DIREKTOR va PROVERCHIK —
    [(UserProfile, Project queryset)]. Obyektlar: profilga biriktirilganlari; biriktirilmagan bo'lsa —
    ko'ra oladiganlari (direktor — o'z firmasi, proverchik — hammasi)."""
    from projects.models import UserProfile
    from projects.roles import visible_projects
    natija = []
    for prof in (UserProfile.objects.filter(role__in=["director", "prov"], user__is_active=True,
                                            user__is_superuser=False)
                 .exclude(telegram_chat_id="").select_related("user")):
        qs = prof.projects.all()
        if not qs.exists():
            qs = visible_projects(prof.user)
        natija.append((prof, qs))
    return natija


def _tg_hujjat(token):
    from projects.management.commands.telegram_backup import _api

    def yubor(chat, fn, data, caption):
        _api(token, "sendDocument", fields={"chat_id": chat, "caption": caption}, files={"document": (fn, data)})
    return yubor


def _exceller_yubor(token, chatlar, now, yubor=None):
    """Limit Excel'lari ZIP bo'lib (2026-12-08): adminlarga — BARCHA obyektlar, direktor va
    proverchikka — o'z obyektlari. yubor(chat, fayl_nomi, bytes, izoh) — testda almashtiriladi."""
    from projects.auth2fa import _log_xato
    yubor = yubor or _tg_hujjat(token)
    stamp = timezone.localtime().strftime("%Y%m%d")
    try:
        g = obyekt_exceller()
        if g:
            z = excel_zip(g)
            soni = sum(len(o) for _, o in g)
            for chat in chatlar:
                try:
                    yubor(chat, f"limitlar_{stamp}.zip", z,
                          f"📊 Лимит жадваллари (Excel) — {len(g)} та фирма, {soni} та объект\n{now}")
                except Exception as e:
                    _log_xato("kunlik_arxiv_excel", f"admin {chat}: {e}")
    except Exception as e:
        _log_xato("kunlik_arxiv_excel", f"admin zip: {e}")
    adm = {str(c) for c in chatlar}
    for prof, qs in kunlik_oluvchilar():
        chat = str(prof.telegram_chat_id).strip()
        if chat in adm:
            continue
        try:
            g = obyekt_exceller(qs)
            if not g:
                continue
            soni = sum(len(o) for _, o in g)
            yubor(chat, f"limitlar_{stamp}.zip", excel_zip(g),
                  f"📊 Лимит жадваллари (Excel) — {soni} та объект\n{now}")
        except Exception as e:
            _log_xato("kunlik_arxiv_excel", f"{prof.user.username}: {e}")


# Admin TASDIQLAGACH — obyekt PTO va prorabiga o'sha obyekt limit Excel'i (2026-12-08)
_YUBORUVCHI = None   # testlar: yubor(chat, fayl_nomi, bytes, izoh) — sinxron, Telegram'siz


def tasdiq_oluvchilar(p):
    """Obyektga biriktirilgan faol PTO va prorab (Telegram bog'langan)."""
    from projects.models import UserProfile
    return list(UserProfile.objects.filter(role__in=["pto", "prorab"], projects=p, user__is_active=True)
                .exclude(telegram_chat_id="").select_related("user"))


def _tasdiq_yubor(project_id, sabab, yubor, fon):
    from projects.auth2fa import _log_xato
    try:
        from projects.models import Project
        from projects.views import lim_excel_fayl
        p = Project.objects.get(pk=project_id)
        oluvchilar = tasdiq_oluvchilar(p)
        lim = p.joriy_limit(yarat=False)
        if not oluvchilar or lim is None:
            return
        if yubor is None:
            from projects.management.commands.telegram_backup import _token_chat
            token = _token_chat()[0]
            if not token:
                return
            yubor = _tg_hujjat(token)
        data, fn, _ = lim_excel_fayl(p, lim)
        izoh = (f"✅ {sabab}\n📍 {p.code} · {p.name}\n📊 Лимит жадвали (Excel) · "
                f"{timezone.localtime().strftime('%d.%m.%Y %H:%M')}")
        for prof in oluvchilar:
            try:
                yubor(str(prof.telegram_chat_id).strip(), fn, data, izoh)
            except Exception as e:
                _log_xato("tasdiq_excel", f"{prof.user.username}: {e}")
    except Exception as e:
        _log_xato("tasdiq_excel", str(e))
    finally:
        if fon:
            from django.db import connection
            connection.close()


def tasdiq_excel_yubor(project_id, sabab):
    """Admin tasdiqlagach (tranzaksiya yakunlangach) fonda yuboradi — sahifa kutmaydi."""
    from django.db import transaction

    def ishga():
        if _YUBORUVCHI is not None:
            _tasdiq_yubor(project_id, sabab, _YUBORUVCHI, False)
        elif not settings.DEBUG:
            threading.Thread(target=_tasdiq_yubor, args=(project_id, sabab, None, True), daemon=True).start()
    transaction.on_commit(ishga)


def kunlik_yubor():
    """Fonda: baza zaxirasi + hisobotlar ZIP -> admin (arxiv) chatiga. Xabarda server diski ham."""
    import os

    from projects.auth2fa import _log_xato
    from projects.management.commands.telegram_backup import (
        _api, _sqlite_snapshot, _token_chat,
    )
    try:
        from projects.auth2fa import admin_chatlar, baza_chatlar
        token = _token_chat()[0]
        chatlar = admin_chatlar()
        if not (token and chatlar):
            return
        now = timezone.localtime().strftime("%d.%m.%Y %H:%M")
        stamp = timezone.localtime().strftime("%Y%m%d")
        try:
            disk = disk_holati()
        except Exception as e:
            _log_xato("kunlik_arxiv_disk", str(e))
            disk = {"matn": "💽 Disk: o'lchab bo'lmadi", "ogoh": False, "pct": 0, "free_mb": 0}

        # 1) Baza zaxirasi
        try:
            snap = _sqlite_snapshot(settings.DATABASES["default"]["NAME"])
            try:
                with open(snap, "rb") as f:
                    data = f.read()
                for chat in baza_chatlar():     # to'liq baza — faqat asosiy chat / asosiy admin
                    _api(token, "sendDocument",
                         fields={"chat_id": chat,
                                 "caption": f"🗄 Kunlik AVTO zaxira (baza)\n{now}"},
                         files={"document": (f"qurilish_erp_{stamp}.sqlite3", data)})
            finally:
                try:
                    os.remove(snap)
                except OSError:
                    pass
        except Exception as e:
            _log_xato("kunlik_arxiv_baza", str(e))

        # 2) Hisobotlar ZIP: har obyekt umumiy limiti ICHI bilan + haftaliklar + ombor
        try:
            from projects.views import build_hisobotlar_zip
            z = build_hisobotlar_zip()
            for chat in chatlar:
                _api(token, "sendDocument",
                     fields={"chat_id": chat,
                             "caption": (f"📚 Kunlik AVTO hisobot\n"
                                         f"Har obyekt: umumiy limit ICHI + haftalik so'rovlar + ombor qoldig'i\n{now}\n"
                                         f"{disk['matn']}")},
                     files={"document": (f"hisobotlar_{stamp}.zip", z)})
        except Exception as e:
            _log_xato("kunlik_arxiv_zip", str(e))
        # 2b) Har firma va har obyekt limit Excel'i — «Эксел» tugmasidagidek (2026-11-28)
        try:
            _exceller_yubor(token, chatlar, now)
        except Exception as e:
            _log_xato("kunlik_arxiv_excel", str(e))
        # 3) Disk to'lib borayotgan bo'lsa — alohida ogohlantirish
        try:
            if disk.get("ogoh"):
                for chat in chatlar:
                    _api(token, "sendMessage",
                         fields={"chat_id": chat,
                                 "text": (f"⚠️ SERVER DISKI {disk['pct']:.0f}% to'ldi — bo'sh {disk['free_mb']:.0f} MB.\n"
                                          f"Tozalash: pip kesh, __pycache__, eski zip/log; yoki tarifni oshirish.\n{now}")})
        except Exception as e:
            _log_xato("kunlik_arxiv_disk_ogoh", str(e))
    except Exception as e:
        try:
            _log_xato("kunlik_arxiv", str(e))
        except Exception:
            pass


# Arxiv Toshkent 21:00 da (2026-12-08): kunning birinchi tashrifi 21:00 dan oldin kelsa,
# fon oqimi 21:00 gacha kutib turadi; 21:00 dan keyin kelsa — darhol yuboriladi
YUBORISH_SOAT = 21
_KUTMOQDA = False


def _kutib_yubor(bugun):
    """21:00 gacha kutadi (har daqiqada tekshiradi), so'ng yuboradi. Worker qayta
    ishga tushsa — sana belgilanmagani uchun keyingi tashrif yana navbatga qo'yadi."""
    import time as _t
    global _KUTMOQDA
    try:
        while True:
            now = timezone.localtime()
            if now.strftime("%Y-%m-%d") != bugun:      # kun o'tib ketdi — bugungisi keyingi tashrifda
                return
            if now.hour >= YUBORISH_SOAT:
                break
            _t.sleep(60)
        if _oxirgi_sana(yangila=True) == bugun:        # boshqa oqim / Tasks allaqachon yubordi
            return
        _saqla(bugun)
        kunlik_yubor()
    finally:
        _KUTMOQDA = False


class KunlikArxivMiddleware:
    """Kunning birinchi so'rovida kunlik arxivni fon oqimida yuboradi — ish vaqtidan tashqarida."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        global _KUTMOQDA
        if not settings.DEBUG:  # faqat serverda (lokal sinovda emas)
            now = timezone.localtime()
            bugun = now.strftime("%Y-%m-%d")
            if _oxirgi_sana() != bugun and _oxirgi_sana(yangila=True) != bugun and not _KUTMOQDA:
                if now.hour < YUBORISH_SOAT:
                    _KUTMOQDA = True
                    threading.Thread(target=_kutib_yubor, args=(bugun,), daemon=True).start()
                else:
                    _saqla(bugun)  # poyga bo'lmasin — avval belgilab qo'yamiz
                    threading.Thread(target=kunlik_yubor, daemon=True).start()
        return self.get_response(request)
