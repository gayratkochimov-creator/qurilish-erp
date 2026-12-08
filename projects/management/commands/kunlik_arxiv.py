"""Kunlik arxivni HOZIR yuboradi (baza + hisobotlar ZIP + har firma/obyekt limit Excel'i).

PythonAnywhere «Tasks»da har kuni UTC 16:00 (= Toshkent 21:00) ishga tushirish uchun:
  cd /home/qurilisherp/qurilish-erp && venv/bin/python manage.py kunlik_arxiv
Bugungi sana belgilanadi — sayt tashrifi (middleware) shu kuni qayta yubormaydi.
21:00 dan oldin yoki bugun allaqachon yuborilgan bo'lsa — hech narsa qilmaydi (eski 00:00 Task
ikkinchi marta yubormasin); majburan: --hozir
  --faqat-excel   faqat limit Excel ZIP'lari (sinov uchun)
"""
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Kunlik arxivni arxiv botga hozir yuboradi"

    def add_arguments(self, parser):
        parser.add_argument("--faqat-excel", action="store_true")
        parser.add_argument("--hozir", action="store_true", help="vaqt/sana tekshiruvisiz yuborish")

    def handle(self, *args, **o):
        from projects import kunlik_arxiv as K
        if o["faqat_excel"]:
            from projects.auth2fa import admin_chatlar
            from projects.management.commands.telegram_backup import _token_chat
            K._exceller_yubor(_token_chat()[0], admin_chatlar(), timezone.localtime().strftime("%d.%m.%Y %H:%M"))
        else:
            now = timezone.localtime()
            bugun = now.strftime("%Y-%m-%d")
            if not o["hozir"] and (now.hour < K.YUBORISH_SOAT or K._oxirgi_sana(yangila=True) == bugun):
                self.stdout.write(f"o'tkazildi: arxiv {K.YUBORISH_SOAT}:00 da (bugun yuborilgan yoki vaqti emas); majburan --hozir")
                return
            K._saqla(bugun)
            K.kunlik_yubor()
        self.stdout.write("yuborildi")
