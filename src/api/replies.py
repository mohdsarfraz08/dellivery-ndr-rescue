"""Replies in the customer's language. English stays in main.py."""

import re
from datetime import date

_HINGLISH = re.compile(r"\b(kal|parso|haan|nahi|nahin|bhej|chahiye|subah|shaam|dopahar|mera|karo|hai)\b", re.IGNORECASE)


def _detect(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    return "hinglish" if _HINGLISH.search(text) else "en"


def language_of(text: str, earlier: list[str]) -> str:
    lang = _detect(text)
    if lang != "en" or len(text.split()) > 3:
        return lang
    # A short "yes" or "stop" keeps the language used before.
    return next((d for d in map(_detect, reversed(earlier)) if d != "en"), "en")


# Order: hinglish, hi, ta
_T = {
    "confirm_reschedule": ("Confirm karein: delivery {day} ko {slot} mein? haan ya nahi likhein.", "पुष्टि करें: डिलीवरी {day} को {slot}? हाँ या नहीं लिखें।", "உறுதி செய்யவும்: {day} அன்று {slot} டெலிவரி? ஆம் அல்லது இல்லை."),
    "confirm_address": ("Naya address confirm karein: {address}. haan ya nahi likhein.", "नया पता पक्का करें: {address}। हाँ या नहीं लिखें।", "புதிய முகவரி: {address}. ஆம் அல்லது இல்லை."),
    "confirm_prepaid": ("Order ko prepaid karein? haan ya nahi likhein.", "ऑर्डर को प्रीपेड करें? हाँ या नहीं लिखें।", "ஆர்டரை ப்ரீபெய்டாக மாற்றவா? ஆம் அல்லது இல்லை."),
    "confirm_rto": ("Parcel seller ko wapas jayega aur deliver nahi hoga. Confirm? haan ya nahi.", "पार्सल विक्रेता को वापस जाएगा और डिलीवर नहीं होगा। हाँ या नहीं लिखें।", "பார்சல் விற்பனையாளருக்கு திரும்பும், டெலிவரி ஆகாது. ஆம் அல்லது இல்லை."),
    "reschedule_confirmed": ("Ho gaya! Delivery reschedule kar di gayi hai.", "हो गया! डिलीवरी का नया समय तय हो गया है।", "முடிந்தது! டெலிவரி மாற்றி அமைக்கப்பட்டது."),
    "address_updated": ("Aapka address update ho gaya hai.", "आपका पता अपडेट हो गया है।", "உங்கள் முகவரி புதுப்பிக்கப்பட்டது."),
    "rto_confirmed": ("Theek hai. Parcel wapas bheja jayega.", "ठीक है। पार्सल वापस भेजा जाएगा।", "சரி. பார்சல் திருப்பி அனுப்பப்படும்."),
    "prepaid_link_sent": ("Prepaid payment link bheja ja raha hai.", "प्रीपेड भुगतान लिंक भेजा जा रहा है।", "ப்ரீபெய்ட் கட்டண இணைப்பு அனுப்பப்படுகிறது."),
    "opt_out_confirmed": ("Ab aapko delivery messages nahi bheje jayenge.", "अब आपको डिलीवरी संदेश नहीं भेजे जाएँगे।", "இனி டெலிவரி செய்திகள் அனுப்பப்படாது."),
    "ask_address_details": ("Ghar number, landmark aur 6 digit pincode bhejein.", "घर नंबर, लैंडमार्क और 6 अंकों का पिनकोड भेजें।", "வீட்டு எண், அடையாளம், 6 இலக்க பின்கோடு அனுப்பவும்."),
    "ask_valid_slot": ("Slot chunein: morning, afternoon ya evening.", "समय चुनें: सुबह, दोपहर या शाम।", "நேரத்தை தேர்வு செய்யவும்: காலை, மதியம், மாலை."),
    "ask_valid_date": ("Agle 3 din mein koi date batayein (Sunday nahi).", "अगले 3 दिनों में कोई तारीख बताएँ (रविवार नहीं)।", "அடுத்த 3 நாட்களில் ஒரு தேதி சொல்லவும் (ஞாயிறு இல்லை)."),
    "escalate": ("Hamara support agent aapse baat karega.", "हमारा सहायता एजेंट आपसे बात करेगा।", "எங்கள் உதவி அலுவலர் உங்களைத் தொடர்பு கொள்வார்."),
}


_SLOTS = {
    "morning": {"hi": "सुबह", "ta": "காலை"},
    "afternoon": {"hi": "दोपहर", "ta": "மதியம்"},
    "evening": {"hi": "शाम", "ta": "மாலை"},
}


def localize(key: str, pending: dict | None, lang: str) -> str | None:
    if key.startswith("ask_valid_date"):
        key = "ask_valid_date"
    elif key.startswith("escalate") or key == "safe_fallback":
        key = "escalate"
    if lang == "en" or key not in _T:
        return None
    text = _T[key][("hinglish", "hi", "ta").index(lang)]
    values = {}
    if pending and pending.get("delivery_date"):
        day = date.fromisoformat(str(pending["delivery_date"]))
        values = {"day": f"{day:%d-%m-%Y}", "slot": _SLOTS.get(pending["slot"], {}).get(lang, pending["slot"])}
    if pending and pending.get("pincode"):
        parts = (pending.get("address"), pending.get("landmark"), pending.get("pincode"))
        values["address"] = ", ".join(str(p) for p in parts if p)
    try:
        return text.format(**values)
    except KeyError:
        return None
