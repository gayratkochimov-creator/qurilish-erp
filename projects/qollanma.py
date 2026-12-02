"""Foydalanuvchi qo'llanmasi sahifasi (2026-12-02): projects/qollanma.md ni HTML ga aylantiradi.

Matn Claude hujjatidan («Қурилиш ERP — фойдаланувчи қўлланмаси») olingan. Qo'llanma o'zgarsa —
qollanma.md yangilanadi. Kichik markdown to'plami qo'llab-quvvatlanadi: ## sarlavha, abzats,
**qalin**, raqamli/belgili ro'yxat, jadval (| … |). Avval HTML qochiriladi — matn xavfsiz.
"""
import re
from functools import lru_cache
from pathlib import Path

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.html import escape

from .roles import _role, is_admin

MD_FAYL = Path(__file__).with_name("qollanma.md")

# Har rol uchun ASOSIY bo'limlar (raqamlar — qo'llanmadagi «## N.»); 1, 2, 11 — hammaga
ROL_BOLIM = {
    "pto": [4, 5, 6, 8, 9],
    "prorab": [6, 8],
    "snab": [4, 5, 8],
    "director": [3, 4, 5, 6],
    "prov": [3, 4, 5, 6],
    "bux": [7, 9],
    "admin": [3, 4, 6, 10],
}
ROL_NOM = {"pto": "ПТО", "prorab": "Прораб", "snab": "Снабжения", "director": "Директор",
           "prov": "Проверчик", "bux": "Бухгалтер", "admin": "Админ"}


def _inline(t):
    t = escape(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(https?://[^\s<)]+)", r'<a href="\1" target="_blank" rel="noopener">\1</a>', t)
    return t


def _jadval(qatorlar):
    def katak(q):
        return [c.strip() for c in q.strip().strip("|").split("|")]
    bosh = katak(qatorlar[0])
    tana = [katak(q) for q in qatorlar[2:]]
    h = ['<div class="qm-tw"><table class="qm-t"><thead><tr>']
    h += [f"<th>{_inline(c)}</th>" for c in bosh]
    h.append("</tr></thead><tbody>")
    for r in tana:
        h.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>")
    h.append("</tbody></table></div>")
    return "".join(h)


def md_html(md):
    """Qo'llanma markdown → [(raqam, sarlavha, html), ...] bo'limlar ro'yxati."""
    bolimlar, joriy, buf = [], None, []

    def yop():
        if joriy is not None:
            bolimlar.append((joriy[0], joriy[1], "".join(buf)))

    qatorlar = md.splitlines()
    i = 0
    while i < len(qatorlar):
        q = qatorlar[i]
        s = q.strip()
        m = re.match(r"^##\s+(\d+)\.\s*(.+)$", s)
        if m:
            yop()
            joriy, buf = (int(m.group(1)), m.group(2).strip()), []
            i += 1
            continue
        if not s:
            i += 1
            continue
        if s.startswith("|"):
            blok = []
            while i < len(qatorlar) and qatorlar[i].strip().startswith("|"):
                blok.append(qatorlar[i]); i += 1
            buf.append(_jadval(blok))
            continue
        if re.match(r"^\d+\.\s", s) or re.match(r"^[-*]\s", s):
            ol = bool(re.match(r"^\d+\.\s", s))
            elem = []
            while i < len(qatorlar):
                t = qatorlar[i].strip()
                if ol and re.match(r"^\d+\.\s", t):
                    elem.append(re.sub(r"^\d+\.\s+", "", t))
                elif not ol and re.match(r"^[-*]\s", t):
                    elem.append(t[2:].strip())
                elif t and elem and qatorlar[i].startswith("    "):
                    elem[-1] += " " + t
                else:
                    break
                i += 1
            tag = "ol" if ol else "ul"
            buf.append(f"<{tag}>" + "".join(f"<li>{_inline(e)}</li>" for e in elem) + f"</{tag}>")
            continue
        abz = [s]
        i += 1
        while i < len(qatorlar) and qatorlar[i].strip() and not re.match(
                r"^(##|\||\d+\.\s|[-*]\s)", qatorlar[i].strip()):
            abz.append(qatorlar[i].strip()); i += 1
        buf.append(f"<p>{_inline(' '.join(abz))}</p>")
    yop()
    return bolimlar


@lru_cache(maxsize=2)
def _bolimlar(mtime):
    return md_html(MD_FAYL.read_text(encoding="utf-8"))


def foydalanuvchi_roli(user):
    return "admin" if is_admin(user) else (_role(user) or "")


@login_required
def qollanma(request):
    bolimlar = _bolimlar(MD_FAYL.stat().st_mtime)
    rol = foydalanuvchi_roli(request.user)
    asosiy = set(ROL_BOLIM.get(rol, []))
    royxat = [{"n": n, "nom": nom, "html": html, "asosiy": n in asosiy} for n, nom, html in bolimlar]
    return render(request, "projects/qollanma.html", {
        "bolimlar": royxat,
        "asosiylar": [b for b in royxat if b["asosiy"]],
        "rol_nom": ROL_NOM.get(rol, ""),
        "asosiy_bor": bool(asosiy),
    })
