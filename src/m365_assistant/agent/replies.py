"""What the assistant says, in English and Arabic (06 §3, §9). Fixed texts for the user, not prompts for a model.

Replies are sent as plain text, so subjects and names from Microsoft 365 can't turn into links or formatting.
"""

from __future__ import annotations

from ..text import Language

WORKING = {"en": "Working on it…", "ar": "جارٍ العمل على طلبك…"}
SEARCHING_MAIL = {"en": "Searching your mail…", "ar": "أبحث في بريدك…"}
PREPARING_BRIEFING = {"en": "Preparing your briefing…", "ar": "أُعِدّ ملخص يومك…"}

NOT_SURE = {
    "en": "I'm not sure what you'd like me to do. Could you say it another way? For example: "
    '"Find the contract Hamad sent last month" or "Brief me".',
    "ar": 'لم أفهم تمامًا ما تريد. هل يمكنك صياغته بطريقة أخرى؟ مثلًا: "ابحث عن العقد الذي أرسله حمد الشهر الماضي" '
    'أو "ملخص يومي".',
}
NEED_WORDS = {
    "en": "What should I look for? Give me a few words, a sender or dates.",
    "ar": "عمّ أبحث؟ اكتب بضع كلمات أو اسم المرسل أو التواريخ.",
}
MODEL_DOWN = {
    "en": "The local AI model isn't available right now, so I can't understand requests. Try again in a minute. "
    '"Brief me" still works.',
    "ar": "نموذج الذكاء الاصطناعي المحلي غير متاح الآن، لذلك لا أستطيع فهم الطلبات. حاول مرة أخرى بعد دقيقة. "
    'أمر "ملخص يومي" ما زال يعمل.',
}
RETRY = {
    "en": "I couldn't work out what you meant. Could you say it another way?",
    "ar": "لم أتمكن من فهم طلبك. هل يمكنك صياغته بطريقة أخرى؟",
}
TIMEOUT = {
    "en": "That took too long, so I stopped. Try again, or ask for something smaller.",
    "ar": "استغرق الأمر وقتًا طويلًا فتوقفت. حاول مرة أخرى، أو اطلب شيئًا أصغر.",
}
ERROR = {
    "en": "Something went wrong on my side. Try again in a minute.",
    "ar": "حدث خطأ من جهتي. حاول مرة أخرى بعد دقيقة.",
}
BUSY = {
    "en": "Microsoft 365 is busy right now. Try again in a minute.",
    "ar": "خدمة Microsoft 365 مشغولة الآن. حاول مرة أخرى بعد دقيقة.",
}
NO_ACCESS = {
    "en": "You don't have access to that in Microsoft 365.",
    "ar": "ليست لديك صلاحية للوصول إلى ذلك في Microsoft 365.",
}

# A briefing asked for another day ("yesterday's meetings", «اجتماعات بكرة»): only today's exists until meeting prep.
OTHER_DAYS = {
    "en": 'For now I can only show today\'s briefing: say "brief me". Meetings on other days come with meeting prep '
    "in a later version.",
    "ar": 'حاليًا أستطيع عرض ملخص اليوم فقط: اكتب "ملخص يومي". اجتماعات الأيام الأخرى ستأتي مع التحضير للاجتماعات '
    "في إصدار لاحق.",
}

