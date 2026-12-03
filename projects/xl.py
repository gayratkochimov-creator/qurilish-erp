"""Excel eksport xavfsizligi (audit M3, 2026-11-12).

openpyxl «=» bilan boshlangan HAR QANDAY matnni formula deb yozadi. Foydalanuvchi qator nomi yoki
izohga «=HYPERLINK(...)» kabi narsa yozsa, u direktor/admin faylni ochganda ishlab ketadi.
Bu yerda fayl saqlanishidan oldin barcha kataklar tekshiriladi: dastur O'ZI yozadigan oddiy
formulalar (katak manzillari, + - * /, SUM/IF/MAX ...) qoladi, qolgani ODDIY MATNGA aylanadi.
"""
import re


def _tez_stil_ornat():
    """TEZLIK (2026-12-03): openpyxl har katakka stil berilganda (x.font = F) stil obyektining hash'ini
    QAYTA hisoblaydi — 500 qatorli limit Excelida bu 300 000+ marta, ~6 soniya. Bir xil OBYEKT qayta
    berilganda indeks keshdan olinadi (kesh varaqning stil ro'yxatida — kitob bilan birga o'chadi).
    Natijaviy fayl aynan bir xil: indeks xuddi o'sha coll.add() dan olingan."""
    from openpyxl.styles.cell_style import StyleArray
    from openpyxl.styles.styleable import StyleDescriptor
    if getattr(StyleDescriptor, "_tez", False):
        return

    def __set__(self, instance, value):
        coll = getattr(instance.parent.parent, self.collection)
        kesh = coll.__dict__.get("_tez_kesh")
        if kesh is None:
            kesh = coll.__dict__["_tez_kesh"] = {}
        hit = kesh.get(id(value))
        if hit is None or hit[0] is not value:
            hit = kesh[id(value)] = (value, coll.add(value))
        if not getattr(instance, "_style"):
            instance._style = StyleArray()
        setattr(instance._style, self.key, hit[1])

    StyleDescriptor.__set__ = __set__
    StyleDescriptor._tez = True


_tez_stil_ornat()

_FN_OK = {"SUM", "SUMIF", "IF", "OR", "AND", "N", "MAX", "MIN", "ROUND", "ABS"}
_BELGI = re.compile(r"^=[A-Z0-9+\-*/().,:;<>=$% ]*$")
_FN = re.compile(r"([A-Z]+)\(")
_MATN = re.compile(r'"[^"]*"')     # formuladagi matn literali ("" yoki "Материал") — o'zi xavfsiz


def formula_xavfsiz(v):
    """Dastur yozadigan formulalar ko'rinishimi? Xavf FUNKSIYADA (HYPERLINK, WEBSERVICE, DDE...) —
    shuning uchun faqat ruxsat etilgan funksiyalar va oddiy belgilar qoladi; matn literallari
    (masalan SUMIF sharti) tekshiruvdan oldin olib tashlanadi."""
    s = _MATN.sub("", str(v))
    if not _BELGI.match(s):
        return False
    return all(fn in _FN_OK for fn in _FN.findall(s))


def formulalar(wb):
    """Qolip (template) fayldagi mavjud formulalar — ular ishonchli, tegilmaydi."""
    out = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.data_type == "f":
                    out[(ws.title, c.coordinate)] = c.value
    return out


def xl_tozala(wb, ishonchli=None):
    """Shubhali «formula»larni matnga aylantiradi. Nechta katak o'zgarganini qaytaradi."""
    ishonchli = ishonchli or {}
    n = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.data_type != "f" or not isinstance(c.value, str):
                    continue
                if ishonchli.get((ws.title, c.coordinate)) == c.value:
                    continue
                if not formula_xavfsiz(c.value):
                    c.data_type = "s"      # formula emas — oddiy matn bo'lib yoziladi
                    n += 1
    return n


def xl_saqla(wb, buf, ishonchli=None):
    xl_tozala(wb, ishonchli)
    wb.save(buf)
