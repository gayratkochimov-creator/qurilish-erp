"""Kunlik arxivni HOZIR yuboradi (baza + hisobotlar ZIP + har firma/obyekt limit Excel'i).

PythonAnywhere «Tasks»da har kuni UTC 19:00 (= Toshkent 00:00) ishga tushirish uchun:
  cd /home/qurilisherp/qurilish-erp && venv/bin/python manage.py kunlik_arxiv
Bugungi sana belgilanadi — sayt tashrifi (middleware) shu kuni qayta yubormaydi.
  --faqat-excel   faqat firma/obyekt Excel'lari (sinov uchun)
"""
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Kunlik arxivni arxiv botga hozir yuboradi"

    def add_arguments(self, parser):
        parser.add_argument("--faqat-excel", action="store_true")

    def handle(self, *args, **o):
        from projects import kunlik_arxiv as K
        if o["faqat_excel"]:
            from projects.auth2fa import admin_chatlar
            from projects.management.commands.telegram_backup import _token_chat
            K._exceller_yubor(_token_chat()[0], admin_chatlar(), timezone.localtime().strftime("%d.%m.%Y %H:%M"))
        else:
            K._saqla(timezone.localtime().strftime("%Y-%m-%d"))
            K.kunlik_yubor()
        self.stdout.write("yuborildi")
