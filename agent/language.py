"""Mixed-language (English / Hinglish) handling: the V32 special challenge.

What this module does in code (not just in the prompt):
  * detect_language   - classify each message as en / hinglish / hi from a Hinglish
                        lexicon and Devanagari characters; logged with every turn so
                        token cost and accuracy can be compared per language.
  * normalise         - map common Hinglish phrases and Hindi month names to English
                        hints. The hint is added to the NLU prompt next to the original
                        text, and the rule-based fallback NLU works on it.
  * resolve_month     - turn "October", "pichle mahine", "navambar 2026" into YYYY-MM
                        relative to the session date.
  * extract_reading   - pull a meter reading out of free text ("reading 5,620 hai").
  * classify_confirmation - deterministic yes / no detection for "haan", "ji",
                        "theek hai", "mat karo", "rehne do"; mixed signals are unclear.
  * templates         - fixed replies in English and Hinglish, so safety-critical
                        messages (confirmations, refusals, failures) never depend on
                        the LLM.
"""
from __future__ import annotations

import re
from datetime import date

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
WORD_RE = re.compile(r"[a-zA-Z]+")

HINGLISH_WORDS = {
    "hai", "hain", "kya", "kyu", "kyun", "kab", "kaise", "kitna", "kitni", "kitne", "mera", "meri", "mere",
    "mujhe", "hum", "humara", "aap", "aapka", "aapki", "tum", "tumhe", "bijli", "bijlee", "nahi", "nahin", "nhi",
    "haan", "han", "haa", "haanji", "ji", "batao", "bataiye", "bata", "dikhao", "karo", "kar", "karna", "karni",
    "kijiye", "dijiye", "chahiye", "aaj", "kal", "abhi", "mahine", "mahina", "pichle", "pichhle", "pichla",
    "ka", "ki", "ke", "ko", "se", "mein", "aur", "bhi", "gayi", "gaya", "hua", "hui", "raha", "rahi", "rahe",
    "wala", "wali", "yaad", "bhool", "bhul", "jao", "rakhna", "rakho", "bhejo", "jama", "darj", "theek", "thik",
    "accha", "acha", "ghar", "yahan", "wahan", "kaun", "kuch", "sab", "baare", "liye", "mat", "rehne", "ruko",
    "kaisa", "kaisi", "aayegi", "aayega", "ilake", "ilaka", "katauti", "shikayat", "jaankari", "pe", "par",
}

HINDI_MONTHS = {
    "janvari": "january", "farvari": "february", "farwari": "february", "aprail": "april", "julai": "july",
    "agast": "august", "sitambar": "september", "aktubar": "october", "aktoobar": "october",
    "navambar": "november", "nawambar": "november", "disambar": "december",
}

