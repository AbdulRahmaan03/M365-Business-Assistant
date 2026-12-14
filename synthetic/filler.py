"""Everyday DemoCo traffic around the planted facts: realistic distractors for search, triage and scheduling.

Template-based and seeded, so the same seed always gives the same company.
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta

from .people import GROUP_CHATS, ME, PARTNERS, SECOND, SITES, STAFF, person
from .world import ANCHOR, DUBAI, FUTURE_END, HISTORY_START, Chat, ChatMessage, Event, File, Mail, World

CITIES = ["Dubai", "Abu Dhabi", "Sharjah", "Al Ain", "Ajman", "Ras Al Khaimah", "Fujairah"]
CITIES_AR = ["دبي", "أبوظبي", "الشارقة", "العين", "عجمان", "رأس الخيمة", "الفجيرة"]
MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر",
             "ديسمبر"]  # fmt: skip
ZONES = ["zone A", "zone B", "zone C", "zone D", "the cold room", "loading bay 2"]
ITEMS = ["stretch film", "pallet labels", "safety boots", "hand pallet trucks", "barcode scanners", "cartons"]
VENDORS = ["Falcon Freight", "Dune Packaging", "Desert Safety Supplies", "Oasis Office Supplies", "Pearl Forklifts"]
CUSTOMERS = ["Gulf Retail Partners", "Marina Home Stores", "Oasis Pharmacy Group", "Palm Electronics"]

# (subject, body). Slots: {first} recipient, {sender} sender's first name, {date}, {month}, {n}, {m}, {city},
# {zone}, {item}, {vendor}, {customer}, {shipment}, {num}, {week}, {amount}
OPS_EN = [
    ("Dispatch plan for {date}", "Hi {first},\n\nThe dispatch plan for {date} is ready: {n} trucks and {m} deliveries, "
     "mostly to {city}. No changes to the usual loading times.\n\nRegards,\n{sender}"),
    ("Pallet count - {zone}", "Hi {first},\n\nThe cycle count for {zone} is done: {n} pallets counted, {m} "
     "discrepancies, all explained by pending transfers.\n\n{sender}"),
    ("Late delivery - shipment {shipment}", "Hi {first},\n\nShipment {shipment} to {city} arrived {n} hours late "
     "because of traffic on the E11. The customer has been informed.\n\n{sender}"),
    ("Supplier delay: {vendor}", "Hi {first},\n\n{vendor} says the next order of {item} will be {n} days late. "
     "We have stock for about {m} days.\n\n{sender}"),
    ("Customer query from {customer}", "Hi {first},\n\n{customer} asked whether we can add a Saturday collection "
     "for {city}. Can we discuss at the ops sync?\n\n{sender}"),
    ("Purchase request PR-{num}", "Hi {first},\n\nPlease approve purchase request PR-{num} for {item}, total AED "
     "{amount}. Quotes are in the procurement folder.\n\nThanks,\n{sender}"),
    ("Weekly KPI report - week {week}", "Hi {first},\n\nWeek {week}: on-time delivery {n}%, order accuracy 99.{m}%, "
     "and {m} customer complaints. Details are in the KPI workbook.\n\n{sender}"),
    ("Forklift inspection due", "Hi {first},\n\nThe monthly inspection for forklift {m} is due on {date}. I'll book "
     "Pearl Forklifts unless you prefer someone else.\n\n{sender}"),
    ("Updated returns process", "Hi {first},\n\nI've updated the returns process so damaged items are photographed "
     "before restocking. Please review the draft by {date}.\n\n{sender}"),
    ("Visitor access on {date}", "Hi {first},\n\nWe have {n} visitors from {customer} on {date}. Can security "
     "prepare passes for the warehouse tour?\n\n{sender}"),
    ("Stock discrepancy in {zone}", "Hi {first},\n\nWe found {n} cartons of {item} missing in {zone}. It looks like "
     "a picking error; I'm checking the scans.\n\n{sender}"),
    ("Fuel card statement", "Hi {first},\n\nThe fuel card statement is ready. Spend was AED {amount}, about {n}% "
     "above last month because of the extra {city} runs.\n\n{sender}"),
    ("Quote comparison for {item}", "Hi {first},\n\nI compared {n} quotes for {item}. {vendor} is cheapest at AED "
     "{amount} with delivery in {m} days.\n\n{sender}"),
    ("Invoice approval needed - {vendor}", "Hi {first},\n\nInvoice {num} from {vendor} for AED {amount} needs your "
     "approval before Thursday.\n\nThanks,\n{sender}"),
    ("Weekend rota", "Hi {first},\n\nHere is the draft weekend rota for the warehouse: {n} people per shift. Let me "
     "know if you'd like changes by {date}.\n\n{sender}"),
    ("Training reminder", "Hi {first},\n\nReminder: forklift refresher training for {n} staff on {date}. The room is "
     "booked.\n\n{sender}"),
    ("Route change for {city}", "Hi {first},\n\nFrom {date} the {city} route will leave at 06:30 instead of 07:00 "
     "to avoid the morning traffic.\n\n{sender}"),
    ("New hire starting {date}", "Hi {first},\n\nA new warehouse assistant starts on {date}. Could someone from "
     "operations run the safety induction?\n\n{sender}"),
]  # fmt: skip

OPS_AR = [
    ("خطة التوزيع ليوم {date}", "مرحباً {first}،\n\nخطة التوزيع ليوم {date} جاهزة: {n} شاحنات و{m} عمليات تسليم، "
     "معظمها إلى {city}.\n\nمع التحية،\n{sender}"),
    ("طلب عمل إضافي", "مرحباً {first}،\n\nنحتاج إلى {n} ساعات عمل إضافي لفريق المستودع هذا الأسبوع بسبب زيادة "
     "الطلبات. هل توافق؟\n\n{sender}"),
    ("تقرير الأداء الأسبوعي", "مرحباً {first}،\n\nنسبة التسليم في الموعد هذا الأسبوع {n}%، وعدد الشكاوى {m}. "
     "التفاصيل في ملف مؤشرات الأداء.\n\n{sender}"),
    ("تأخير شحنة {shipment}", "مرحباً {first}،\n\nتأخرت الشحنة {shipment} إلى {city} لمدة {n} ساعات بسبب الازدحام. "
     "تم إبلاغ العميل.\n\n{sender}"),
    ("طلب شراء رقم {num}", "مرحباً {first}،\n\nيرجى الموافقة على طلب الشراء رقم {num} بقيمة {amount} درهم.\n\n"
     "شكراً،\n{sender}"),
    ("صيانة الرافعة الشوكية", "مرحباً {first}،\n\nموعد الصيانة الشهرية للرافعة رقم {m} يوم {date}.\n\n{sender}"),
    ("تحديث بيانات الموظفين", "مرحباً {first}،\n\nيرجى تحديث بياناتك في نظام الموارد البشرية قبل {date}.\n\n{sender}"),
    ("ملاحظات اجتماع المخزون", "مرحباً {first}،\n\nأهم النقاط: مراجعة {zone} الأسبوع القادم، وطلب {n} منصات "
     "إضافية.\n\n{sender}"),
    ("جدول الورديات", "مرحباً {first}،\n\nمرفق جدول ورديات نهاية الأسبوع للمستودع، {n} موظفين في كل وردية.\n\n{sender}"),
]  # fmt: skip

PARTNER_EN = [
    ("Delivery confirmation {shipment}", "Dear {first},\n\nWe confirm receipt of shipment {shipment} at our {city} "
     "site: {n} pallets, no damage reported.\n\nKind regards,\n{sender}"),
    ("Statement of account - {month}", "Dear {first},\n\nPlease find our statement of account for {month}. The open "
     "balance is AED {amount}.\n\nRegards,\n{sender}"),
    ("Meeting request", "Dear {first},\n\nCould we meet next week to review volumes for {city}? I'm free most "
     "mornings.\n\nBest regards,\n{sender}"),
    ("Updated price list", "Dear {first},\n\nOur updated price list for {item} applies from next month. Prices change "
     "by about {m}%.\n\nRegards,\n{sender}"),
    ("Early closing on {date}", "Dear {first},\n\nOur {city} site closes early on {date}. Please plan collections "
     "before 13:00.\n\nRegards,\n{sender}"),
]  # fmt: skip

PARTNER_AR = [
    ("تأكيد استلام الشحنة {shipment}", "السيد {first} المحترم،\n\nنؤكد استلام الشحنة {shipment} في موقعنا في {city}: "
     "{n} منصات دون أي أضرار.\n\nمع التحية،\n{sender}"),
    ("كشف حساب", "السيد {first} المحترم،\n\nمرفق كشف الحساب الشهري، والرصيد المستحق {amount} درهم.\n\nمع التحية،\n"
     "{sender}"),
]  # fmt: skip

OWN_EN = [  # mails Omar starts
    ("Please send the {zone} count", "Hi {first},\n\nCould you send me the latest count for {zone} before the ops "
     "sync?\n\nThanks,\nOmar"),
    ("FYI: {customer} volumes", "Hi {first},\n\nFYI, {customer} expects about {n} extra pallets next month, mostly "
     "for {city}.\n\nOmar"),
    ("Truck allocation for {city}", "Hi {first},\n\nPlease allocate truck {m} to the {city} route from {date}.\n\n"
     "Thanks,\nOmar"),
    ("Thank you", "Hi {first},\n\nThanks for handling the {shipment} delivery so quickly.\n\nOmar"),
]  # fmt: skip

REPLIES_EN = [
    "Thanks {first}, noted.",
    "Approved, please go ahead.",
    "Thanks. Let's discuss it at the ops sync.",
    "Looks good to me.",
    "Please hold until I check with Finance.",
    "Thanks {first}, well done.",
]
REPLIES_AR = ["شكراً {first}، تم الاطلاع.", "موافق، يرجى المتابعة.", "شكراً، سنناقش ذلك في اجتماع العمليات."]

NEWS = ["Port volumes steady in Jebel Ali", "Fuel prices for February announced", "New customs e-portal goes live",
        "Warehouse automation trends for 2027", "Last-mile delivery costs rise", "Free zone rules update",
        "Retail demand ahead of Ramadan", "Truck driver shortage eases", "Green logistics incentives"]  # fmt: skip
IT_NOTES = [("Scheduled maintenance on {date}", "The ERP system will be unavailable on {date} from 22:00 to 23:30."),
            ("Your password expires in {n} days", "Change your password before it expires. Press Ctrl+Alt+Del and "
             "choose Change a password."),
            ("New sign-in to your account", "We noticed a sign-in from Windows on {date}. If this was you, you can "
             "ignore this message."),
            ("Phishing awareness", "Reminder: IT will never ask for your password by email.")]  # fmt: skip

MEETINGS = [
    ("Inventory review", 60, "Review stock levels, slow movers and the next cycle counts."),
    ("Returns process review", 45, "Walk through the new returns steps and open questions."),
    ("Fleet planning", 60, "Truck allocation, maintenance windows and the driver rota."),
    ("Budget check-in", 30, "Spend against budget for the month."),
    ("Interview: logistics coordinator", 45, "Second-round interview. The CV is in the HR system."),
    ("Customer call: {customer}", 30, "Monthly service call: volumes, issues and next steps."),
    ("Vendor call: {vendor}", 30, "Pricing and delivery performance."),
    ("KPI review", 45, "On-time delivery, order accuracy and complaints."),
    ("Safety committee", 60, "Incidents, near misses and the audit actions."),
    ("Project check-in: warehouse expansion", 30, "Racking, fire system and approvals."),
    ("مراجعة المخزون", 45, "مراجعة مستويات المخزون والأصناف بطيئة الحركة."),
    ("اجتماع فريق العمليات", 30, "متابعة المهام الأسبوعية لفريق العمليات."),
]  # fmt: skip
ROOMS = ["Meeting Room 1", "Meeting Room 2", "Warehouse office"]
HOLIDAYS = {date(2027, 1, 1)}  # UAE public holidays inside DemoCo's window

STATIC_FILES = [
    ("operations", "SOPs", "Returns SOP v4.docx"), ("operations", "SOPs", "Receiving SOP.docx"),
    ("operations", "SOPs", "Cycle Count Procedure.docx"), ("operations", "Fleet", "Fleet Maintenance Log.xlsx"),
    ("operations", "Safety", "Forklift Inspection Checklist.pdf"),
    ("operations", "Training", "Warehouse Induction.pptx"), ("operations", "SOPs", "إجراءات الاستلام.docx"),
    ("sales", "Customers", "Customer List 2027.xlsx"), ("sales", "Presentations", "DemoCo Overview.pptx"),
    ("sales", "Templates", "Quotation Template.docx"), ("finance", "Policies", "Expense Policy.pdf"),
    ("marketing", "Campaigns", "Ramadan Campaign Brief.docx"), ("marketing", "Brand", "Brand Guidelines.pdf"),
    ("hr", "Policies", "Code of Conduct.pdf"), ("hr", "Forms", "Leave Request Form.docx"),
    ("hr", "Policies", "دليل الموظف.docx"),
    (f"onedrive:{ME}", "Documents", "Interview questions - logistics coordinator.docx"),
    (f"onedrive:{ME}", "Documents", "Team objectives 2027.xlsx"),
    (f"onedrive:{ME}", "Documents", "Personal notes.docx"),
]  # fmt: skip

SYNC_NOTES = {
    "Safety": ["No incidents this week.", "One near miss at loading bay 2; retraining booked.",
               "Fire drill planned for next month."],
    "Dispatch": ["On-time delivery back above 96%.", "Two late deliveries to Sharjah because of roadworks.",
                 "Saturday collections trial for Marina Home Stores."],
    "Fleet": ["Truck 3 back from service.", "Tyre replacement for trucks 1 and 5 approved.",
              "Fuel spend up 4% on last month."],
    "Projects": ["Racking supplier confirmed the January delivery.", "Civil defence drawings submitted.",
                 "Training plan for the new zone in draft."],
}  # fmt: skip

CHAT_LINES_EN = ["Morning! Any update on the {city} run?", "Can you check the email I sent about {item}?",
                 "On my way to the warehouse.", "Truck {n} just left.", "Can we move our 1:1 to tomorrow?",
                 "Thanks, that helps.", "I'll call you after lunch.", "The customer confirmed the slot.",
                 "Please approve the PR when you can.", "Done ✅", "Where is the latest KPI file?",
                 "Meeting room 2 is free at 3."]  # fmt: skip
CHAT_LINES_AR = ["صباح الخير، هل من جديد بخصوص شحنة {city}؟", "تم، شكراً.", "سأتصل بك بعد الاجتماع.",
                 "الشاحنة {n} غادرت الآن.", "هل يمكن تأجيل اجتماعنا إلى الغد؟"]  # fmt: skip


def build(
    w: World, rng: random.Random, *, mails: int = 600, events: int = 120, files: int = 80, chats: int = 40
) -> None:
    """Top up the planted scenarios to the target sizes.

    `events` counts the meetings on Omar's calendar, with each occurrence of a series counted.
    """
    days = working_days(HISTORY_START, ANCHOR)
    _mails(w, rng, days, mails)
    _events(w, rng, events)
    _files(w, rng, days, files)
    _chats(w, rng, chats)


def working_days(start: datetime, end: datetime) -> list[datetime]:
    """Dubai midnights of working days (Monday to Friday, the UAE work week) from `start` up to `end`."""
    days, day = [], start.astimezone(DUBAI).replace(hour=0, minute=0, second=0, microsecond=0)
    while day < end:
        if day.weekday() < 5 and day.date() not in HOLIDAYS:
            days.append(day)
        day += timedelta(days=1)
    return days


def is_arabic(text: str) -> bool:
    return any("؀" <= ch <= "ۿ" for ch in text)


def occurrences(event: Event) -> int:
    if event.weekly_until is None:
        return 1
    return (event.weekly_until - event.start).days // 7 + 1


def _local(moment: datetime, hour: int, minute: int = 0) -> datetime:
    """`hour:minute` Dubai time on the Dubai date of `moment`, as UTC."""
    return moment.astimezone(DUBAI).replace(hour=hour, minute=minute, second=0, microsecond=0).astimezone(UTC)


def _time_between(rng: random.Random, start: datetime, end: datetime) -> datetime:
    """A working-hours moment in [start, end)."""
    days = working_days(start, end) or [start.astimezone(DUBAI)]
    for _ in range(50):
        moment = _local(rng.choice(days), rng.randint(8, 17), rng.choice(range(0, 60, 5)))
        if start <= moment < end:
            return moment
    return start + (end - start) / 2


def _past_time(rng: random.Random, days: list[datetime]) -> datetime:
    while True:
        moment = _local(rng.choice(days), rng.randint(7, 17), rng.choice(range(0, 60, 5)))
        if moment < ANCHOR:
            return moment


def _date_text(rng: random.Random, near: datetime, lang: str) -> str:
    day = near.astimezone(DUBAI) + timedelta(days=rng.randint(1, 6))
    return f"{day.day} {MONTHS_AR[day.month - 1]}" if lang == "ar" else f"{day:%A} {day.day} {day:%B}"


def _slots(rng: random.Random, sent: datetime, sender: str, recipient: str, lang: str) -> dict[str, object]:
    local = sent.astimezone(DUBAI)
    return {
        "first": person(recipient).first,
        "sender": person(sender).first,
        "date": _date_text(rng, sent, lang),
        "month": f"{MONTHS_AR[local.month - 1]} {local.year}" if lang == "ar" else f"{local:%B %Y}",
        "n": rng.randint(2, 14),
        "m": rng.randint(1, 9),
        "city": rng.choice(CITIES_AR if lang == "ar" else CITIES),
        "zone": rng.choice(ZONES),
        "item": rng.choice(ITEMS),
        "vendor": rng.choice(VENDORS),
        "customer": rng.choice(CUSTOMERS),
        "shipment": f"SHP-{rng.randint(4100, 4999)}",
        "num": rng.randint(1000, 9999),
        "week": local.isocalendar().week,
        "amount": f"{rng.randint(2, 95) * 250:,}",
    }


def _mails(w: World, rng: random.Random, days: list[datetime], target: int) -> None:
    colleagues = [p.key for p in STAFF if p.key != ME]
    partners = [p.key for p in PARTNERS]
    count = 0
    while len(w.mails) < target:
        count += 1
        key = f"f.mail.{count:04d}"
        sent = _past_time(rng, days)
        kind = rng.choices(["ops", "partner", "own", "second", "news", "it"], weights=[55, 12, 8, 7, 11, 7])[0]
        if kind == "news":
            headline = rng.choice(NEWS)
            body = (f"{headline}.\n\nThis week's regional logistics headlines and market data.\n\n"
                    "You receive this because you subscribed. Unsubscribe at any time.")  # fmt: skip
            w.mails.append(Mail(key, "trade.news", [ME], f"Gulf Trade Weekly: {headline}", body, _local(sent, 7),
                                tags=["newsletter"]))  # fmt: skip
            continue
        if kind == "it":
            subject, body = rng.choice(IT_NOTES)
            slots = {"date": _date_text(rng, sent, "en"), "n": rng.randint(3, 14)}
            w.mails.append(Mail(key, "it.notify", [ME], subject.format(**slots), body.format(**slots), sent,
                                tags=["notification"]))  # fmt: skip
            continue
        if kind == "own":
            recipient = rng.choice(colleagues)
            subject, body = rng.choice(OWN_EN)
            slots = _slots(rng, sent, ME, recipient, "en")
            w.mails.append(Mail(key, ME, [recipient], subject.format(**slots), body.format(**slots), sent,
                                thread=f"t.{key}"))  # fmt: skip
            continue
        recipient = SECOND if kind == "second" else ME
        sender = rng.choice(partners if kind == "partner" else [c for c in colleagues if c != recipient])
        lang = "ar" if person(sender).language == "ar" and rng.random() < 0.8 else "en"
        if kind == "partner":
            subject, body = rng.choice(PARTNER_AR if lang == "ar" else PARTNER_EN)
        else:
            subject, body = rng.choice(OPS_AR if lang == "ar" else OPS_EN)
        slots = _slots(rng, sent, sender, recipient, lang)
        cc = [c for c in rng.sample(colleagues, k=rng.choice([0, 0, 1, 2])) if c not in (sender, recipient)]
        unread = [recipient] if ANCHOR - sent < timedelta(days=2) and rng.random() < 0.6 else []
        mail = Mail(
            key,
            sender,
            [recipient],
            subject.format(**slots),
            body.format(**slots),
            sent,
            cc=cc,
            lang=lang,
            thread=f"t.{key}",
            unread_for=unread,
            importance="high" if rng.random() < 0.05 else "normal",
        )
        w.mails.append(mail)  # fmt: skip
        if recipient == ME and rng.random() < 0.35 and len(w.mails) < target:  # Omar replies
            reply_at = sent + timedelta(minutes=rng.randint(10, 240))
            if reply_at < ANCHOR:
                line = rng.choice(REPLIES_AR if lang == "ar" else REPLIES_EN).format(first=person(sender).first)
                prefix, name = ("رد: ", "عمر") if lang == "ar" else ("RE: ", "Omar")
                w.mails.append(Mail(f"{key}.re", ME, [sender], prefix + mail.subject, f"{line}\n\n{name}", reply_at,
                                    lang=lang, thread=mail.thread))  # fmt: skip
                mail.unread_for = []


def _events(w: World, rng: random.Random, target: int) -> None:
    until = (FUTURE_END - timedelta(days=1)).astimezone(UTC)
    for key, other, weekday, hour in [("event.1on1.khalid", "khalid.rahman", 1, 11),
                                      ("event.1on1.daniel", "daniel.brooks", 2, 10)]:  # fmt: skip
        first = HISTORY_START + timedelta(days=(weekday - HISTORY_START.weekday()) % 7)
        w.events.append(Event(key, ME, [other], f"1:1 Omar / {person(other).first}", _local(first, hour), 30,
                              body="Weekly one-to-one.", responses={other: "accepted"},
                              weekly_until=until))  # fmt: skip
    days = working_days(HISTORY_START, FUTURE_END)
    colleagues = [p.key for p in STAFF if p.key != ME]
    count = 0
    while sum(occurrences(e) for e in w.events if e.organizer == ME or ME in e.attendees) < target:
        count += 1
        w.events.append(_random_event(rng, f"f.event.{count:03d}", days, colleagues, with_me=True))
    for _ in range(target // 2):  # colleagues' own meetings, so free/busy isn't just a copy of Omar's calendar
        count += 1
        w.events.append(_random_event(rng, f"f.event.{count:03d}", days, colleagues, with_me=False))


def _random_event(rng: random.Random, key: str, days: list[datetime], colleagues: list[str], *, with_me: bool) -> Event:
    subject, minutes, body = rng.choice(MEETINGS)
    subject = subject.format(customer=rng.choice(CUSTOMERS), vendor=rng.choice(VENDORS))
    start = _local(rng.choice(days), rng.choice([8, 9, 10, 11, 13, 14, 15, 16]), rng.choice([0, 30]))
    organizer = ME if with_me and rng.random() < 0.45 else rng.choice(colleagues)
    attendees = rng.sample([c for c in colleagues if c != organizer], k=rng.randint(1, 4))
    if with_me and organizer != ME:
        attendees.append(ME)
    responses = {}
    for attendee in attendees:
        if start < ANCHOR:
            options = ["accepted", "accepted", "tentativelyAccepted"]
        else:
            options = ["accepted", "tentativelyAccepted", "notResponded", "notResponded"]
        responses[attendee] = rng.choice(options if attendee == ME else [*options, "declined"])
    online = rng.random() < 0.6
    return Event(key, organizer, attendees, subject, start, minutes, body=body,
                 location="" if online else rng.choice(ROOMS), online=online,
                 lang="ar" if is_arabic(subject) else "en", responses=responses)  # fmt: skip


def _authors(location: str) -> list[str]:
    if location.startswith("onedrive:"):
        return [location.split(":", 1)[1]]
    return [p.key for p in STAFF if p.department == SITES[location]] or [ME]


def _files(w: World, rng: random.Random, days: list[datetime], target: int) -> None:
    taken = {(f.location, f.folder, f.name) for f in w.files}

    def add(location: str, folder: str, name: str, modified: datetime, **content: object) -> None:
        if len(w.files) >= target or (location, folder, name) in taken:
            return
        taken.add((location, folder, name))
        created = modified - timedelta(days=rng.randint(0, 20), hours=rng.randint(0, 6))
        lang = "ar" if is_arabic(name) else "en"
        author = rng.choice(_authors(location))
        file = File(f"f.file.{len(w.files):03d}", location, folder, name, author, created, modified, lang=lang)
        for field_name, value in content.items():
            setattr(file, field_name, value)
        if not (file.text or file.rows or file.slides):
            _generic_content(rng, file)
        w.files.append(file)

    for location, folder, name in STATIC_FILES:
        add(location, folder, name, _past_time(rng, days))
    for monday in [d for d in days if d.weekday() == 0]:
        week = monday.isocalendar()
        add("operations", "Reports", f"Weekly KPI Report {week.year}-W{week.week:02d}.xlsx", _local(monday, 16),
            rows=[["Metric", "Target", "Actual"], ["On-time delivery %", 97, rng.randint(92, 99)],
                  ["Order accuracy %", 99.5, round(rng.uniform(98.8, 99.9), 1)], ["Complaints", 5, rng.randint(0, 9)],
                  ["Pallets shipped", "", rng.randint(2800, 4200)]])  # fmt: skip
        weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
        routes = [[day, city, rng.randint(1, 8), rng.randint(3, 15)]
                  for day in weekdays for city in rng.sample(CITIES, k=2)]  # fmt: skip
        add("operations", "Dispatch", f"Dispatch Schedule w-c {monday.day} {monday:%b}.xlsx", _local(monday, 8),
            rows=[["Day", "Route", "Truck", "Deliveries"], *routes])  # fmt: skip
        topics = "\n\n".join(f"{n}. {topic}: {rng.choice(lines)}"
                             for n, (topic, lines) in enumerate(SYNC_NOTES.items(), start=1))  # fmt: skip
        add("operations", "Meeting notes", f"Ops Sync Notes {monday:%Y-%m-%d}.docx", _local(monday, 11),
            text=f"# Weekly ops sync, {monday.day} {monday:%B %Y}\n\nAttendees: Omar, Khalid, Tariq, Daniel, Hamad, "
                 f"Nadia.\n\n{topics}")  # fmt: skip
    first_of_month = HISTORY_START.replace(day=1)
    for month_start in (first_of_month, (first_of_month - timedelta(days=1)).replace(day=1)):
        finished = (month_start + timedelta(days=32)).replace(day=4, hour=10).astimezone(UTC)
        costs = [[line, budget, budget + rng.randint(-15, 15) * 1000]
                 for line, budget in [("Fuel", 180_000), ("Maintenance", 60_000), ("Overtime", 45_000),
                                      ("Packaging", 90_000)]]  # fmt: skip
        add(
            "finance",
            "Reports",
            f"Monthly Cost Report {month_start:%b %Y}.xlsx",
            finished,
            rows=[["Cost line", "Budget (AED)", "Actual (AED)"], *costs],
        )
        month_ar = f"{MONTHS_AR[month_start.month - 1]} {month_start.year}"
        add("operations", "Reports", f"تقرير الأداء الشهري {month_ar}.docx", finished + timedelta(days=1),
            text=f"# تقرير الأداء الشهري - {month_ar}\n\nنسبة التسليم في الموعد: {rng.randint(93, 98)}%.\n\nعدد "
                 f"الشكاوى: {rng.randint(2, 12)}.\n\nأهم الإنجازات: تحسين دقة المخزون وتقليل وقت التحميل.")  # fmt: skip
    for customer in CUSTOMERS:
        add("sales", "Customers", f"Visit report - {customer}.docx", _past_time(rng, days),
            text=f"# Visit report: {customer}\n\nDiscussed volumes for {rng.choice(CITIES)} and service issues.\n\n"
                 "Next steps: send a revised rate card and book a warehouse tour.")  # fmt: skip
    for vendor in VENDORS:
        scores = [[criterion, rng.randint(2, 5)] for criterion in ["Price", "Quality", "Delivery", "Service"]]
        add(
            "operations",
            "Suppliers",
            f"Vendor evaluation - {vendor}.xlsx",
            _past_time(rng, days),
            rows=[["Criterion", "Score (1-5)"], *scores],
        )
    for event in w.events:  # Omar's notes from past meetings he organised
        if event.organizer != ME or event.weekly_until or event.lang != "en":
            continue
        written = event.end + timedelta(hours=1)
        if written < ANCHOR:
            local = event.start.astimezone(DUBAI)
            add(f"onedrive:{ME}", "Meeting notes", f"Notes - {event.subject} ({local:%d %b}).docx", written,
                text=f"# Notes: {event.subject}, {local.day} {local:%B}\n\n{event.body}\n\nNext step: follow up at "
                     "the next ops sync.")  # fmt: skip


def _generic_content(rng: random.Random, file: File) -> None:
    title = file.name.rsplit(".", 1)[0]
    if file.fmt == "xlsx":
        lines = [[rng.choice(ITEMS), rng.randint(10, 900), rng.randint(500, 50_000)] for _ in range(rng.randint(4, 9))]
        file.rows = [["Item", "Quantity", "Value (AED)"], *lines]
    elif file.fmt == "pptx":
        file.slides = [(title, [f"Point {i + 1} about {rng.choice(ZONES)}" for i in range(3)]),
                       ("Next steps", ["Review with the team", "Share the final version"])]  # fmt: skip
    elif file.lang == "ar":
        local = file.modified.astimezone(DUBAI)
        file.text = (f"# {title}\n\nيشرح هذا المستند الإجراءات المتبعة في الشركة.\n\nآخر تحديث: {local.day} "
                     f"{MONTHS_AR[local.month - 1]}.")  # fmt: skip
    else:
        file.text = (f"# {title}\n\nThis document describes how the {file.folder.lower()} work is done at DemoCo.\n\n"
                     f"It applies to {rng.choice(ZONES)} and the {rng.choice(CITIES)} routes.\n\n"
                     f"Owner: {person(file.author).name}.")  # fmt: skip


def _chats(w: World, rng: random.Random, target: int) -> None:
    existing = {c.key for c in w.chats}
    group_created = (HISTORY_START - timedelta(days=60)).astimezone(UTC)
    for key, (topic, members) in GROUP_CHATS.items():
        if f"group:{key}" not in existing:
            w.chats.append(Chat(f"group:{key}", "group", list(members), group_created, topic=topic))
    mine = [e for e in w.events if (e.organizer == ME or ME in e.attendees) and e.online and e.start < ANCHOR
            and e.weekly_until is None]  # fmt: skip
    for event in mine[:10]:  # meeting chats
        members = list(dict.fromkeys([event.organizer, *event.attendees]))
        w.chats.append(Chat(f"meeting:{event.key}", "meeting", members, event.start - timedelta(days=2),
                            topic=event.subject, event=event.key))  # fmt: skip
    existing = {c.key for c in w.chats}
    dm_created = (HISTORY_START - timedelta(days=90)).astimezone(UTC)
    for other in [p.key for p in STAFF if p.key != ME]:
        if len(w.chats) >= target:
            break
        if f"dm:{other}" not in existing:
            w.chats.append(Chat(f"dm:{other}", "oneOnOne", [ME, other], dm_created))
    events = {e.key: e for e in w.events}
    count = 0
    for chat in w.chats:
        if chat.kind == "meeting" and chat.event:
            start, end = chat.created, min(events[chat.event].start + timedelta(days=1), ANCHOR)
            messages = rng.randint(1, 4)
        else:
            start, end, messages = max(chat.created, HISTORY_START), ANCHOR, rng.randint(3, 12)
        for _ in range(messages):
            count += 1
            sender = rng.choice(chat.members)
            lang = "ar" if person(sender).language == "ar" and rng.random() < 0.7 else "en"
            line = rng.choice(CHAT_LINES_AR if lang == "ar" else CHAT_LINES_EN)
            line = line.format(city=rng.choice(CITIES_AR if lang == "ar" else CITIES), item=rng.choice(ITEMS),
                               n=rng.randint(1, 12))  # fmt: skip
            w.chat_messages.append(ChatMessage(f"f.chat.{count:04d}", chat.key, sender,
                                               _time_between(rng, start, end), line, lang))  # fmt: skip