# Requests a later phase handles (07): what the user can do instead.
NOT_YET = {
    "meeting_prep": {
        "en": 'Meeting prep comes in a later version. For now, "brief me" shows today\'s meetings.',
        "ar": 'التحضير للاجتماعات سيأتي في إصدار لاحق. حاليًا يعرض "ملخص يومي" اجتماعات اليوم.',
    },
    "write": {
        "en": "Drafting and sending come in a later version. For now I can find emails and brief you on your day.",
        "ar": "كتابة الرسائل وإرسالها ستأتي في إصدار لاحق. حاليًا أستطيع البحث في بريدك وتلخيص يومك.",
    },
    "followups": {
        "en": "Tracking follow-ups comes in a later version.",
        "ar": "متابعة الالتزامات ستأتي في إصدار لاحق.",
    },
    "memory": {
        "en": "Remembering things about you comes in a later version.",
        "ar": "تذكّر معلوماتك سيأتي في إصدار لاحق.",
    },
    "other": {
        "en": 'I can\'t help with that yet. I can find emails ("Find the contract Hamad sent last month") and brief '
        'you on your day ("Brief me").',
        "ar": 'لا أستطيع المساعدة في ذلك بعد. أستطيع البحث في بريدك ("ابحث عن العقد الذي أرسله حمد الشهر الماضي") '
        'وتلخيص يومك ("ملخص يومي").',
    },
}

# -- find ------------------------------------------------------------------------------------------------------------

ASK_NOTE = {
    "en": "I can't answer questions from your mail yet, but these emails look related.",
    "ar": "لا أستطيع الإجابة عن الأسئلة من بريدك بعد، لكن هذه الرسائل تبدو ذات صلة.",
}
OTHER_SOURCES_NOTE = {
    "en": "I can only search your mail so far (files, chats and meetings come later), so I searched there.",
    "ar": "أستطيع البحث في بريدك فقط حتى الآن (الملفات والمحادثات والاجتماعات لاحقًا)، لذلك بحثت فيه.",
}
UNKNOWN_DATES_NOTE = {
    "en": 'I couldn\'t tell which dates "{phrase}" means, so I searched all dates.',
    "ar": 'لم أفهم التواريخ المقصودة بـ "{phrase}"، لذلك بحثت في كل التواريخ.',
}
NOBODY_NOTE = {
    "en": 'I couldn\'t find "{name}" in your directory, so I searched for that name as the sender.',
    "ar": 'لم أجد "{name}" في الدليل، لذلك بحثت عن هذا الاسم كمرسل.',
}
FIRST_PERSON_ONLY_NOTE = {
    "en": "I can look for one sender at a time, so I searched for emails from {name}.",
    "ar": "أستطيع البحث عن مرسل واحد في كل مرة، لذلك بحثت عن الرسائل من {name}.",
}
STALE_CHOICE = {
    "en": "That question is no longer open. Ask me again.",
    "ar": "لم يعد ذلك السؤال مفتوحًا. اطلب مني من جديد.",
}
EXPIRED_QUESTION_NOTE = {
    "en": "That question has expired, so I treated your message as a new request.",
    "ar": "انتهت صلاحية ذلك السؤال، لذلك عاملت رسالتك كطلب جديد.",
}
SOME_WORDS_NOTE = {
    "en": "No email had all of those words, so these have some of them.",
    "ar": "لم تحتوِ أي رسالة على كل هذه الكلمات، لذلك هذه رسائل تحتوي على بعضها.",
}
NO_RESULTS = {
    "en": "No emails matched. Try other words, a different sender or more dates.",
    "ar": "لم أجد رسائل مطابقة. جرّب كلمات أخرى أو مرسلًا آخر أو تواريخ أوسع.",
}
WHICH_PERSON = {"en": 'Which "{name}" do you mean? Reply with a number:', "ar": 'أي "{name}" تقصد؟ أرسل رقمًا:'}
WHICH_PERSON_HEADING = {"en": 'Which "{name}" do you mean?', "ar": 'أي "{name}" تقصد؟'}  # the card has buttons
FROM = {"en": "from {who}", "ar": "من {who}"}
EXTERNAL = {"en": "external", "ar": "خارجي"}


def emails_found(count: int, language: Language) -> str:
    if language == "ar":
        if count == 1:
            return "عثرت على رسالة واحدة"
        if count == 2:
            return "عثرت على رسالتين"
        return f"عثرت على {count} رسائل" if count <= 10 else f"عثرت على {count} رسالة"
    return f"{count} email found" if count == 1 else f"{count} emails found"