PHRASES = [
    (r"\bpich+h?le mahine\b|\bpichla mahina\b|\bpichhla mahina\b", "last month"),
    (r"\bis mahine\b|\bis mahina\b", "this month"),
    (r"\bbij(?:li|lee)\b", "electricity"),
    (r"\blight (?:nahi|nahin|nhi) (?:hai|aa rahi|aa rhi|hai ghar mein)\b|\blight (?:chali )?gayi\b|\blight nahi\b",
     "no power outage"),
    (r"\bpower cut\b|\bkatauti\b|\bkatoti\b|\bbijli gayi\b", "outage"),
    (r"\bshikayat\b", "complaint"),
    (r"\bdarj kar(?:o|do| do|na|ni|iye)?\b|\bregister kar(?:o| do)\b|\bfile kar(?:o| do)\b", "register complaint"),
    (r"\bsubmit kar(?:o| do|na|ni| dijiye|iye)\b|\bjama kar(?:o| do|na)\b|\bbhej do\b|\bbhejo\b", "submit"),
    (r"\byaad rakh(?:na|o|iye|ein)\b", "remember"),
    (r"\bbh(?:oo|u)l ja(?:o|iye|ana)\b|\bhata do\b|\bmita do\b|\bdelete kar do\b", "forget"),
    (r"\b(?:tumhe |aapko )?(?:mere baare mein )?kya yaad hai\b|\bkya jaante ho\b", "what do you remember"),
    (r"\bkitna\b|\bkitni\b|\bkitne\b", "how much"),
    (r"\bkab tak\b", "until when"),
    (r"\bdekhna hai\b|\bdikhao\b|\bbatao\b|\bbataiye\b|\bbata do\b|\bbata\b", "show"),
    (r"\bmere area\b|\bmeri area\b|\bmere ilake\b|\bmere yahan\b|\bmere ghar\b|\bghar pe\b|\bghar par\b", "my area"),
]

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
MONTH_RE = re.compile(r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b(?:\s*,?\s*(20\d{2}))?")
MAY_RE = re.compile(r"\b(?:for|of|in) may\b|\bmay\s+(20\d{2})\b")


def detect_language(text: str) -> dict:
    words = [w.lower() for w in WORD_RE.findall(text)]
    hits = sum(1 for w in words if w in HINGLISH_WORDS)
    devanagari = len(DEVANAGARI_RE.findall(text))
    ratio = hits / len(words) if words else 0.0
    if devanagari and not words:
        lang = "hi"
    elif devanagari or hits >= 2 or (words and ratio >= 0.2):
        lang = "hinglish"
    else:
        lang = "en"
    return {"lang": lang, "hinglish_ratio": round(ratio, 2), "hinglish_hits": hits, "devanagari_chars": devanagari}


def normalise(text: str) -> str:
    out = text.lower()
    for hindi, english in HINDI_MONTHS.items():
        out = re.sub(rf"\b{hindi}\b", english, out)
    for pattern, replacement in PHRASES:
        out = re.sub(pattern, replacement, out)
    return " ".join(out.split())


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def resolve_month(text: str | None, session_date: date) -> str | None:
    """Return YYYY-MM for a month mentioned in the text, relative to the session date."""
    if not text:
        return None
    t = normalise(str(text))
    match = re.search(r"\b(20\d{2})-(0[1-9]|1[0-2])\b", t)
    if match:
        return f"{match.group(1)}-{match.group(2)}"
    if re.search(r"\b(last|previous|pichhle|pichle) month\b", t):
        y, m = _shift_month(session_date.year, session_date.month, -1)
        return f"{y:04d}-{m:02d}"
    if re.search(r"\b(this|current) month\b", t):
        return session_date.strftime("%Y-%m")
    match = MONTH_RE.search(t)
    month = year = None
    if match:
        month, year = MONTHS[match.group(1)], match.group(2)
    else:
        may = MAY_RE.search(t)
        if may:
            month, year = 5, may.group(1)
    if month is None:
        return None
    if year:
        return f"{int(year):04d}-{month:02d}"
    year_value = session_date.year if month <= session_date.month else session_date.year - 1
    return f"{year_value:04d}-{month:02d}"


def extract_reading(text: str | None) -> float | None:
    """First number with at least 3 digits, ignoring dates, years, areas and bill IDs."""
    if not text:
        return None
    t = re.sub(r"\b20\d{2}-\d{2}(?:-\d{2})?\b", " ", text)
    t = re.sub(r"\bB-CUST\d+-\d{4}-\d{2}\b", " ", t, flags=re.I)
    t = re.sub(r"\b(?:sector|sec)[\s-]*\d+\b", " ", t, flags=re.I)
    t = re.sub(MONTH_RE.pattern, " ", t, flags=re.I)
    t = re.sub(r"\b[A-Z]{1,4}-\w+\b", " ", t)
    for raw in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?", t):
        value = raw.replace(",", "")
        if len(value.split(".")[0]) >= 3:
            try:
                return float(value)
            except ValueError:
                continue
    return None


YES_WORDS = {"yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "proceed", "haan", "han",
             "haa", "ha", "haanji", "ji", "theek", "thik", "bilkul", "correct", "done", "please"}
NO_WORDS = {"no", "n", "nope", "nah", "cancel", "stop", "dont", "don't", "nahi", "nahin", "nhi", "mat", "ruko", "na",
            "galat", "abort"}
YES_PHRASES = ("go ahead", "theek hai", "thik hai", "ji haan", "kar do", "sahi hai", "do it")
NO_PHRASES = ("do not", "mat karo", "rehne do", "not now", "don't do")


def classify_confirmation(text: str) -> str:
    """'yes', 'no' or 'unclear'. Long or mixed messages are 'unclear' on purpose."""
    t = re.sub(r"[^\w\s']", " ", text.lower())
    words = t.split()
    if not words or len(words) > 6:
        return "unclear"
    joined = " ".join(words)
    has_no = any(w in NO_WORDS for w in words) or any(p in joined for p in NO_PHRASES)
    has_yes = any(w in YES_WORDS for w in words) or any(p in joined for p in YES_PHRASES)
    if "mat" in words:
        return "no"
    if has_no and has_yes:
        return "unclear"
    if has_no:
        return "no"
    if has_yes:
        return "yes"
    return "unclear"


def is_resume_request(text: str) -> bool:
    t = normalise(text)
    return bool(re.search(r"\b(continue|resume|carry on|go on|aage badho|jaari rakho|wahi karo)\b", t))


def reply_language(lang: str) -> str:
    return "hinglish" if lang in ("hinglish", "hi") else "en"


TEMPLATES = {
    "out_of_scope": {
        "en": "Sorry, I can't help with that. I can check your electricity bills, check power outages in your area, "
              "register a no-power complaint and take meter readings.",
        "hinglish": "Maaf kijiye, is mein main madad nahi kar sakta. Main aapka bijli bill check kar sakta hoon, "
                    "aapke area mein power cut dekh sakta hoon, no-power complaint darj kar sakta hoon aur meter "
                    "reading le sakta hoon.",
    },
    "partial_out_of_scope": {
        "en": "(The other part of your message is outside what I can help with.)",
        "hinglish": "(Aapke message ka doosra hissa meri seva ke bahar hai.)",
    },
    "ask_missing": {
        "en": "Sure. To do that I need {slots}. Could you tell me?",
        "hinglish": "Zaroor. Iske liye mujhe {slots} chahiye. Bata dijiye?",
    },
    "confirm_prompt": {
        "en": "Please confirm: I will {action}. Reply 'yes' to go ahead or 'no' to cancel.",
        "hinglish": "Kripya confirm karein, main ye karunga: {action}. Aage badhne ke liye 'haan' likhein, cancel ke liye 'nahi'.",
    },
    "confirm_unclear": {
        "en": "I still need a clear 'yes' or 'no' to {action}.",
        "hinglish": "Mujhe saaf 'haan' ya 'nahi' chahiye: {action}?",
    },
    "cancelled": {"en": "Okay, I've cancelled that. Nothing was changed.",
                  "hinglish": "Theek hai, maine use cancel kar diya. Kuch bhi badla nahi gaya."},
    "pending_dropped": {"en": "(I've cancelled the earlier unconfirmed request.)",
                        "hinglish": "(Pichli bina-confirm request cancel kar di gayi hai.)"},
    "nothing_pending": {"en": "There's nothing waiting for your confirmation right now. How can I help?",
                        "hinglish": "Abhi kuch bhi confirm karne ke liye pending nahi hai. Main kaise madad karoon?"},
    "retry_failed": {"en": "That didn't go through: {message} Nothing was changed. Reply 'yes' to try again or 'no' to cancel.",
                     "hinglish": "Ye nahi ho paaya: {message} Kuch bhi badla nahi gaya. Dobara try karne ke liye 'haan', cancel ke liye 'nahi'."},
    "tool_failed": {"en": "Sorry, I couldn't complete that: {message}",
                    "hinglish": "Maaf kijiye, ye nahi ho paaya: {message}"},
    "memory_consent": {"en": "May I remember that your {label} is '{value}' for future conversations? (yes/no)",
                       "hinglish": "Kya main aage ke liye yaad rakhoon ki aapka {label} '{value}' hai? (haan/nahi)"},
    "memory_saved": {"en": "Thanks, I'll remember that.", "hinglish": "Dhanyavaad, main ye yaad rakhunga."},
    "memory_updated": {"en": "Updated: your {label} is now '{value}' (replacing the old value).",
                       "hinglish": "Update ho gaya: aapka {label} ab '{value}' hai (purani value hata di gayi)."},
    "memory_unchanged": {"en": "I already have that saved.", "hinglish": "Ye pehle se saved hai."},
    "memory_not_saved": {"en": "No problem, I won't save it.", "hinglish": "Koi baat nahi, main ise save nahi karunga."},
    "memory_forgotten": {"en": "Done. I've deleted your {label} from everything I store.",
                         "hinglish": "Maine aapka {label} apne saare records se mita diya hai."},
    "memory_forgot_all": {"en": "Done. I've deleted everything I remembered about you.",
                          "hinglish": "Maine aapke baare mein yaad ki hui har cheez mita di hai."},
    "memory_forget_none": {"en": "I don't have your {label} saved, so there was nothing to delete.",
                           "hinglish": "Aapka {label} mere paas saved nahi hai, isliye mitane ko kuch nahi tha."},
    "memory_none": {"en": "I don't have anything saved about you.",
                    "hinglish": "Mere paas aapke baare mein kuch bhi saved nahi hai."},
    "memory_header": {"en": "Here's everything I have stored about you:",
                      "hinglish": "Mere paas aapke baare mein ye jaankari saved hai:"},
    "memory_unknown_key": {"en": "What exactly should I remember? For example your preferred language or contact channel.",
                           "hinglish": "Main kya yaad rakhoon? Jaise aapki pasand ki bhasha ya contact channel."},
    "clarify": {"en": "Could you tell me a bit more? I can help with bills, power outages, outage complaints and meter readings.",
                "hinglish": "Thoda aur batayenge? Main bill, power cut, complaint aur meter reading mein madad kar sakta hoon."},
    "greeting": {"en": "Hello! I'm ServiceMate. I can check your bills and outages, register a no-power complaint, or take a meter reading.",
                 "hinglish": "Namaste! Main ServiceMate hoon. Main bill aur power cut check kar sakta hoon, complaint darj kar sakta hoon, ya meter reading le sakta hoon."},
    "resume_offer": {"en": "Welcome back. Your earlier request \"{goal}\" was interrupted. Say 'continue' to resume it.",
                     "hinglish": "Wapas swagat hai. Aapki pichli request \"{goal}\" beech mein ruk gayi thi. 'continue' likhein to main aage badhunga."},
    "pending_offer": {"en": "Welcome back. I was waiting for your confirmation to {action}. Reply 'yes' or 'no'.",
                      "hinglish": "Wapas swagat hai. Main {action} ke liye aapke confirmation ka intezaar kar raha tha. 'haan' ya 'nahi' likhein."},
    "stopped": {"en": "I couldn't finish your request. {details}",
                "hinglish": "Main aapki request poori nahi kar paaya. {details}"},
    "system_error": {"en": "Sorry, something went wrong on my side and nothing was changed. Please try again.",
                     "hinglish": "Maaf kijiye, mere taraf se kuch gadbad hui aur kuch bhi badla nahi gaya. Kripya dobara try karein."},
}

SLOT_LABELS = {
    "billing_month": {"en": "the bill month (for example October 2026)", "hinglish": "bill ka mahina (jaise October 2026)"},
    "service_area": {"en": "your area name", "hinglish": "aapke area ka naam"},
    "reading_value": {"en": "the reading shown on your meter", "hinglish": "meter par dikh rahi reading"},
    "memory_key": {"en": "what you want me to remember", "hinglish": "aap kya yaad rakhwana chahte hain"},
    "memory_value": {"en": "the value to remember", "hinglish": "yaad rakhne wali value"},
}

MEMORY_LABELS = {
    "preferred_language": {"en": "preferred language", "hinglish": "pasand ki bhasha"},
    "contact_channel": {"en": "contact preference", "hinglish": "contact preference"},
    "preferred_name": {"en": "preferred name", "hinglish": "pasand ka naam"},
    "bill_reminder": {"en": "bill reminder preference", "hinglish": "bill reminder preference"},
    "note": {"en": "note", "hinglish": "note"},
}


def t(key: str, lang: str, **kwargs) -> str:
    return TEMPLATES[key][reply_language(lang)].format(**kwargs)


def slot_text(slots: list[str], lang: str) -> str:
    labels = [SLOT_LABELS.get(s, {}).get(reply_language(lang), s) for s in slots]
    joiner = " aur " if reply_language(lang) == "hinglish" else " and "
    return joiner.join(labels)


def memory_label(key: str, lang: str) -> str:
    return MEMORY_LABELS.get(key, {}).get(reply_language(lang), key.replace("_", " "))
