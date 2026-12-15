# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Internal staff of one construction company group (several firmas, many building sites / obyektlar). No external customers. Every role works its own stage of the same flow, and all roles matter equally:

- **PTO** prepares the overall limit (umumiy limit) and weekly requests (haftalik so'rov) for each obyekt; starts the approval chain.
- **Snab** (supply) prices rows, receives goods into the warehouse (prixod).
- **Prorab** (site foreman) sends material requests, accepts deliveries on site, records what was used; view-only on limits.
- **Direktor**, **Proverchik** (checker), **Admin** approve or return requests in the chain.
- **Buxgalter** reads firma-wide figures; never edits or approves.

Office staff work on desktop computers with large screens; prorab and snab often open the system on a phone at the site.

## Product Purpose

Keep construction spending inside an approved limit. PTO defines the limit per obyekt in four categories (material, ish haqi, mashina chasti, ko'zda tutilmagan xarajatlar), money is drawn down through weekly requests, and every change passes a fixed approval chain: PTO → Snab → PTO (xulosa) → Direktor → Proverchik → Admin. Success means: nobody spends past the limit without an approved change, every number has a signature trail, and each person sees immediately what is waiting on them.

## Positioning

Built for this company's exact process, not a generic ERP: the limit is controlled by quantity, money by current price (narx farqi analysis); limits are entered manually and are deliberately NOT tied to a smeta; one single entry screen (limit jadvali) serves both overall and weekly limits; Telegram is the notification and 2FA channel.

## Operating Context

- Django server-rendered web app on PythonAnywhere; the server database is the source of truth.
- UI language is Uzbek, switchable Latin / Cyrillic (Кирилл) on every page.
- Screens used daily: dashboard (Boshqaruv paneli, Tasdiqlar queue), limit jadvali (Excel-like table), ombor (prixod / rasxod / ostatka), grafik ishlar, prorab so'rovlari, M-29 reja-fakt, Excel exports.
- Telegram bot: login codes, approval notices, document archive.

## Capabilities and Constraints

- Roles and firma isolation: each user sees only their firma / assigned obyektlar.
- Approval chain with stage-scoped edit rights; returns go back to the sender with a reason; change notes (izoh) or the user's name are recorded on every edit.
- Users rely on Excel habits: wide tables, inline editing, live totals, keyboard entry.
- Large sums (billions of so'm); numbers must stay readable (mln / mlrd shortening in charts, full values in tables).
- Server is a small shared host; heavy pages and polling already feel slow — avoid adding weight.
- Decided by the user, do not reopen: no Excel import, no smeta link, no banner messages for the chain (Telegram only), the old dashboard layout stays (a redesigned panel was rejected 2026-10-06).

## Brand Commitments

Name: «Qurilish ERP». Internal tool; no marketing voice. Plain, short Uzbek labels.

## Evidence on Hand

Real production data on the server (firmas, obyektlar, limits, weekly requests). Hero photo `projects/static/img/hero_qurilish.jpg`. No testimonials or external claims — none should be invented.

## Product Principles

1. The number is the product: every figure must be correct, traceable, and match between screens.
2. Show each person what waits on them first.
3. Excel-level speed for data entry; nothing that slows typing.
4. Never lose or silently change approved data; every change leaves a trace.
5. Works on the office desktop and on a phone at the site.

## Accessibility & Inclusion

Mixed technical skill; many users are not computer-savvy. Clear Uzbek wording in both scripts, large readable numbers, touch-friendly controls for site staff on phones.