# -- briefing --------------------------------------------------------------------------------------------------------

GREETING = {
    "en": {"morning": "Good morning", "afternoon": "Good afternoon", "evening": "Good evening"},
    "ar": {"morning": "صباح الخير", "afternoon": "مساء الخير", "evening": "مساء الخير"},
}
MEETINGS = {"en": "Meetings", "ar": "الاجتماعات"}
NEEDS_YOU = {"en": "Needs your attention", "ar": "رسائل تحتاج انتباهك"}
NO_MEETINGS = {"en": "No meetings today.", "ar": "لا اجتماعات اليوم."}
NOTHING_URGENT = {"en": "Nothing urgent in your mail.", "ar": "لا شيء عاجل في بريدك."}
IN_FOLDER = {"en": "in {folder}", "ar": "في {folder}"}
LOOKALIKE = {
    "en": "⚠ sent from {address}, outside the company, using a colleague's name",
    "ar": "⚠ أُرسلت من {address} من خارج الشركة باسم أحد الزملاء",
}
COMPANY_NAME = {
    "en": "⚠ sent from {address}, outside the company, using the company's name",
    "ar": "⚠ أُرسلت من {address} من خارج الشركة باسم الشركة",
}
REPLY_TO = {
    "en": "⚠ replies go to {address}",
    "ar": "⚠ الردود تذهب إلى {address}",
}
INSTRUCTIONS = {
    "en": "⚠ has instructions for AI, not summarised",
    "ar": "⚠ فيها تعليمات للذكاء الاصطناعي، لم تُلخَّص",
}
NO_SUMMARIES = {
    "en": "Summaries aren't available right now, so these are the subjects.",
    "ar": "الملخصات غير متاحة الآن، لذلك أعرض العناوين.",
}
MEETING_WORDS = {
    "en": {
        "yours": "organised by you",
        "online": "online",
        "overlaps": "⚠ overlaps {other}",
        "not_answered": "not answered yet",
        "tentative": "tentative",
        "declined": "declined",
        "cancelled": "cancelled",
        "no_subject": "(no subject)",
        "all_day": "All day",
    },
    "ar": {
        "yours": "من تنظيمك",
        "online": "عبر الإنترنت",
        "overlaps": "⚠ يتعارض مع {other}",
        "not_answered": "لم ترد بعد",
        "tentative": "مبدئي",
        "declined": "اعتذرت",
        "cancelled": "ملغى",
        "no_subject": "(بلا عنوان)",
        "all_day": "طوال اليوم",
    },
}


def unread_line(counts: list[tuple[str, int]], shown: int, language: Language) -> str:
    """Unread mail by folder, as Outlook counts it: "Unread mail: 6 in Inbox · 2 in Suppliers." Past `shown` folders,
    the rest are added up. Empty when there's none."""
    if not counts:
        return ""
    word = "في" if language == "ar" else "in"
    parts = [f"{count} {word} {name}" for name, count in counts[:shown]]
    if rest := sum(count for _, count in counts[shown:]):
        parts.append(f"{rest} في مجلدات أخرى" if language == "ar" else f"{rest} in other folders")
    if language == "ar":
        return f"رسائل غير مقروءة: {' · '.join(parts)}."
    return f"Unread mail: {' · '.join(parts)}."


def briefing_counts(meetings: int, emails: int, language: Language) -> str:
    if language == "ar":
        return f"الاجتماعات: {meetings} · رسائل تحتاج انتباهك: {emails}"
    meeting_word = "meeting" if meetings == 1 else "meetings"
    email_words = "email needs you" if emails == 1 else "emails need you"
    return f"{meetings} {meeting_word} · {emails} {email_words}"


def numbered(lines: list[str]) -> str:
    return "\n".join(f"{index}. {line}" for index, line in enumerate(lines, start=1))
