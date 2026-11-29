"""LLM & Strict Deterministic Clinical Parser service for medical extraction.

Supports:
1. Groq Cloud LLM (llama-3.3-70b-versatile) when GROQ_API_KEY is configured
2. Local Ollama LLM (e.g., llama3.2:3b) when a local Ollama daemon is running
3. Zero-hallucination DeterministicClinicalParser offline fallback

CRITICAL CLINICAL SAFETY RULE:
NEVER invent, suggest, recommend, or inject medications, tablets, dosages, or diagnoses
that were not explicitly spoken by the doctor/patient in the consultation transcript.
"""

import json
import re
import time
import unicodedata
from typing import Any, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel

from app.core.config import settings
from app.core.logging import get_logger

T = TypeVar("T", bound=BaseModel)

logger = get_logger(__name__)

STRICT_CLINICAL_SYSTEM_PROMPT = (
    "You are a clinical medical scribe extracting structured notes from a real multilingual "
    "doctor-patient consultation transcript (English, Hindi, Hinglish, Malayalam, or regional text). "
    "CRITICAL RULES:\n"
    "1. FILTER OUT non-clinical chit-chat (greetings, weather, traffic, family/sports talk, phone "
    "interruptions, waiting room banter, acknowledgements like ok/theek hai/shari). Do NOT include "
    "small talk in chief_complaint, history_of_present_illness, diet, or care notes.\n"
    "2. Extract ONLY clinical facts explicitly stated by the doctor or patient.\n"
    "3. NEVER suggest, recommend, assume, or add any medication, tablet, dosage, frequency, diagnosis, "
    "investigation, or advice that does NOT appear verbatim or directly in the transcript.\n"
    "4. If something was not stated, return null or an empty array []. "
    "Always respond with valid JSON matching the schema with no markdown commentary."
)


def _extract_transcript_body(prompt_or_transcript: str) -> str:
    """Pull raw transcript content out of an extraction prompt."""
    for marker in ("Conversation:\n", "Conversation:", "Transcript:\n", "Transcript:"):
        idx = prompt_or_transcript.rfind(marker)
        if idx != -1:
            return prompt_or_transcript[idx + len(marker) :].strip()
    return prompt_or_transcript.strip()


def _detect_prompt_section(prompt: str, response_model: Type[T]) -> str:
    """Determine which clinical entity is being extracted."""
    name = response_model.__name__.lower()
    if "patientdetails" in name:
        return "patient_details"
    if "symptom" in name:
        return "symptoms"
    if "prescription" in name:
        return "prescription"
    if "diet" in name:
        return "diet_plan"
    if "care" in name:
        return "care_instructions"
    if "vital" in name:
        return "vitals"
    lowered = prompt.lower()
    if "prescription" in lowered or "medications" in lowered:
        return "prescription"
    if "vital signs" in lowered:
        return "vitals"
    if "diet plan" in lowered:
        return "diet_plan"
    if "care instructions" in lowered:
        return "care_instructions"
    if "symptoms" in lowered:
        return "symptoms"
    return "patient_details"


def _normalize_latin_diacritics(text: str) -> str:
    """Fold Latin-extended macrons/accents (e.g. 'būkhar' -> 'bukhar') while preserving Indic scripts."""
    out: list[str] = []
    for ch in text:
        if ord(ch) < 0x0300:
            decomp = unicodedata.normalize("NFKD", ch)
            out.extend(c for c in decomp if not unicodedata.combining(c))
        else:
            out.append(ch)
    return "".join(out)


def _split_clauses(transcript: str) -> list[str]:
    """Split multilingual consultation transcript into sentence/clause units safely."""
    # Protect decimals (101.2, 2.5) and common abbreviations (Dr., Tab., Cap.) before splitting on '.'
    protected = re.sub(
        r"\b(Dr|Mr|Mrs|Ms|St|Tab|Cap|Syp|Inj|No)\.",
        r"\1<DOT>",
        transcript,
        flags=re.IGNORECASE,
    )
    raw = re.split(r"(?:\n+|[?!।;]+|(?<!\d)\.(?!\d))", protected)
    clauses: list[str] = []
    for chunk in raw:
        restored = chunk.replace("<DOT>", ".")
        cleaned = re.sub(r"\s+", " ", restored).strip(" ,:-")
        if cleaned:
            clauses.append(cleaned)
    return clauses


_LEADING_GREETING_RE = re.compile(
    r"^(?:(?:doctor|patient|dr|pt)\s*:\s*)?"
    r"((?:hello|hi|hey|good\s+(?:morning|afternoon|evening)|namaste|namaskaram|vanakkam|"
    r"how\s+are\s+you(?:\s+(?:doing|today))?|kaise\s+(?:ho|hain)|kya\s+haal\s+hai|sukhamaano|"
    r"this\s+is\s+(?:dr\.?|doctor\s+)?[a-z]+(?:\s+[a-z]+){0,3})"
    r"(?:\s+(?:doctor|sir|ma'am|madam|ji|bhai))?)"
    r"[,:\-\s]+(.+)$",
    re.IGNORECASE,
)

_CLINICAL_SIGNAL_RE = re.compile(
    r"(?:"
    r"\b(?:fever|bukhar|bhukhar|bhukhaar|bookhar|bukar|pani|panim|temperature|body\s*temp|temp|pyrexia|"
    r"cough|khansi|khaasi|khasi|khancei|khanse|khan\s*si|chuma|chumayem|"
    r"headache|sar\s*dard|head\s*pain|migraine|thalavedana|thala\s*vedana|throat|so\s+throat|gale|thondavedana|thonda\s*vedana|"
    r"cold|zukam|sardi|runny\s*nose|jaladosham|nasal|sinus(?:itis)?|tonsillitis|pharyngitis|bronchitis|urti|pneumonia|"
    r"pain|ache|dard|vedana|acidity|heartburn|reflux|gastritis|gastroenteritis|food\s*poisoning|gas|ulcer|gerd|"
    r"nausea|vomit|vomiting|ulti|chardi|diarrhea|loose\s*motion|dast|dizzy|dizziness|vertigo|chakkar|"
    r"chest|breathless|wheez|dyspnea|shortness\s*of\s*breath|saans|shwasam|fatigue|weakness|kamzori|ksheenam|tired|"
    r"rash|itch|itching|khujli|swelling|swollen|edema|numb|tingling|burn|burning|bleed|bleeding|infection|wound|injury|fracture|sprain|"
    r"sugar|glucose|rbs|fbs|ppbs|diabetes|diabetic|hypertension|hypotension|bp|blood\s*pressure|pulse|heart\s*rate|hr|spo2|oxygen|saturation|"
    r"thyroid|hypothyroidism|asthma|allergic|allergy|viral|typhoid|dengue|malaria|uti|urinary|anemia|jaundice|arthritis|conjunctivitis|"
    r"diagnosis|diagnosed|impression|symptom|problem|suffering|history\s+of|"
    r"weight|height|kg|kgs|cm|blood\s*group|years?\s*old|yrs?\s*old|saal|age|patient(?:'s)?\s*name|"
    r"tablet|tablets|tab|capsule|capsules|cap|syrup|syp|injection|inj|drop|drops|ointment|cream|gel|inhaler|puff|"
    r"goli|gulika|gullig\w*|medicine|medication|prescrib|dose|dosage|mg|mcg|ml|iu|mmhg|"
    r"twice|thrice|once|(?:times|x)\s*(?:a\s*day|daily|per\s*day)|daily|od|bd|tds|tid|qid|hs|sos|"
    r"subah|shaam|raat|neram|thavana|ravile|uchakku|raathri|bhakshanam|din|dins|dinme|dinse|dintak|divasam|divasamaai|aazhcha|weeks?|months?|"
    r"paracetamol|parasyetomol|paracemol|parasettamol|dolo|dollo|doulo|crocin|calpol|azithromycin|azithromysin|azithral|"
    r"amoxicillin|amoxycillin|augmentin|amoxyclav|clavam|moxikind|pantoprazole|pantaprazole|pan\s*40|pan\s*d|"
    r"omeprazole|omez|rabeprazole|razo|cetirizine|cetrizine|levocetirizine|montair|montelukast|monticope|allegra|"
    r"ibuprofen|combiflam|flexon|diclofenac|voveran|aceclofenac|zerodol|metformin|glimepiride|amlodipine|telmisartan|telma|"
    r"atorvastatin|rosuvastatin|ecospirin|aspirin|clopidogrel|ondansetron|emeset|domperidone|eldoper|"
    r"ors|electral|zinc|zincovit|becosules|neurobion|shelcal|vitamin|calcium|cefixime|taxim|ciprofloxacin|ofloxacin|"
    r"metronidazole|doxycycline|prednisolone|salbutamol|asthalin|budesonide|thyroxine|thyronorm|eltroxin|"
    r"penicillin|sulfa|ascoril|benadryl|grilinctus|sinarest|ambroxol|"
    r"cbc|complete\s*blood\s*count|blood\s*test|x[-\s]?ray|crp|widal|hba1c|lft|kft|rft|"
    r"lipid|tsh|ecg|ultrasound|usg|sonography|urine|scan|follow\s*up|review|revisit|come\s*back|"
    r"avoid|oily|spicy|fried|junk|diet|khichdi|soup|water|fluids?|hydrate|hydration|paani|vellam|chooduvellam|"
    r"rest|sleep|steam|gargle|vishramam|warning|emergency|hospital|worse)\b"
    r"|\b[01]\s*[-/\s]\s*[01]\s*[-/\s]\s*[01]\b"
    r"|\d{2,3}\s*(?:/|over|by|bar|ba+r|upon)\s*\d{2,3}"
    r"|°\s*[fc]|\b\d{2,3}(?:\.\d+)?\s*degrees?\b"
    r"|बुखार|भुकार|भुपार|भुषार|शूकार|खांसी|खाँसी|खासी|कानसी|आगानसी|चानसी|जुकाम|सर्दी|दर्द|दस्त|उल्टी|कमजोरी|चक्कर|सांस|खुजली|दाने|एसिडिटी|जलन|बीपी|"
    r"पैरासिटामोल|पेरासिटामोल|डोलो|एज़िथ्रोमाइसिन|अमोक्सिसिलिन|पैंटोप्राज़ोल|सेटिरिज़िन|मेटफॉर्मिन|आइबुप्रोफेन|कॉम्बिफ्लैम|"
    r"टैबलेट|गोली|कैप्सूल|सिरप|दवा|खाने|भोजन|खाली\s*पेट|सुबह|दोपहर|शाम|रात|दिन|सप्ताह|हफ्ते|महीने|"
    r"आराम|भाप|गरारे|पानी|परहेज|तला|ठंडा"
    r"|പനി|പണേയു|ചുമ|ചുമേയു|തലവേദന|തൊണ്ടവേദന|ജലദോഷം|വേദന|വയറു|ഛർദ്ദി|ക്ഷീണം|ശ്വാസമുട്ടൽ|തലകറക്കം|"
    r"ഗുളിക|ഗുളീക|മരുന്ന്|നേരം|തവണ|രാവിലെ|ഉച്ചയ്ക്ക്|രാത്രി|ഭക്ഷണ|വെറും\s*വയറ്റിൽ|ദിവസം|ദീവസമായു|ആഴ്ച|"
    r"വെള്ളം|ചൂടുവെള്ളം|വിശ്രമം|വീണ്ടും|തിരികെ|പാരസെറ്റമോൾ|പാരസെട്ടമോള്|ഡോളോ"
    r"|பனி|காய்ச்சல்|சுமையும்|இருமல்|பாரசெட்டமோல்|டோலோ|குளிக|மாத்திரை|திவச"
    r")",
    re.IGNORECASE,
)

_CONCRETE_CLINICAL_FACT_RE = re.compile(
    r"(?:"
    r"\b(?:fever|bukhar|bhukhar|bhukhaar|bookhar|panim|cough|khansi|khaasi|khancei|chumayem|headache|throat|pain|ache|dard|vedana|vomit|nausea|diarrhea|dizzy|vertigo|"
    r"rash|itch|swelling|infection|typhoid|dengue|malaria|migraine|asthma|hypertension|diabetes|gastritis|urti|"
    r"bp|blood\s*pressure|pulse|spo2|oxygen|temp(?:erature)?|sugar|glucose|weight|height|allergic|allergy|"
    r"tablet|tab|capsule|cap|syrup|syp|inj|injection|drop|inhaler|mg|mcg|ml|daily|twice|thrice|od|bd|tds|qid|hs|sos|"
    r"paracetamol|parasyetomol|parasettamol|dolo|doulo|crocin|calpol|azithromycin|amoxicillin|augmentin|pantoprazole|cetirizine|ibuprofen|combiflam|"
    r"metformin|amlodipine|telmisartan|ondansetron|domperidone|cefixime|ciprofloxacin|salbutamol|montelukast|"
    r"cbc|x[-\s]?ray|crp|hba1c|ecg|ultrasound|usg|urine|follow\s*up|revisit|avoid\s+(?:oily|spicy|fried|cold)|water|rest|steam|gargle)\b"
    r"|\d{2,3}\s*(?:/|bar|by|over|upon)\s*\d{2,3}|\b[01]\s*[-/]\s*[01]\s*[-/]\s*[01]\b|°\s*[fc]"
    r"|बुखार|भुकार|भुपार|भुषार|शूकार|खांसी|खासी|कानसी|आगानसी|चानसी|दर्द|दस्त|उल्टी|बीपी|टैबलेट|गोली|पैरासिटामोल|पेरासिटामोल|डोलो|പനി|പണേയു|ചുമ|ചുമേയു|ഗുളിക|ഗുളീക|പാരസെറ്റമോൾ|പാരസെട്ടമോള്|பனி|சுமையும்|பாரசெட்டமோல்|குளிக"
    r")",
    re.IGNORECASE,
)

_NOISE_CHITCHAT_RE = re.compile(
    r"(?:"
    r"\b(?:hello|hi|hey|good\s+(?:morning|afternoon|evening)|namaste|namaskaram|vanakkam|"
    r"how\s+are\s+you|kaise\s+(?:ho|hain)|kya\s+haal|sukhamaano|"
    r"i\s+am\s+from|we\s+are\s+from|where\s+are\s+you\s+from|nice\s+to\s+meet\s+you|"
    r"big\s+family|how\s+is\s+your\s+family|"
    r"hope\s+you\s+are\s+getting|are\s+you\s+getting\s+me|can\s+you\s+hear|do\s+you\s+hear\s+me|"
    r"would\s+like\s+to\s+know\s+more\s+about\s+you|tell\s+me\s+(?:more\s+)?about\s+yourself|"
    r"don'?t\s+know\s+much\s+about\s+that|describe\s+(?:your|the)\s+disease\s+elaborately|"
    r"i\s+guess\s+you\s+also\s+have\s+to\s+bring|if\s+you\s+want,?\s+i\s+can|"
    r"traffic|weather|rain|barish|mazha|mausam|climate|hot\s+today|cold\s+outside|"
    r"cricket|match|score|football|movie|film|serial|song|music|politics|election|news|"
    r"kids|children|school|college|exam|office|salary|market|shopping|wedding|party|holiday|"
    r"car|bus|train|flight|parking|reception|wait\s+a\s*(?:second|minute|sec|min)|hold\s+on|"
    r"ek\s+minute|oru\s+nimisham|sit\s+down|baithiye|irikk|testing\s+mic|"
    r"phone\s+(?:is\s+)?ringing|battery|wifi|network|"
    r"thank\s+you|thanks|dhanyawad|shukriya|nanni|you're\s+welcome|"
    r"okay|ok|alright|theek\s+hai|achha|shari|ji\s+haan)\b"
    r"|नमस्ते|प्रणाम|मौसम|बारिश|ट्रैफिक|धन्यवाद|शुक्रिया|ठीक\s+है|नन्नि|നമസ്കാരം|നന്ദി|ശരി|മഴ|ട്രാഫിക്"
    r")",
    re.IGNORECASE,
)


def filter_clinical_transcript(transcript: str) -> dict[str, Any]:
    """
    Separate true clinical statements (symptoms, vitals, meds, tests, care) from
    greetings, introductions, acoustic filler, and casual doctor-patient small talk.
    """
    text = (transcript or "").strip()
    if not text:
        return {
            "clinical_transcript": "",
            "raw_clause_count": 0,
            "kept_clause_count": 0,
            "filtered_count": 0,
            "clinical_focus_lines": [],
            "filtered_noise_lines": [],
        }

    raw_clauses = _split_clauses(_normalize_latin_diacritics(text))
    clinical_lines: list[str] = []
    filtered_noise: list[str] = []

    honorific_only = {"doctor", "sir", "ma'am", "madam", "ji", "bhai", "doc"}

    for clause in raw_clauses:
        working = clause
        speaker_prefix = ""
        m_spk = re.match(r"^((?:doctor|patient|dr|pt)\s*:\s*)(.+)$", working, re.IGNORECASE)
        if m_spk:
            speaker_prefix = m_spk.group(1)

        m_greet = _LEADING_GREETING_RE.match(working)
        if m_greet:
            greeting_part = m_greet.group(1).strip(" ,:-")
            remainder = m_greet.group(2).strip(" ,:-")
            if remainder and remainder.lower() not in honorific_only:
                filtered_noise.append(greeting_part)
                working = f"{speaker_prefix}{remainder}" if speaker_prefix else remainder
            elif not remainder or remainder.lower() in honorific_only:
                filtered_noise.append(working)
                continue

        # Pure self-intro / social filler with zero medical terms
        if re.match(r"^(?:this\s+is\s+(?:dr\.?|doctor\s+)?[a-z]+(?:\s+[a-z]+){0,3}|i\s+am\s+(?:dr\.?|from)\b)", working, re.I) and not _CONCRETE_CLINICAL_FACT_RE.search(working):
            filtered_noise.append(working)
            continue

        has_noise = bool(_NOISE_CHITCHAT_RE.search(working))
        has_clinical = bool(_CLINICAL_SIGNAL_RE.search(working))
        has_concrete_clinical = bool(_CONCRETE_CLINICAL_FACT_RE.search(working))

        if has_noise and not has_concrete_clinical:
            filtered_noise.append(working)
        elif has_clinical:
            clinical_lines.append(working)
        else:
            # Drop non-clinical conversational filler regardless of length unless it states duration/clinical timeline
            has_timeline = bool(
                re.search(r"\b(?:since|past|last|for)\s+\d+\s*(?:days?|weeks?|months?|years?|hrs?|hours?)\b", working, re.I)
            )
            if has_timeline:
                clinical_lines.append(working)
            else:
                filtered_noise.append(working)

    return {
        "clinical_transcript": ". ".join(clinical_lines),
        "raw_clause_count": len(raw_clauses),
        "kept_clause_count": len(clinical_lines),
        "filtered_count": len(filtered_noise),
        "clinical_focus_lines": clinical_lines,
        "filtered_noise_lines": filtered_noise,
    }


def _parse_frequency_and_times(clause_lower: str) -> tuple[Optional[str], Optional[int], Optional[str]]:
    """Parse exact spoken dosing frequency (`X times a day`, OD/BD/TDS/QID, 1-0-1) and timing."""
    times_per_day: Optional[int] = None
    freq_label: Optional[str] = None
    timing: Optional[str] = None

    # Pattern 1: "3 times a day" / "2 times daily" / "four times a day" / "दो बार" / "तीन बार"
    word_num = {
        "one": 1, "once": 1, "two": 2, "twice": 2, "three": 3, "thrice": 3, "four": 4,
        "ek": 1, "do": 2, "teen": 3, "char": 4,
        "oru": 1, "randu": 2, "moonu": 3, "moonnu": 3, "naalu": 4,
        "एक": 1, "दो": 2, "तीन": 3, "चार": 4,
        "ഒരു": 1, "രണ്ട്": 2, "രണ്ടു": 2, "മൂന്ന്": 3, "മൂന്നു": 3, "നാല്": 4,
    }
    m_x = re.search(
        r"(?:\b(\d+|one|two|three|four|once|twice|thrice|ek|do|teen|char|oru|randu|moonu|moonnu|naalu)\s*"
        r"(?:(?:times?|x)\s*(?:a\s*day|daily|per\s*day|in\s*a\s*day)|ba+r(?:\s*roz|\s*din\s*mein)?|neram|thavana)\b|"
        r"(?:दिन\s*में\s*)?(\d+|एक|दो|तीन|चार)\s*बार|"
        r"(\d+|ഒരു|രണ്ട്|രണ്ടു|മൂന്ന്|മൂന്നു|നാല്)\s*(?:നേരം|തവണ))",
        clause_lower,
    )
    if m_x:
        token = m_x.group(1) or m_x.group(2) or m_x.group(3)
        count = int(token) if token.isdigit() else word_num.get(token, 1)
        times_per_day = max(1, min(6, count))
        code = {1: "once daily (OD)", 2: "twice daily (BD)", 3: "three times daily (TDS)", 4: "four times daily (QID)"}
        freq_label = code.get(times_per_day, f"{times_per_day} times a day")

    # Pattern 2: Indian prescription shorthand "1-0-1", "1-1-1", "0-0-1", "1 0 1"
    if freq_label is None:
        m_dash = re.search(r"\b([01])\s*(?:[-/]|,\s*|\s)\s*([01])\s*(?:[-/]|,\s*|\s)\s*([01])\b", clause_lower)
        if m_dash:
            morn, aft, night = int(m_dash.group(1)), int(m_dash.group(2)), int(m_dash.group(3))
            count = morn + aft + night
            times_per_day = max(1, count)
            slots = []
            if morn:
                slots.append("morning")
            if aft:
                slots.append("afternoon")
            if night:
                slots.append("night")
            timing = ", ".join(slots) if slots else None
            code = {1: "once daily (OD)", 2: "twice daily (BD)", 3: "three times daily (TDS)"}
            freq_label = f"{code.get(count, f'{count} times a day')} [{morn}-{aft}-{night}]"

    # Pattern 3: Clinical abbreviations & multilingual phrases (check multi-dose patterns BEFORE single morning/night)
    if freq_label is None:
        if re.search(r"\b(four\s*times|q\.?i\.?d\.?)\b", clause_lower):
            freq_label = "four times daily (QID)"
            times_per_day = 4
        elif re.search(
            r"(?:\b(?:three\s*times|thrice\s*daily|t\.?d\.?s\.?|t\.?i\.?d\.?|ravile\s*uchakku\s*raathri)\b|सुबह\s*दोपहर\s*शाम|രാവിലെ\s*ഉച്ചയ്ക്ക്\s*രാത്രി)",
            clause_lower,
        ):
            freq_label = "three times daily (TDS)"
            times_per_day = 3
            timing = timing or "morning, afternoon, night"
        elif re.search(
            r"(?:\b(?:twice\s*daily|twice\s*a\s*day|two\s*times|b\.?d\.?|subah\s*(?:aur\s*|and\s*)?shaam|ravile\s*(?:yum\s*)?raathri|morning\s*and\s*(?:night|evening))\b|सुबह\s*(?:और\s*)?शाम|രാവിലെ\s*(?:യും\s*)?രാത്രി)",
            clause_lower,
        ):
            freq_label = "twice daily (BD)"
            times_per_day = 2
            timing = timing or "morning, night"
        elif re.search(
            r"(?:\b(?:once\s*daily|once\s*a\s*day|o\.?d\.?|every\s*morning|subah|ravile|before\s*breakfast|empty\s*stomach|khali\s*pet|verum\s*vayattil)\b|सुबह\s*एक\s*बार|रोज\s*एक\s*बार|खाली\s*पेट|രാവിലെ|വെറും\s*വയറ്റിൽ)",
            clause_lower,
        ):
            freq_label = "once daily (OD)"
            times_per_day = 1
        elif re.search(r"(?:\b(?:bedtime|at\s*night|h\.?s\.?|raat\s*ko|sote\s*samay|raathri)\b|रात\s*को\s*(?:सोते\s*समय)?|രാത്രി)", clause_lower):
            freq_label = "at bedtime (HS)"
            times_per_day = 1
            timing = timing or "night"
        elif re.search(r"(?:\b(?:sos|as\s*needed|when\s*required|zaroorat\s*padne\s*par|if\s*pain|if\s*fever)\b|जरूरत\s*पड़ने\s*पर|ആവശ്യമുള്ളപ്പോൾ)", clause_lower):
            freq_label = "as needed (SOS)"
            times_per_day = 1

    # Infer default timing slots if still unset
    if timing is None and times_per_day:
        if times_per_day == 1:
            if (
                "morning" in clause_lower
                or "subah" in clause_lower
                or "ravile" in clause_lower
                or "രാവിലെ" in clause_lower
                or "empty stomach" in clause_lower
                or "before breakfast" in clause_lower
                or "khali pet" in clause_lower
                or "खाली पेट" in clause_lower
                or "വെറും വയറ്റിൽ" in clause_lower
            ):
                timing = "morning"
            elif "night" in clause_lower or "raat" in clause_lower or "raathri" in clause_lower or "രാത്രി" in clause_lower or "bedtime" in clause_lower:
                timing = "night"
        elif times_per_day == 2:
            timing = "morning, night"
        elif times_per_day == 3:
            timing = "morning, afternoon, night"

    return freq_label, times_per_day, timing


def _parse_relation_to_food(clause_lower: str) -> Optional[str]:
    if re.search(r"(?:\b(?:empty\s*stomach|khali\s*pet|before\s*breakfast|verum\s*vayattil)\b|खाली\s*पेट|വെറും\s*വയറ്റിൽ)", clause_lower):
        return "empty_stomach"
    if re.search(r"(?:\b(?:before\s*(?:food|meal|meals|eating|lunch|dinner)|khan[ei]\s*se\s*pehle|bhakshanathinu\s*munbu)\b|(?:खाने|भोजन)\s*से\s*पहले|ഭക്ഷണത്തിന്\s*മുമ്പ്)", clause_lower):
        return "before"
    if re.search(r"(?:\b(?:after\s*(?:food|meal|meals|eating|breakfast|lunch|dinner)|khan[ei]\s*ke\s*ba+d|bhakshanathinu\s*shesham)\b|(?:खाने|काने|कहने|भोजन|नाश्ते)\s*के\s*(?:बाद|बार)|ഭക്ഷണത്തിന്\s*ശേഷം)", clause_lower):
        return "after"
    if re.search(r"(?:\b(?:with\s*(?:food|meal|meals)|khan[ei]\s*ke\s*saath)\b|(?:खाने|भोजन)\s*के\s*साथ|ഭക്ഷണത്തോടൊപ്പം)", clause_lower):
        return "with"
    return None


def _parse_duration_days(clause_lower: str) -> Optional[int]:
    word_nums = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "seven": 7, "ten": 10, "fourteen": 14, "fifteen": 15, "thirty": 30,
        "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "saat": 7, "das": 10,
        "oru": 1, "randu": 2, "moonu": 3, "moonnu": 3, "munu": 3, "muna": 3, "naalu": 4, "anchu": 5, "ezhu": 7,
        "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "सात": 7, "दस": 10,
        "ഒരു": 1, "രണ്ട്": 2, "രണ്ടു": 2, "മൂന്ന്": 3, "മൂന്നു": 3, "നാല്": 4, "അഞ്ച്": 5, "ഏഴ്": 7,
        "மூனு": 3, "மூன்று": 3,
    }
    num_alt = r"\d+|one|two|three|four|five|six|seven|ten|fourteen|fifteen|thirty|ek|do|teen|char|paanch|saat|das|oru|randu|moonu|moonnu|munu|muna|naalu|anchu|ezhu|एक|दो|तीन|चार|पांच|पाँच|छह|सात|दस|ഒരു|രണ്ട്|രണ്ടു|മൂന്ന്|മൂന്നു|നാല്|അഞ്ച്|ഏഴ്|மூனு|மூன்று"
    unit_alt = r"days?|din(?:tak|on|se)?|divasam(?:aai|ayi)?|weeks?|hafta|hafte|aazhcha|months?|mahine|दिनों|दिन|सप्ताह|हफ्ते|हफ़्ते|महीने|माह|ദിവസം|ദീവസ(?:മായു|മായി)?|ആഴ്ച|മാസം|திவச(?:மாயி)?|நாட்கள்|நாள்"
    # Prefer explicit prescription duration ("for 5 days") over symptom onset ("since 3 days")
    m_dur = re.search(rf"\bfor\s+(?:the\s+next\s+)?({num_alt})\s*({unit_alt})\b", clause_lower)
    if not m_dur:
        m_dur = re.search(rf"({num_alt})\s*({unit_alt})", clause_lower)
    if not m_dur:
        return None
    raw_num, unit = m_dur.group(1), m_dur.group(2)
    val = int(raw_num) if raw_num.isdigit() else word_nums.get(raw_num, 1)
    if unit.startswith(("week", "haft", "aazh", "सप्त", "हफ", "हफ़", "ആഴ")):
        return val * 7
    if unit.startswith(("month", "mahin", "मही", "माह", "മാസ")):
        return val * 30
    return max(1, min(365, val))


def _normalize_clinical_text_for_parsing(text: str) -> str:
    """Normalize spoken Whisper number/medical slips (e.g. 'parasyetomol', 'five hundred mg', 'so throat') safely."""
    out = _normalize_latin_diacritics(text or "")
    if not out:
        return out
    phonetic_slips: tuple[tuple[re.Pattern[str], str], ...] = (
        (re.compile(r"\b(?:parasyetomol|paracemol|parasetamol|parasettamol|paracitamol|parasitamol|paracetemol|paracetmol|pacetemol|paracetamole|para\s+set\s+a\s+mol\w*|para\s+settamol|para\s+setamol|para\s+citamol|para\s+seem\s+all|para\s+sita\s+mall|paraceta\s+mall|per\s+se\s+to\s+mall|para\s+si\s+tumal|fyara\s+si\s+tumal)\b", re.I), "Paracetamol"),
        (re.compile(r"(?:तेखले\s*परा\s*सितामोल|तेखलेपरा\s*सितामोल)"), "टैबलेट पैरासिटामोल"),
        (re.compile(r"(?:पेरा\s*सिटामोल|पैरा\s*सितामोल|पैरा\s*सिटामोल|परसिटामोल|पेरासिटामोल|परा\s*सितामोल)"), "पैरासिटामोल"),
        (re.compile(r"\b(?:pantaprazole|pantoprazol|pentoprazole|panto\s+prazole)\b", re.I), "Pantoprazole"),
        (re.compile(r"\b(?:azithromysin|azitromicin|azithro\s+mycin)\b", re.I), "Azithromycin"),
        (re.compile(r"\b(?:amoxycillin|amoxisilin|amoxi\s+cillin)\b", re.I), "Amoxicillin"),
        (re.compile(r"\b(?:augmentine|aug\s+mentin)\b", re.I), "Augmentin"),
        (re.compile(r"\b(?:cetrizine|setirizine|citrizine|cetirizin)\b", re.I), "Cetirizine"),
        (re.compile(r"\b(?:levocetrizine|levo\s+cetirizine)\b", re.I), "Levocetirizine"),
        (re.compile(r"\b(?:montelucast|monti\s+lukast)\b", re.I), "Montelukast"),
        (re.compile(r"\b(?:metformine|met\s+formin)\b", re.I), "Metformin"),
        (re.compile(r"\b(?:telmisarton|telmi\s+sartan)\b", re.I), "Telmisartan"),
        (re.compile(r"\b(?:amlodipin|amlo\s+dipine)\b", re.I), "Amlodipine"),
        (re.compile(r"\b(?:ibuprufen|ibu\s+profen)\b", re.I), "Ibuprofen"),
        (re.compile(r"\b(?:combiflame|combi\s+flam)\b", re.I), "Combiflam"),
        (re.compile(r"\b(?:cefixim|sefixime)\b", re.I), "Cefixime"),
        (re.compile(r"\b(?:ciprofloxasin|cipro\s+floxacin)\b", re.I), "Ciprofloxacin"),
        (re.compile(r"\b(?:domperidon|dom\s+peridone)\b", re.I), "Domperidone"),
        (re.compile(r"\b(?:ondansetrone|ondan\s+setron)\b", re.I), "Ondansetron"),
        (re.compile(r"\b(?:dollo|dolos|doulo)\b", re.I), "Dolo"),
        (re.compile(r"\b(tablet|tab\.?|cap\.?|take)[,\s]+(?:\$?\s*2\.?\s*|\$|dollar\s+)(650|500)\b", re.I), r"\1 Dolo \2"),
        (re.compile(r"\b(?:gulliga\w*|gulikakazh\w*)\b", re.I), "tablet"),
        (re.compile(r"(?:\b|\s)(?:ملگرانز|ملگرام|ملی\s*گرام|ملیگرام)"), " mg"),
        (re.compile(r"(\d+)\s*مجھ(?:\b|\s)"), r"\1 mg "),
        (re.compile(r"\bso\s+throat\b", re.I), "sore throat"),
        (re.compile(r"\bwise\s+da[iy]ly\b", re.I), "twice daily"),
        (re.compile(r"\bwise\s+(after|before|with|for)\b", re.I), r"twice \1"),
        (re.compile(r"\bmilligrams?\b", re.I), "mg"),
        (re.compile(r"\bmicrograms?\b", re.I), "mcg"),
        (re.compile(r"\bmillilit(?:er|re)s?\b", re.I), "ml"),
        (re.compile(r"(?:मिलिग्राम्स?|मिलीग्राम्स?|एमजी|मिग्रा)"), "mg"),
        (re.compile(r"थ्री\s*टाइम्स?\s*(?:अ\s*डे|अडे|ए\s*डे|डेली)"), "3 times a day"),
        (re.compile(r"ट्वाइस\s*(?:अ\s*डे|अडे|डेली)"), "twice daily"),
        (re.compile(r"वन्स\s*(?:अ\s*डे|अडे|डेली)"), "once daily"),
        (re.compile(r"आफ्टर\s*फूड(?:\s+फूड)?"), "after food"),
        (re.compile(r"बिफोर\s*फूड"), "before food"),
        (re.compile(r"(?:फॉर|फूर)\s*(?:थ्री|तीन|3)\s*डे[सज़ज]?"), "for 3 days"),
        (re.compile(r"(?:फॉर|फूर)\s*(?:फाइव|पांच|पाँच|5)\s*डे[सज़ज]?"), "for 5 days"),
        (re.compile(r"(?:फॉर|फूर)\s*(?:सेवन|सात|7)\s*डे[सज़ज]?"), "for 7 days"),
        (re.compile(r"टेक\s*टैबलेट"), "take tablet"),
        (re.compile(r"खासी"), "खांसी"),
    )
    for pat, repl in phonetic_slips:
        out = pat.sub(repl, out)

    # Spoken vitals / dosage numbers -> digits when followed by clinical units or vitals cues
    out = re.sub(r"\bsix\s*(?:hundred\s*(?:and\s*)?)?fifty\b", "650", out, flags=re.I)
    out = re.sub(r"\bfive\s*hundred\b", "500", out, flags=re.I)
    out = re.sub(r"\bfour\s*hundred\b", "400", out, flags=re.I)
    out = re.sub(r"\btwo\s*(?:hundred\s*(?:and\s*)?)?fifty\b", "250", out, flags=re.I)
    out = re.sub(r"\bone\s+hundred\s+(?:and\s+)?([1-9])\b", r"10\1", out, flags=re.I)
    out = re.sub(r"\b(?:one|1)\s+zero\s+([0-9])\b", r"10\1", out, flags=re.I)
    out = re.sub(r"\bninety[\s-]+nine\s+point\s+([0-9])\b", r"99.\1", out, flags=re.I)
    out = re.sub(r"\bninety[\s-]+eight\s+point\s+([0-9])\b", r"98.\1", out, flags=re.I)
    out = re.sub(r"\b(pan)\s+forty\b", r"\1 40", out, flags=re.I)
    out = re.sub(r"\b(forty|twenty|ten|five)\s+(mg|mcg|ml)\b", lambda m: f"{ {'forty':'40','twenty':'20','ten':'10','five':'5'}[m.group(1).lower()] } {m.group(2)}", out, flags=re.I)
    out = re.sub(
        r"\b(bp|b\.p\.?|blood\s*pressure|pressure)\s*((?:reading|is|was|about|around|of|at|:)?\s*)(\d{2,3})\s+(?:bar|ba+r)\s+(1[5-9]|[4-9]\d|1[0-5]\d)\b",
        lambda m: f"{m.group(1)} {m.group(2)}{m.group(3)}/{ {15:50,16:60,17:70,18:80,19:90}.get(int(m.group(4)), m.group(4)) }",
        out,
        flags=re.I,
    )
    return out


_KNOWN_DISEASES_ICD: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("Acute Viral Pharyngitis", "J02.9", re.compile(r"\b(?:acute\s+)?(?:viral\s+)?(?:pharyngitis|throat\s+infection)\b", re.I)),
    ("Acute Tonsillitis", "J03.9", re.compile(r"\b(?:acute\s+)?tonsillitis\b", re.I)),
    ("Upper Respiratory Tract Infection (URTI)", "J06.9", re.compile(r"\b(?:upper\s+respiratory(?:\s+tract)?\s+infection|urti|uri|common\s+cold)\b", re.I)),
    ("Viral Fever", "B34.9", re.compile(r"\b(?:viral\s+(?:fever|pyrexia|infection|bukhar)|pyrexia)\b", re.I)),
    ("Typhoid Fever", "A01.0", re.compile(r"\b(?:typhoid(?:\s+fever)?|enteric\s+fever)\b", re.I)),
    ("Dengue Fever", "A90", re.compile(r"\bdengue(?:\s+fever)?\b", re.I)),
    ("Malaria", "B54", re.compile(r"\bmalaria\b", re.I)),
    ("Acute Sinusitis", "J01.9", re.compile(r"\b(?:acute\s+)?sinusitis\b", re.I)),
    ("Acute Bronchitis", "J20.9", re.compile(r"\b(?:acute\s+)?bronchitis\b", re.I)),
    ("Bronchial Asthma", "J45.9", re.compile(r"\b(?:bronchial\s+)?asthma\b", re.I)),
    ("Allergic Rhinitis", "J30.9", re.compile(r"\b(?:allergic\s+rhinitis|nasal\s+allergy)\b", re.I)),
    ("Pneumonia", "J18.9", re.compile(r"\bpneumonia\b", re.I)),
    ("Acute Gastritis / Acid Peptic Disease", "K29.7", re.compile(r"\b(?:acute\s+)?(?:gastritis|acid\s+peptic\s+disease|gerd|acid\s+reflux)\b", re.I)),
    ("Acute Gastroenteritis", "A09", re.compile(r"\b(?:acute\s+)?(?:gastroenteritis|food\s+poisoning)\b", re.I)),
    ("Urinary Tract Infection (UTI)", "N39.0", re.compile(r"\b(?:urinary\s+tract\s+infection|uti|urine\s+infection)\b", re.I)),
    ("Essential Hypertension", "I10", re.compile(r"\b(?:hypertension|high\s+(?:blood\s+pressure|bp))\b", re.I)),
    ("Type 2 Diabetes Mellitus", "E11.9", re.compile(r"\b(?:type\s*2\s+diabetes|diabetes(?:\s+mellitus)?|diabetic)\b", re.I)),
    ("Migraine", "G43.9", re.compile(r"\bmigraine\b", re.I)),
    ("Vertigo", "R42", re.compile(r"\bvertigo\b", re.I)),
    ("Conjunctivitis", "H10.9", re.compile(r"\bconjunctivitis\b", re.I)),
    ("Dermatitis / Fungal Skin Infection", "L30.9", re.compile(r"\b(?:dermatitis|eczema|fungal\s+infection|skin\s+infection|urticaria)\b", re.I)),
    ("Low Back Pain / Musculoskeletal Strain", "M54.5", re.compile(r"\b(?:muscle\s+strain|sprain|lumbar\s+strain|arthritis)\b", re.I)),
    ("Hypothyroidism", "E03.9", re.compile(r"\bhypothyroidism\b", re.I)),
    ("Iron Deficiency Anemia", "D50.9", re.compile(r"\banemia\b", re.I)),
    ("Soft Tissue Trauma / Injury", "T14.9", re.compile(r"\b(?:head\s+trauma|blunt\s+trauma|diagnosed\s+with\s+trauma|fracture|laceration|wound\s+infection)\b", re.I)),
)


def _infer_icd_code(diagnosis: Optional[str], text: str = "") -> Optional[str]:
    """Infer matching verified ICD-10 code when diagnosis matches known OPD conditions."""
    hay = f"{diagnosis or ''} {text or ''}".strip()
    if not hay:
        return None
    if diagnosis:
        for _, d_icd, d_pat in _KNOWN_DISEASES_ICD:
            if d_pat.search(diagnosis):
                return d_icd
    for _, d_icd, d_pat in _KNOWN_DISEASES_ICD:
        if d_pat.search(hay):
            return d_icd
    return None


def _is_invalid_diagnosis_candidate(cand: str) -> bool:
    """Reject vitals measurements, numbers-only strings, or conversational noise from Provisional Diagnosis."""
    c = (cand or "").strip().lower()
    if len(c) < 3:
        return True
    if re.search(r"\b(?:bp|blood\s*pressure|pulse|heart\s*rate|temp(?:erature)?|spo2|oxygen|saturation|weight|height|mmhg|bar\s+\d)\b", c):
        return True
    if re.search(r"\b(?:to\s+bring|to\s+know|getting\s+me|big\s+family|from\s+[a-z]+)\b", c):
        return True
    if re.fullmatch(r"[\d\s/.,%-]+", c):
        return True
    return False


def _compose_clinical_notes(
    *,
    clauses: list[str],
    symptoms: list[dict[str, Any]],
    vitals: dict[str, Any],
    diagnosis: Optional[str],
    medications: list[dict[str, Any]],
    investigations: list[str],
    follow_up: Optional[dict[str, Any]],
) -> Optional[str]:
    """Build concise, structured Clinical Notes & Findings free of greetings, small talk, or raw repetition."""
    lines: list[str] = []

    if symptoms:
        sym_strs = []
        for s in symptoms[:8]:
            label = s["description"]
            extras = [x for x in (s.get("severity"), s.get("duration")) if x]
            sym_strs.append(f"{label} ({', '.join(extras)})" if extras else label)
        lines.append("Presenting Complaints: " + ", ".join(sym_strs) + ".")

    v_parts = []
    if vitals.get("blood_pressure"):
        v_parts.append(f"BP {vitals['blood_pressure']} mmHg")
    if vitals.get("pulse"):
        v_parts.append(f"Pulse {vitals['pulse']} bpm")
    if vitals.get("temperature"):
        v_parts.append(f"Temp {vitals['temperature']}°F")
    if vitals.get("spo2"):
        v_parts.append(f"SpO2 {vitals['spo2']}%")
    if vitals.get("blood_sugar"):
        v_parts.append(f"Blood Sugar {vitals['blood_sugar']} mg/dL")
    if v_parts:
        lines.append("Recorded Vitals: " + " | ".join(v_parts) + ".")

    if diagnosis:
        lines.append(f"Assessment / Provisional Diagnosis: {diagnosis}.")

    # Select concise, deduplicated clinical history clauses (never dumping 1h raw noise/intro text)
    hpi_snippets: list[str] = []
    seen_norm: set[str] = set()
    for cl in clauses:
        cleaned_cl = re.sub(r"^(?:doctor|patient|dr|pt)\s*:\s*", "", cl, flags=re.I).strip()
        if not cleaned_cl or (_NOISE_CHITCHAT_RE.search(cleaned_cl) and not _CONCRETE_CLINICAL_FACT_RE.search(cleaned_cl)):
            continue
        if re.search(r"\b(?:temp(?:erature)?\s*(?:is|was|:)?\s*(?:[0-2]?\d|3[0-3])\s*°?\s*f)\b", cleaned_cl, re.I):
            continue
        if _CONCRETE_CLINICAL_FACT_RE.search(cleaned_cl) or re.search(
            r"\b(?:diagnosis|impression|suffering|complains|history|symptom|examination|prescrib|follow\s*up)\b",
            cleaned_cl,
            re.I,
        ):
            norm_k = re.sub(r"\W+", " ", cleaned_cl.lower()).strip()
            if norm_k and norm_k not in seen_norm:
                seen_norm.add(norm_k)
                hpi_snippets.append(cleaned_cl.rstrip("."))
        if len(hpi_snippets) >= 6:
            break

    if hpi_snippets:
        joined_hpi = ". ".join(hpi_snippets) + "."
        if len(joined_hpi) > 1500:
            joined_hpi = joined_hpi[:1480].rsplit(".", 1)[0].strip() + "."
        lines.append(f"Clinical Findings: {joined_hpi}")

    plan_bits: list[str] = []
    if medications:
        med_labels = [
            f"{m['name']}{(' ' + m['dosage']) if m.get('dosage') and m['dosage'] != 'As prescribed' else ''}"
            for m in medications[:6]
        ]
        plan_bits.append("Rx: " + ", ".join(med_labels))
    if investigations:
        plan_bits.append("Investigations: " + ", ".join(investigations[:5]))
    if follow_up and (follow_up.get("duration") or follow_up.get("notes")):
        plan_bits.append(f"Follow-up: {follow_up.get('duration') or follow_up.get('notes')}")
    if plan_bits:
        lines.append("Plan: " + "; ".join(plan_bits) + ".")

    if not lines:
        return None
    return "\n".join(lines)


_PHONETIC_DRUG_CANONICAL: dict[str, str] = {
    "paracemol": "Paracetamol",
    "parasyetomol": "Paracetamol",
    "parasetamol": "Paracetamol",
    "paracitamol": "Paracetamol",
    "parasitamol": "Paracetamol",
    "paracetemol": "Paracetamol",
    "paracetmol": "Paracetamol",
    "para set a mole": "Paracetamol",
    "para set a mol": "Paracetamol",
    "para seem all": "Paracetamol",
    "para sita mall": "Paracetamol",
    "pantaprazole": "Pantoprazole",
    "pantoprazol": "Pantoprazole",
    "pentoprazole": "Pantoprazole",
    "azithromysin": "Azithromycin",
    "azitromicin": "Azithromycin",
    "amoxycillin": "Amoxicillin",
    "amoxisilin": "Amoxicillin",
    "augmentine": "Augmentin",
    "cetrizine": "Cetirizine",
    "setirizine": "Cetirizine",
    "citrizine": "Cetirizine",
    "levocetrizine": "Levocetirizine",
    "montelucast": "Montelukast",
    "ibuprufen": "Ibuprofen",
    "combiflame": "Combiflam",
    "metformine": "Metformin",
    "amlodipin": "Amlodipine",
    "telmisarton": "Telmisartan",
    "ondansetrone": "Ondansetron",
    "domperidon": "Domperidone",
    "cefixim": "Cefixime",
    "ciprofloxasin": "Ciprofloxacin",
    "dollo": "Dolo",
    "dolos": "Dolo",
    "doulo": "Dolo",
    "parasettamol": "Paracetamol",
    "pan 40": "Pantoprazole",
    "pan d": "Pan-D",
}

_MED_STOP_WORDS: set[str] = {
    "the", "a", "an", "of", "from", "this", "that", "for", "with", "after", "before",
    "and", "or", "plus", "at", "in", "on", "by", "to", "as", "per", "each", "every",
    "daily", "once", "twice", "thrice", "only", "patient", "doctor", "prescribe", "prescribed",
    "morning", "afternoon", "evening", "night", "bedtime", "sleep", "food", "meal", "meals",
    "breakfast", "lunch", "dinner", "empty", "stomach", "subah", "shaam", "raat", "khali", "pet", "din",
    "hai", "hain", "tha", "thi", "the", "ko", "se", "ke", "ka", "ki", "aur", "bhi", "nahi",
    "lena", "lene", "khane", "khansi", "khaasi", "khanse", "bukhar", "bhukhar", "bhukhaar",
    "dinme", "dins", "dinse", "und", "undu", "tate", "roge", "rogikku",
    "one", "two", "three", "four", "1", "2", "3", "4", "half", "full",
    "tablet", "tablets", "tab", "capsule", "capsules", "cap", "syrup", "syp", "drop", "drops",
    "take", "give", "start", "continue", "use", "medicine", "medication", "prescription",
}


def parse_transcript_strict(transcript: str) -> dict[str, Any]:
    """
    Deterministically parse a consultation transcript WITHOUT inventing or suggesting
    any medication, dosage, test, or diagnosis not stated in the conversation.

    Filters out non-clinical small talk/noise first so chit-chat never pollutes
    chief complaints, clinical notes/findings, vitals, diet, or care sections.
    """
    raw_text = _normalize_clinical_text_for_parsing((transcript or "").strip())
    clinical_filter = filter_clinical_transcript(raw_text)
    clauses = clinical_filter["clinical_focus_lines"]
    text = clinical_filter["clinical_transcript"].strip()
    lowered = text.lower()

    # 1. Patient details (only if stated)
    name = None
    m_name = re.search(
        r"\b(?:patient(?:'s)?\s+name\s+is|my\s+name\s+is|mera\s+naam)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}|[a-z]+\s+[a-z]+)",
        text,
        re.IGNORECASE,
    )
    if m_name:
        cand = m_name.group(1).strip()
        if cand.lower() not in {"having", "feeling", "doctor", "taking"}:
            name = cand.title()

    age = None
    m_age = re.search(r"\b(?:age\s*(?:is|:)?\s*(\d{1,3})|(\d{1,3})\s*(?:years?\s*old|yrs?\s*old|saal))\b", lowered)
    if m_age:
        raw_age = int(m_age.group(1) or m_age.group(2))
        if 0 <= raw_age <= 120:
            age = raw_age

    gender = None
    if re.search(r"\b(male|man|gentleman|boy)\b", lowered):
        gender = "male"
    elif re.search(r"\b(female|woman|lady|girl)\b", lowered):
        gender = "female"

    weight_kg = None
    m_w = re.search(r"\b(?:weight\s*(?:is|:)?\s*)?(\d{2,3}(?:\.\d+)?)\s*(?:kg|kgs|kilograms?)\b", lowered)
    if m_w:
        w = float(m_w.group(1))
        if 2 < w < 350:
            weight_kg = w

    height_cm = None
    m_h = re.search(r"\b(?:height\s*(?:is|:)?\s*)?(\d{2,3}(?:\.\d+)?)\s*(?:cm|centimeters?)\b", lowered)
    if m_h:
        h = float(m_h.group(1))
        if 40 < h < 260:
            height_cm = h

    blood_group = None
    m_bg = re.search(r"\b(?:blood\s*group\s*(?:is|:)?\s*)(AB|A|B|O)\s*([+-]|positive|negative)\b", text, re.IGNORECASE)
    if m_bg:
        sign = "+" if m_bg.group(2) in {"+", "positive", "Positive"} else "-"
        blood_group = f"{m_bg.group(1).upper()}{sign}"

    allergies: list[str] = []
    for cl in clauses:
        m_all = re.search(r"\ballergic\s+to\s+([a-zA-Z0-9,\s/-]+)", cl, re.IGNORECASE)
        if m_all:
            raw_a = re.split(r",|\band\b", m_all.group(1))
            for item in raw_a:
                s = item.strip(" .")
                if s and s.lower() not in {"nothing", "none"}:
                    allergies.append(s)

    # 2. Vitals (explicit mentions only; handles spoken fillers & Whisper slips like 'BP about 120 bar 18')
    bp = None
    bp_pat_primary = re.compile(
        r"\b(?:bp|b\.p\.?|blood\s*pressure|pressure)\s*(?:reading|is|was|recorded|about|around|approx(?:imately)?|near|roughly|of|at|:|=|-|\s)*"
        r"(\d{2,3})\s*(?:/|over|by|bar|ba+r|upon|per|oblique|slash|-|\s+)\s*(\d{2,3})(?:\s*mm\s*hg)?\b"
    )
    bp_pat_bare = re.compile(r"\b(1[0-9]{2}|[89][0-9])\s*(?:/|bar|ba+r|over)\s*(\d{2,3})\s*(?:mm\s*hg)?\b")
    for m_bp in list(bp_pat_primary.finditer(lowered)) + list(bp_pat_bare.finditer(lowered)):
        sys_val, dia_val = int(m_bp.group(1)), int(m_bp.group(2))
        dia_repair = {15: 50, 16: 60, 17: 70, 18: 80, 19: 90}
        if 80 <= sys_val <= 260 and dia_val in dia_repair:
            dia_val = dia_repair[dia_val]
        if 70 <= sys_val <= 260 and 35 <= dia_val <= 160 and sys_val > dia_val:
            bp = f"{sys_val}/{dia_val}"
            break

    pulse = None
    for m_pulse in re.finditer(
        r"\b(?:pulse(?:\s+rate)?|heart\s*rate|hr)\s*(?:reading|is|was|about|around|approx(?:imately)?|of|at|:|=|-|\s)*(\d{2,3})(?:\s*(?:bpm|beats\s*(?:per|a)\s*min(?:ute)?))?\b",
        lowered,
    ):
        p = int(m_pulse.group(1))
        if 35 <= p <= 230:
            pulse = p
            break

    temp = None
    for m_temp in re.finditer(
        r"(?:\b(?:body\s*)?(?:temp(?:erature)?|fever(?:\s+of)?)\s*(?:reading|is|was|recorded|about|around|approx(?:imately)?|near|of|at|:|=|-|\s)*"
        r"(\d{2,3}(?:\.\d+)?)\s*(?:°\s*([fc])|degrees?\s*(fahrenheit|celsius|centigrade|[fc])?|([fc])\b)?|"
        r"\b(\d{2,3}(?:\.\d+)?)\s*(?:°\s*([fc])|degrees?\s*(fahrenheit|celsius|centigrade|[fc])\b))",
        lowered,
    ):
        raw_t = m_temp.group(1) or m_temp.group(5)
        raw_unit = (
            m_temp.group(2)
            or m_temp.group(3)
            or m_temp.group(4)
            or m_temp.group(6)
            or m_temp.group(7)
            or ""
        ).lower()
        t_val = float(raw_t)
        if (raw_unit.startswith("c") or not raw_unit) and 34.0 <= t_val <= 43.0:
            temp = round(t_val * 9.0 / 5.0 + 32.0, 1)
            break
        if 94.0 <= t_val <= 108.5:
            temp = round(t_val, 1)
            break

    spo2 = None
    for m_spo2 in re.finditer(
        r"\b(?:spo2|o2(?:\s+sat(?:uration)?)?|oxygen(?:\s+saturation|\s+level)?|saturation)\s*(?:is|was|about|around|of|at|:|=|-|\s)*(\d{2,3})\s*%?",
        lowered,
    ):
        s_val = int(m_spo2.group(1))
        if 50 <= s_val <= 100:
            spo2 = s_val
            break

    blood_sugar = None
    for m_sugar in re.finditer(
        r"\b(?:blood\s*sugar|random\s*blood\s*sugar|fasting\s*blood\s*sugar|sugar|glucose|rbs|fbs|ppbs)\s*(?:level|is|was|about|around|of|at|:|=|-|\s)*(\d{2,3}(?:\.\d+)?)(?:\s*mg\s*/?\s*dl)?\b",
        lowered,
    ):
        g_val = float(m_sugar.group(1))
        if 35.0 <= g_val <= 700.0:
            blood_sugar = str(int(g_val)) if g_val.is_integer() else f"{g_val:.1f}"
            break

    # 3. Symptoms & Chief Complaint (strictly from transcript keywords + clauses)
    known_symptoms = [
        ("Fever", r"(?:\b(?:fever|bukhar|bhukhar|bhukhaar|bookhar|bukar|temperature|pyrexia|pani|panim)\b|बुखार|भुकार|भुपार|भुषार|शूकार|तेज\s*बुखार|പനി|പണേയു|பனி|காய்ச்சல்)"),
        ("Cough", r"(?:\b(?:cough|khansi|khaasi|khasi|khancei|khanse|khan\s*si|chuma|chumayem)\b|खांसी|खाँसी|खासी|कानसी|आगानसी|चानसी|ചുമ|ചുമേയു|சுமையும்|இருமல்)"),
        ("Headache", r"(?:\b(?:headache|s[ai]r\s*(?:mein\s*)?dard|head\s*pain|migraine|t[ah]?l[ae]\s*ved[ah]n\w*)\b|(?:सर|सिर)\s*(?:में\s*)?दर्द|തലവേദന)"),
        ("Sore throat", r"(?:\b(?:sore\s*throat|so\s+throat|throat\s*pain|throat\s+irritation|gale\s*(?:mein\s*)?dard|t[oh]?nd[ae]\s*ved[ah]n\w*)\b|गले\s*में\s*(?:दर्द|खराश)|തൊണ്ടവേദന)"),
        ("Cold / Runny nose", r"(?:\b(?:runny\s*nose|cold|zukam|nasal\s*congestion|jaladosham)\b|जुकाम|सर्दी|नाक\s*बहना|ജലദോഷം)"),
        ("Body ache", r"(?:\b(?:body\s*ache|body\s*pain|badan\s*(?:mein\s*)?dard|myalgia|shareera\s*vedana|melu\s*vedana)\b|(?:बदन|शरीर)\s*(?:में\s*)?दर्द|ശരീരവേദന|മേലുവേദന)"),
        ("Abdominal pain", r"(?:\b(?:stomach\s*pain|abdominal\s*pain|pet\s*(?:mein\s*)?dard|vayaru\s*vedana|vayar\s*vedana)\b|पेट\s*(?:में\s*)?दर्द|വയറുവേദന)"),
        ("Acidity / Heartburn", r"(?:\b(?:acidity|heartburn|reflux|gastritis|nenjerichal)\b|एसिडिटी|सीने\s*में\s*जलन|നെഞ്ചെരിച്ചിൽ)"),
        ("Nausea / Vomiting", r"(?:\b(?:nausea|vomit|vomiting|ulti|chardi|okaana)\b|उल्टी|जी\s*मिचलाना|ഛർദ്ദി|ഓക്കാനം)"),
        ("Diarrhea", r"(?:\b(?:loose\s*motion|diarrhea|dast|vayaru\s*ilakkam)\b|दस्त|लूज\s*मोशन|വയറിളക്കം)"),
        ("Dizziness / Vertigo", r"(?:\b(?:dizziness|dizzy|vertigo|chakkar|thalakarakkam)\b|चक्कर|തലകറക്കം)"),
        ("Chest pain", r"(?:\b(?:chest\s*pain|seene\s*mein\s*dard|nenju\s*vedana)\b|सीने\s*में\s*दर्द|നെഞ്ചുവേദന)"),
        ("Breathlessness", r"(?:\b(?:breathless|shortness\s*of\s*breath|saans\s*phoolna|dyspnea|shwasam\s*muttal)\b|सांस\s*(?:फूलना|लेने\s*में\s*दिक्कत)|ശ്വാസമുട്ടൽ)"),
        ("Fatigue / Weakness", r"(?:\b(?:fatigue|weakness|kamzori|tired|ksheenam)\b|कमजोरी|थकान|ക്ഷീണം)"),
        ("Back / Joint pain", r"(?:\b(?:back\s*pain|joint\s*pain|knee\s*pain|mudugu\s*vedana)\b|(?:पीठ|कमर|जोड़ों|घुटने)\s*(?:में\s*)?दर्द|നടുവേദന|സന്ധിവേദന)"),
        ("Skin rash / Itching", r"(?:\b(?:rash|itching|khujli|chorichil)\b|खुजली|दाने|ചൊറിച്ചിൽ)"),
    ]
    found_symptoms: list[dict[str, Any]] = []
    seen_sym = set()
    for sym_label, sym_pat in known_symptoms:
        for cl in clauses:
            cl_l = cl.lower()
            if re.search(sym_pat, cl_l) and sym_label not in seen_sym:
                seen_sym.add(sym_label)
                days = _parse_duration_days(cl_l)
                dur_str = f"{days} days" if days else None
                sev = None
                if re.search(r"\b(severe|high|intense|tez|zyada)\b", cl_l):
                    sev = "severe"
                elif re.search(r"\b(moderate)\b", cl_l):
                    sev = "moderate"
                elif re.search(r"\b(mild|slight|thoda|halka)\b", cl_l):
                    sev = "mild"
                found_symptoms.append(
                    {
                        "description": sym_label,
                        "duration": dur_str,
                        "severity": sev,
                    }
                )
                break

    # Explicitly stated diagnosis & disease entities (never vitals or chit-chat)
    diagnosis = None
    diagnosis_code = None
    m_diag = re.search(
        r"\b(?:(?:provisional|working|final)\s+)?(?:diagnosis|impression|assessment)\s*(?:is|seems\s+to\s+be|:|-)\s*([a-zA-Z0-9\s/-]{3,80})"
        r"|\b(?:diagnosed\s+with|suffering\s+from|case\s+of|consistent\s+with|suggestive\s+of)\s+([a-zA-Z0-9\s/-]{3,80})"
        r"|\b(?:looks\s+like|appears\s+to\s+be)\s+(?:a\s+case\s+of\s+)?([a-zA-Z][a-zA-Z0-9\s/-]{2,70})",
        text,
        re.IGNORECASE,
    )
    if m_diag:
        raw_diag = m_diag.group(1) or m_diag.group(2) or m_diag.group(3) or ""
        cand_diag = re.split(r"[.;,\n]|and\s+i\s+am", raw_diag, maxsplit=1)[0].strip()
        cand_diag = re.sub(r"^(?:a|an|the)\s+", "", cand_diag, flags=re.I).strip()
        if cand_diag and not _is_invalid_diagnosis_candidate(cand_diag):
            diagnosis = cand_diag

    matched_diseases: list[tuple[str, str]] = []
    for d_label, d_icd, d_pat in _KNOWN_DISEASES_ICD:
        if d_pat.search(text):
            matched_diseases.append((d_label, d_icd))
    if diagnosis is None and matched_diseases:
        diagnosis = "; ".join(d[0] for d in matched_diseases[:3])
        diagnosis_code = matched_diseases[0][1]
    elif diagnosis is not None and diagnosis_code is None:
        for _, d_icd, d_pat in _KNOWN_DISEASES_ICD:
            if d_pat.search(diagnosis):
                diagnosis_code = d_icd
                break
        if diagnosis_code is None and matched_diseases:
            diagnosis_code = matched_diseases[0][1]

    if diagnosis is None and found_symptoms:
        top_syms = [s["description"] for s in found_symptoms[:2]]
        diagnosis = f"Clinical Evaluation: {' & '.join(top_syms)}"

    complaint_clauses = [
        cl
        for cl in clauses
        if not re.search(r"^(hello|hi|good\s+(morning|afternoon|evening)|namaste|namaskaram|how\s+are\s+you)\b", cl, re.I)
        and re.search(r"(?:pain|fever|cough|ache|cold|bukhar|pani|chuma|dard|vedana|problem|issue|since|days|divasam|suffering|vomit|chardi|dizzy|breath|weak|ksheenam|sugar|pressure|बुखार|खांसी|जुकाम|दर्द|दस्त|उल्टी|कमजोरी|चक्कर|പനി|ചുമ|തലവേദന|തൊണ്ടവേദന|വയറുവേദന|ക്ഷീണം)", cl, re.I)
    ]
    chief_complaint = None
    if complaint_clauses:
        clean_cc = re.sub(r"^(?:doctor|patient|dr|pt)\s*:\s*", "", complaint_clauses[0], flags=re.I).strip()
        chief_complaint = clean_cc[:220]
    elif found_symptoms:
        chief_complaint = ", ".join(s["description"] for s in found_symptoms[:4])

    # 4. Medications — STRICTLY ONLY explicitly stated doctor prescriptions
    medications: list[dict[str, Any]] = []
    injections: list[dict[str, Any]] = []
    seen_meds: set[str] = set()

    form_map = {
        "tab": "tablet",
        "tablet": "tablet",
        "tablets": "tablet",
        "goli": "tablet",
        "gulika": "tablet",
        "cap": "capsule",
        "capsule": "capsule",
        "capsules": "capsule",
        "syp": "syrup",
        "syrup": "syrup",
        "inj": "injection",
        "injection": "injection",
        "drop": "drops",
        "drops": "drops",
        "cream": "topical",
        "ointment": "topical",
        "gel": "topical",
        "inhaler": "inhaler",
    }

    # Common Indian clinical & generic medication names for clauses where "tablet" word wasn't repeated
    known_drug_names = (
        r"paracetamol|parasyetomol|paracemol|parasetamol|parasettamol|paracitamol|parasitamol|paracetemol|paracetmol|"
        r"para\s+set\s+a\s+mol\w*|para\s+seem\s+all|para\s+sita\s+mall|"
        r"dolo|dollo|doulo|crocin|calpol|azithromycin|azithromysin|azitromicin|azithral|"
        r"amoxicillin|amoxycillin|amoxisilin|augmentin|augmentine|amoxyclav|clavam|moxikind|"
        r"pantoprazole|pantaprazole|pantoprazol|pentoprazole|pan\s*40|pan\s*d|"
        r"omeprazole|omez|rabeprazole|razo|esomeprazole|ranitidine|rantac|gelusil|digene|"
        r"cetirizine|cetrizine|setirizine|citrizine|levocetirizine|levocetrizine|allegra|fexofenadine|"
        r"montair|montelukast|montelucast|monticope|ibuprofen|ibuprufen|combiflam|combiflame|flexon|"
        r"diclofenac|voveran|aceclofenac|zerodol|nimesulide|etoricoxib|"
        r"metformin|metformine|glimepiride|sitagliptin|vildagliptin|"
        r"amlodipine|amlodipin|telmisartan|telmisarton|telma|losartan|atenolol|metoprolol|"
        r"atorvastatin|rosuvastatin|ecospirin|aspirin|clopidogrel|"
        r"ondansetron|ondansetrone|emeset|domperidone|domperidon|eldoper|ors|electral|zincovit|zinc|vitamin|calcium|shelcal|becosules|neurobion|evion|limcee|"
        r"cefixime|cefixim|taxim|cefpodoxime|ciprofloxacin|ciprofloxasin|ofloxacin|levofloxacin|"
        r"metronidazole|doxycycline|prednisolone|salbutamol|asthalin|budesonide|thyroxine|thyronorm|eltroxin|"
        r"ascoril|benadryl|grilinctus|sinarest|ambroxol|"
        r"पैरासिटामोल|पेरासिटामोल|डोलो|एज़िथ्रोमाइसिन|अमोक्सिसिलिन|पैंटोप्राज़ोल|सेटिरिज़िन|मेटफॉर्मिन|आइबुप्रोफेन|कॉम्बिफ्लैम|"
        r"പാരസെറ്റമോൾ|പാരസെട്ടമോള്|ഡോളോ|അസിത്രോമൈസിൻ|അമോക്സിസിലിൻ|പാന്റോപ്രാസോൾ|സെറ്റിരിസിൻ|മെറ്റ്ഫോർമിൻ|"
        r"பாரசெட்டமோல்|டோலோ"
    )

    phonetic_drug_canonical = _PHONETIC_DRUG_CANONICAL

    hindi_drug_canonical = {
        "पैरासिटामोल": "Paracetamol",
        "पेरासिटामोल": "Paracetamol",
        "डोलो": "Dolo",
        "एज़िथ्रोमाइसिन": "Azithromycin",
        "अमोक्सिसिलिन": "Amoxicillin",
        "पैंटोप्राज़ोल": "Pantoprazole",
        "सेटिरिज़िन": "Cetirizine",
        "मेटफॉर्मिन": "Metformin",
        "आइबुप्रोफेन": "Ibuprofen",
        "कॉम्बिफ्लैम": "Combiflam",
        "പാരസെറ്റമോൾ": "Paracetamol",
        "പാരസെട്ടമോള്": "Paracetamol",
        "ഡോളോ": "Dolo",
        "അസിത്രോമൈസിൻ": "Azithromycin",
        "അമോക്സിസിലിൻ": "Amoxicillin",
        "പാന്റോപ്രാസോൾ": "Pantoprazole",
        "സെറ്റിരിസിൻ": "Cetirizine",
        "മെറ്റ്ഫോർമിൻ": "Metformin",
        "பாரசெட்டமோல்": "Paracetamol",
        "டோலோ": "Dolo",
    }

    stop_words = _MED_STOP_WORDS

    med_form_pattern = re.compile(
        r"\b(tablet|tablets|tab\.?|capsule|capsules|cap\.?|syrup|syp\.?|injection|inj\.?|drops?|ointment|cream|gel|inhaler)[,\s\-]+"
        r"(?:of\s+)?([a-zA-Z][a-zA-Z0-9\-]*(?:\s+(?!for\b|once\b|twice\b|thrice\b|at\b|in\b|on\b|of\b|with\b|and\b|or\b|before\b|after\b|daily\b|od\b|bd\b|tds\b|tid\b|qid\b|hs\b|sos\b|every\b|\d+\s*(?:tablet|tablets|tab|cap|capsule|syrup|drop))[a-zA-Z0-9\-]+){0,2})"
        r"(?:\s+(\d+(?:\.\d+)?[,\s]*(?:mg|mcg|g|ml|iu|%))|\s+(\d{2,4})(?!\s*(?:tablet|tablets|tab|cap|capsule|drop|drops)))?"
        r"(?=[,\s]+(?:\d+\s*(?:tablet|tablets|tab|cap|capsule|syrup)|for|once|twice|thrice|one|two|three|four|daily|bd|od|tds|tid|qid|hs|sos|at|in|on|and|plus|with|as|because|then|before|after|empty|\d+\s*(?:times|bar|baar|din)|khan[ei]|\d-\d-\d|morning|night|evening|subah|shaam|raat)|$|[,.।])",
        re.IGNORECASE,
    )

    # Pre-form pattern: "<Drug> [optional dose] [optional qty] tablet/capsule/syrup ..." (e.g. "Allegra 120 mg 1 tablet at night")
    pre_form_pattern = re.compile(
        r"\b([a-zA-Z][a-zA-Z0-9\-]{2,})"
        r"(?:\s+(\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%))|\s+(\d{2,4})(?!\s*(?:tablet|tablets|tab|cap|capsule|drop|drops)))?"
        r"(?:\s+\d{1,2})?\s+"
        r"(tablet|tablets|tab\.?|capsule|capsules|cap\.?|syrup|syp\.?|drops?|inhaler)\b",
        re.IGNORECASE,
    )

    named_drug_pattern = re.compile(
        rf"({known_drug_names})(?:\s*[-]?\s*(\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|एमजी|मिग्रा)|\d{{2,4}}(?!\s*(?:tablet|tablets|tab|cap|capsule|drop|drops))))?",
        re.IGNORECASE,
    )

    def _clean_form_candidate(raw_name: str, explicit_dose: str) -> tuple[str, str]:
        tokens = [
            tok for tok in re.split(r"\s+", (raw_name or "").strip(" ,.-"))
            if tok and tok.lower() not in stop_words
        ]
        if not tokens:
            return "", ""
        med_name = " ".join(tokens)
        med_name = phonetic_drug_canonical.get(med_name.lower(), med_name)
        raw_dose = (explicit_dose or "").strip()
        if not raw_dose:
            m_tail_dose = re.match(r"^(.*?)\s+(\d+(?:\.\d+)?\s*(?:mg|mcg|ml|g|iu|%)|\d{2,4})$", med_name, re.I)
            if m_tail_dose:
                med_name = m_tail_dose.group(1).strip()
                raw_dose = m_tail_dose.group(2).strip()
        if raw_dose:
            raw_dose = re.sub(r"\s*,\s*", " ", raw_dose).strip()
            if raw_dose.isdigit() and int(raw_dose) >= 5:
                raw_dose = f"{raw_dose}mg"
            elif raw_dose.isdigit():
                raw_dose = ""
        if med_name.lower() in stop_words or med_name.isdigit() or len(med_name) < 2:
            return "", ""
        return med_name, raw_dose

    for cl in clauses:
        cl_lower = cl.lower()
        clause_matched_names: set[str] = set()
        raw_form_matches = list(med_form_pattern.finditer(cl))
        raw_pre_matches = list(pre_form_pattern.finditer(cl))
        raw_named_matches = list(named_drug_pattern.finditer(cl))

        is_allergy_or_stop = bool(
            re.search(r"\b(?:allergic|allergy|avoid|stop(?:ped)?|reaction|side\s*effect)\b", cl_lower)
        )
        has_prescribe_verb = bool(
            re.search(
                r"(?:\b(?:take|prescrib|start|give|advise|use|khana|lena|lein|lijiye|kazhikkuka|kudikkuka|edukkuka)\b|"
                r"टैबलेट|गोली|कैप्सूल|सिरप|दवा|लें|खाएं|पीएं|लीजिए|ഗുളിക|ഗുളീക|കഴിക്കുക|കത്യുക്കുക്|കുടിക്കുക|എടുക്കുക|குளிக|மாத்திரை)",
                cl_lower,
            )
        )
        freq_label_cl, times_cl, timing_cl = _parse_frequency_and_times(cl_lower)
        rel_food_cl = _parse_relation_to_food(cl_lower)
        dur_cl = _parse_duration_days(cl_lower)
        has_regimen = bool(times_cl or dur_cl or rel_food_cl)

        # Collect ONLY valid, non-stop-word drug candidates before computing slot boundaries
        # Candidate tuple: (start, end, source_rank, med_name, raw_dose, med_type)
        # source_rank: 0=form_prefixed, 1=pre_form, 2=named_known
        candidates: list[tuple[int, int, int, str, str, str]] = []

        for m in raw_form_matches:
            raw_form = m.group(1).lower().rstrip(".")
            med_name, raw_dose = _clean_form_candidate(m.group(2) or "", (m.group(3) or m.group(4) or ""))
            if med_name:
                candidates.append((m.start(), m.end(), 0, med_name, raw_dose, form_map.get(raw_form, "tablet")))

        for m_pre in raw_pre_matches:
            raw_cand = (m_pre.group(1) or "").strip(" ,.-")
            raw_form = m_pre.group(4).lower().rstrip(".")
            med_name, raw_dose = _clean_form_candidate(raw_cand, (m_pre.group(2) or m_pre.group(3) or ""))
            if med_name:
                candidates.append((m_pre.start(), m_pre.end(), 1, med_name, raw_dose, form_map.get(raw_form, "tablet")))

        if not is_allergy_or_stop and (has_prescribe_verb or has_regimen or bool(candidates)):
            for m2 in raw_named_matches:
                raw_matched_name = (m2.group(1) or "").strip()
                med_name = hindi_drug_canonical.get(
                    raw_matched_name,
                    phonetic_drug_canonical.get(raw_matched_name.lower(), raw_matched_name),
                )
                raw_dose = re.sub(r"\s*,\s*", " ", (m2.group(2) or "")).strip().replace("एमजी", "mg").replace("मिग्रा", "mg")
                if raw_dose and raw_dose.isdigit():
                    raw_dose = f"{raw_dose}mg" if int(raw_dose) >= 5 else ""
                if not candidates and not has_prescribe_verb and not raw_dose and not (times_cl and dur_cl):
                    continue
                candidates.append((m2.start(), m2.end(), 2, med_name, raw_dose, "syrup" if ("syrup" in cl_lower or "सिरप" in cl_lower) else "tablet"))

        # Deduplicate overlapping/same-drug candidates cleanly so bogus/duplicate slots never truncate timing
        chosen: list[tuple[int, int, int, str, str, str]] = []
        chosen_spans: list[tuple[int, int]] = []
        seen_names_cl: set[str] = set()
        for cand in sorted(candidates, key=lambda x: (x[2], x[0], -(x[1] - x[0]))):
            c_start, c_end, _, c_name, c_dose, _ = cand
            c_key = c_name.lower()
            if c_key in seen_names_cl:
                continue
            if any(s <= c_start < e or c_start <= s < c_end for s, e in chosen_spans):
                continue
            seen_names_cl.add(c_key)
            chosen.append(cand)
            chosen_spans.append((c_start, c_end))

        slot_starts = sorted(c[0] for c in chosen)
        is_multi_drug_clause = len(slot_starts) >= 2

        def _regimen_slice(start_pos: int, match_end: int) -> str:
            """Isolate per-drug span whenever 2+ real medications share one sentence."""
            if not is_multi_drug_clause:
                return cl_lower
            later = [p for p in slot_starts if p >= match_end]
            end_pos = min(later) if later else len(cl_lower)
            return cl_lower[start_pos:end_pos]

        for c_start, c_end, _, med_name, raw_dose, med_type in sorted(chosen, key=lambda x: x[0]):
            ctx_slice = _regimen_slice(c_start, c_end)
            freq_label, times_per_day, timing = _parse_frequency_and_times(ctx_slice)
            rel_food = _parse_relation_to_food(ctx_slice)
            dur_days = _parse_duration_days(ctx_slice)

            dose_norm = re.sub(r"\s+", "", raw_dose.lower())
            key = f"{med_name.lower()}|{dose_norm}"
            if key in seen_meds or med_name.lower() in clause_matched_names:
                continue
            seen_meds.add(key)
            clause_matched_names.add(med_name.lower())

            if med_type == "injection":
                route = "IV" if "iv" in ctx_slice else ("SC" if "sc" in ctx_slice else "IM")
                injections.append(
                    {
                        "name": med_name.title(),
                        "dosage": raw_dose or "As directed",
                        "frequency": freq_label or "As directed",
                        "route": route,
                        "duration": f"{dur_days} days" if dur_days else None,
                    }
                )
            else:
                medications.append(
                    {
                        "name": med_name.title() if med_name.isascii() and med_name.islower() else med_name,
                        "type": med_type,
                        "dosage": raw_dose or "As prescribed",
                        "frequency": freq_label or "As prescribed",
                        "times_per_day": times_per_day,
                        "timing": timing,
                        "relation_to_food": rel_food,
                        "duration_days": dur_days,
                        "special_instructions": None,
                    }
                )

    # 5. Investigations (ONLY explicitly stated tests)
    investigations: list[str] = []
    known_tests = [
        ("Complete Blood Count (CBC)", r"\b(cbc|complete\s*blood\s*count|blood\s*test)\b"),
        ("Chest X-Ray", r"\b(chest\s*x[-\s]?ray|x[-\s]?ray)\b"),
        ("CRP (C-Reactive Protein)", r"\b(crp)\b"),
        ("Dengue NS1 / Profile", r"\b(dengue)\b"),
        ("Widal / Typhoid Test", r"\b(widal|typhoid)\b"),
        ("HbA1c", r"\b(hba1c)\b"),
        ("Fasting / Random Blood Sugar", r"\b(fbs|rbs|blood\s*sugar\s*test|glucose)\b"),
        ("Liver Function Test (LFT)", r"\b(lft|liver\s*function)\b"),
        ("Kidney Function Test (KFT)", r"\b(kft|rft|kidney\s*function)\b"),
        ("Lipid Profile", r"\b(lipid\s*profile|cholesterol\s*test)\b"),
        ("Thyroid Profile (TSH)", r"\b(thyroid|tsh)\b"),
        ("ECG", r"\b(ecg|electrocardiogram)\b"),
        ("Ultrasound (USG)", r"\b(ultrasound|usg|sonography)\b"),
        ("Urine Routine", r"\b(urine\s*(?:test|routine|culture))\b"),
    ]
    for label, pat in known_tests:
        if re.search(pat, lowered):
            investigations.append(label)

    # 6. Follow-up (ONLY if mentioned)
    follow_up = None
    for cl in clauses:
        cl_l = cl.lower()
        if re.search(r"\b(follow\s*up|review|come\s*back|next\s*visit|revisit|phir\s*(?:aana|dikha)|veendum\s*varuka)\b|വീണ്ടും\s*വര|തിരികെ\s*വര", cl_l):
            days = _parse_duration_days(cl_l)
            follow_up = {
                "duration": f"{days} days" if days else None,
                "date": None,
                "notes": cl,
            }
            break

    # 7. Diet & Care (ONLY explicitly spoken clauses)
    foods_to_avoid: list[str] = []
    hydration_advice: Optional[str] = None
    diet_notes_list: list[str] = []
    lifestyle: list[str] = []
    warning_signs: list[str] = []

    for cl in clauses:
        cl_l = cl.lower()
        if re.search(r"(?:\b(?:avoid|don't\s*eat|no\s+(?:oily|spicy|fried|cold|junk|sugar|salt)|mat\s*khana|ozhivakkuka)\b|तला\s*हुआ|ठंडा|बचें|मत\s*खाएं|परहेज|ഒഴിവാക്ക)", cl_l):
            foods_to_avoid.append(cl)
        elif re.search(r"\b(diet|light\s*food|khichdi|soup|fruits?|vegetables?|kanji)\b|हल्का\s*भोजन|खिचड़ी|കഞ്ഞി|ലഘു\s*ഭക്ഷണം", cl_l):
            diet_notes_list.append(cl)
        if re.search(r"(?:\b(?:water|fluids?|ors|hydrate|hydration|paani|vellam|chooduvellam)\b|गर्म\s*पानी|खूब\s*पानी|तरल|വെള്ളം|ചൂടുവെള്ളം|തിളപ്പിച്ചാറിയ)", cl_l):
            hydration_advice = cl if not hydration_advice else f"{hydration_advice}; {cl}"
        if re.search(r"(?:\b(?:rest|sleep|steam|gargle|bed\s*rest|aaram|vishramam)\b|आराम|भाप|गरारे|വിശ്രമം|ആവി)", cl_l):
            lifestyle.append(cl)
        if re.search(r"\b(if\s+fever\s+(?:rises|persists|high)|emergency|hospital|worse|shortness\s*of\s*breath|warning)\b|सांस\s*फूले|तेज\s*बुखार\s*रहे|ശ്വാസമുട്ടൽ|ആശുപത്രി", cl_l):
            warning_signs.append(cl)

    vitals_dict = {
        "weight_kg": weight_kg,
        "height_cm": height_cm,
        "bmi": None,
        "blood_pressure": bp,
        "pulse": pulse,
        "temperature": temp,
        "spo2": spo2,
        "blood_sugar": blood_sugar,
    }
    structured_notes = _compose_clinical_notes(
        clauses=clauses,
        symptoms=found_symptoms,
        vitals=vitals_dict,
        diagnosis=diagnosis,
        medications=medications,
        investigations=investigations,
        follow_up=follow_up,
    )

    return {
        "clinical_filter": {
            "raw_clause_count": clinical_filter["raw_clause_count"],
            "kept_clause_count": clinical_filter["kept_clause_count"],
            "filtered_count": clinical_filter["filtered_count"],
            "filtered_noise_lines": clinical_filter["filtered_noise_lines"],
            "clinical_focus_lines": clinical_filter["clinical_focus_lines"],
        },
        "patient_details": {
            "name": name,
            "age": age,
            "gender": gender,
            "blood_group": blood_group,
            "weight_kg": weight_kg,
            "height_cm": height_cm,
            "contact_number": None,
            "allergies": allergies or None,
            "emergency_contact": None,
        },
        "vitals": vitals_dict,
        "symptoms": {
            "chief_complaint": chief_complaint,
            "symptoms": found_symptoms or None,
            "history_of_present_illness": structured_notes,
            "diagnosis": diagnosis,
            "diagnosis_code": diagnosis_code,
        },
        "prescription": {
            "medications": medications,
            "injections": injections or None,
            "investigations": investigations or None,
            "follow_up": follow_up,
        },
        "diet_plan": {
            "breakfast": {"items": diet_notes_list[:2], "timing": None, "portion_guidance": None} if diet_notes_list else None,
            "lunch": None,
            "dinner": None,
            "snacks": None,
            "foods_to_avoid": foods_to_avoid or None,
            "hydration_advice": hydration_advice,
            "dietary_restrictions": foods_to_avoid or None,
        },
        "care_instructions": {
            "lifestyle_recommendations": lifestyle or None,
            "exercise_plan": None,
            "sleep_recommendations": None,
            "stress_management": None,
            "warning_signs": warning_signs or None,
            "when_to_seek_help": warning_signs or None,
            "additional_notes": None,
        },
    }


FULL_CLINICAL_BUNDLE_PROMPT = """Extract ALL explicitly stated clinical information from this doctor-patient consultation transcript into ONE strict JSON object.
CRITICAL CLINICAL SAFETY & FILTERING RULES:
1. IGNORE ALL non-clinical banter (greetings, introductions like "this is...", "I am from...", weather, traffic, family talk, "hope you are getting me", mic checks, "ok/theek hai/shari"). Do NOT put chatter into chief_complaint, diagnosis, clinical notes, diet, or care instructions.
2. NEVER invent, recommend, assume, or add any medication, dosage, test, or diagnosis NOT explicitly spoken by the doctor or patient.
3. For prescription.medications[]:
   - `name` MUST contain ONLY the clean drug/brand name (e.g., "Paracetamol", "Dolo", "Allegra", "Monticope"). Normalize phonetic STT typos like "parasyetomol"/"paracemol" -> "Paracetamol", "dollo" -> "Dolo". NEVER put prepositions, quantities, or timing words ("At", "Of", "Morning", "Night", "1 tablet") in `name`.
   - `type`: one of "tablet", "capsule", "syrup", "injection", "topical", "drops", "inhaler", "other".
   - `dosage`: exact strength like "500mg", "650mg", "120mg", "5ml", or "As prescribed".
   - `frequency`: human readable (e.g., "twice daily (BD)", "once daily at night (HS)").
   - `times_per_day`: integer 1..6.
   - `timing`: specific time slots like "morning", "afternoon", "evening", "night", "morning, night".
   - `relation_to_food`: one of "before", "after", "with", "empty_stomach", "any", or null.
   - `duration_days`: integer days or null.
4. For vitals: normalize spoken BP slips like "BP about 120 bar 18" -> "120/80"; convert Celsius (34-43) to Fahrenheit; IGNORE impossible readings like 32°F; return null if unmentioned.
5. For symptoms: provide concise `chief_complaint`, factual `symptoms` array, crisp factual `history_of_present_illness` (clinical facts ONLY), and explicit working `diagnosis` + `diagnosis_code` (ICD-10 if applicable; NEVER put BP/vitals in diagnosis).

Return JSON matching this exact structure (use null or [] when unmentioned):
{{
  "patient_details": {{"name": null, "age": null, "gender": null, "blood_group": null, "weight_kg": null, "height_cm": null, "contact_number": null, "allergies": null, "emergency_contact": null}},
  "vitals": {{"weight_kg": null, "height_cm": null, "bmi": null, "blood_pressure": null, "pulse": null, "temperature": null, "spo2": null, "blood_sugar": null}},
  "symptoms": {{"chief_complaint": null, "symptoms": [], "history_of_present_illness": null, "diagnosis": null, "diagnosis_code": null}},
  "prescription": {{"medications": [], "injections": null, "investigations": null, "follow_up": null}},
  "diet_plan": {{"breakfast": null, "lunch": null, "dinner": null, "snacks": null, "foods_to_avoid": null, "hydration_advice": null, "dietary_restrictions": null}},
  "care_instructions": {{"lifestyle_recommendations": null, "exercise_plan": null, "sleep_recommendations": null, "stress_management": null, "warning_signs": null, "when_to_seek_help": null, "additional_notes": null}}
}}

Clinical Conversation ({chunk_label}):
{transcript}"""


_OLLAMA_CACHE: tuple[float, bool, Optional[str]] = (0.0, False, None)
_UNAVAILABLE_GROQ_MODELS: set[str] = set()
_UNAVAILABLE_GROQ_KEYS: set[str] = set()
_UNAVAILABLE_GEMINI_MODELS: set[str] = set()
_UNAVAILABLE_GEMINI_KEYS: set[str] = set()
_PREFERRED_OLLAMA_MODELS: tuple[str, ...] = (
    "qwen2.5:14b",
    "qwen2.5:7b",
    "llama3.1:8b",
    "llama3.2:3b",
    "gemma2:9b",
    "mistral:7b",
    "mistral",
)
_DEFAULT_GEMINI_MODEL_CHAIN: tuple[str, ...] = (
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-1.5-flash",
)
_DEFAULT_GROQ_MODEL_CHAIN: tuple[str, ...] = (
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
)


def _resolve_active_groq_model() -> str:
    """Return the preferred configured Groq model that has not 404'd on this key."""
    configured = (getattr(settings, "GROQ_MODEL", None) or "").strip()
    for cand in ([configured] if configured else []) + list(_DEFAULT_GROQ_MODEL_CHAIN):
        if cand and cand not in _UNAVAILABLE_GROQ_MODELS:
            return cand
    return configured or _DEFAULT_GROQ_MODEL_CHAIN[0]


def _chunk_clinical_clauses(clauses: list[str], max_chars: int = 5800) -> list[str]:
    """Partition filtered clinical clauses on sentence boundaries for 1h+ token-budgeted LLM calls."""
    if not clauses:
        return []
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for cl in clauses:
        cl_clean = (cl or "").strip()
        if not cl_clean:
            continue
        if len(cl_clean) > max_chars:
            if cur:
                chunks.append(". ".join(cur))
                cur = []
                cur_len = 0
            for start in range(0, len(cl_clean), max_chars):
                chunks.append(cl_clean[start : start + max_chars].strip())
            continue
        add_len = len(cl_clean) + (2 if cur else 0)
        if cur and cur_len + add_len > max_chars:
            chunks.append(". ".join(cur))
            cur = [cl_clean]
            cur_len = len(cl_clean)
        else:
            cur.append(cl_clean)
            cur_len += add_len
    if cur:
        chunks.append(". ".join(cur))
    return chunks


def _sanitize_llm_vitals(raw_vitals: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Validate & normalize LLM-extracted vitals with strict physiological safety bounds."""
    out: dict[str, Any] = {
        "weight_kg": None,
        "height_cm": None,
        "bmi": None,
        "blood_pressure": None,
        "pulse": None,
        "temperature": None,
        "spo2": None,
        "blood_sugar": None,
    }
    if not isinstance(raw_vitals, dict):
        return out

    dia_repair = {15: 50, 16: 60, 17: 70, 18: 80, 19: 90}
    raw_bp = raw_vitals.get("blood_pressure")
    if raw_bp is not None:
        m_bp = re.search(r"(\d{2,3})\s*(?:/|bar|ba+r|over|by|upon)\s*(\d{2,3})", str(raw_bp), re.I)
        if m_bp:
            sys_v, dia_v = int(m_bp.group(1)), int(m_bp.group(2))
            if 80 <= sys_v <= 260 and dia_v in dia_repair:
                dia_v = dia_repair[dia_v]
            if 70 <= sys_v <= 260 and 35 <= dia_v <= 160 and sys_v > dia_v:
                out["blood_pressure"] = f"{sys_v}/{dia_v}"

    raw_temp = raw_vitals.get("temperature")
    if raw_temp is not None:
        m_t = re.search(r"(\d{2,3}(?:\.\d+)?)\s*(c|f|celsius|fahrenheit)?", str(raw_temp), re.I)
        if m_t:
            t_v = float(m_t.group(1))
            unit = (m_t.group(2) or "").lower()
            if (unit.startswith("c") or not unit) and 34.0 <= t_v <= 43.0:
                out["temperature"] = round(t_v * 9.0 / 5.0 + 32.0, 1)
            elif 94.0 <= t_v <= 108.5:
                out["temperature"] = round(t_v, 1)

    for key, lo, hi, cast in (
        ("pulse", 35, 230, int),
        ("spo2", 50, 100, int),
        ("weight_kg", 2.0, 350.0, float),
        ("height_cm", 40.0, 260.0, float),
    ):
        val = raw_vitals.get(key)
        if val is not None:
            m_n = re.search(r"(\d+(?:\.\d+)?)", str(val))
            if m_n:
                num = cast(float(m_n.group(1)))
                if lo <= num <= hi:
                    out[key] = round(num, 1) if cast is float else num

    raw_sugar = raw_vitals.get("blood_sugar")
    if raw_sugar is not None:
        m_s = re.search(r"(\d{2,3}(?:\.\d+)?)", str(raw_sugar))
        if m_s:
            sg = float(m_s.group(1))
            if 35.0 <= sg <= 700.0:
                out["blood_sugar"] = str(int(sg)) if sg.is_integer() else f"{sg:.1f}"

    return out


def _sanitize_llm_patient_details(raw_pd: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Validate & coerce LLM-extracted patient demographics cleanly."""
    out: dict[str, Any] = {
        "name": None,
        "age": None,
        "gender": None,
        "blood_group": None,
        "weight_kg": None,
        "height_cm": None,
        "contact_number": None,
        "allergies": None,
        "emergency_contact": None,
    }
    if not isinstance(raw_pd, dict):
        return out

    if raw_pd.get("name") and isinstance(raw_pd["name"], str):
        nm = raw_pd["name"].strip()
        if nm and nm.lower() not in {"null", "none", "unknown", "patient", "not mentioned"}:
            out["name"] = nm[:100]

    if raw_pd.get("age") is not None:
        m_a = re.search(r"\d{1,3}", str(raw_pd["age"]))
        if m_a and 0 <= int(m_a.group()) <= 150:
            out["age"] = int(m_a.group())

    if raw_pd.get("gender"):
        g = str(raw_pd["gender"]).strip().lower()
        if g in {"male", "m", "man", "boy"}:
            out["gender"] = "male"
        elif g in {"female", "f", "woman", "girl"}:
            out["gender"] = "female"
        elif g == "other":
            out["gender"] = "other"

    if raw_pd.get("blood_group"):
        bg = str(raw_pd["blood_group"]).strip().upper().replace("POSITIVE", "+").replace("NEGATIVE", "-").replace(" ", "")
        if re.fullmatch(r"(A|B|AB|O)[+-]", bg):
            out["blood_group"] = bg

    for k, lo, hi in (("weight_kg", 2.0, 350.0), ("height_cm", 40.0, 260.0)):
        if raw_pd.get(k) is not None:
            m_n = re.search(r"\d+(?:\.\d+)?", str(raw_pd[k]))
            if m_n and lo <= float(m_n.group()) <= hi:
                out[k] = round(float(m_n.group()), 1)

    clean_all = [
        a for a in _ensure_str_list(raw_pd.get("allergies"))
        if a.lower() not in {"no allergies", "nkda"}
    ]
    if clean_all:
        out["allergies"] = clean_all

    if raw_pd.get("contact_number") and isinstance(raw_pd["contact_number"], str):
        cn = raw_pd["contact_number"].strip()
        if cn and cn.lower() not in {"none", "null", "n/a"}:
            out["contact_number"] = cn[:30]

    return out


def _sanitize_llm_medications(raw_meds: Any) -> list[dict[str, Any]]:
    """Coerce Groq synonym fields, strip stopword artifacts ('At', 'Night'), and align schedule slots."""
    if not isinstance(raw_meds, list):
        return []
    valid_types = {"tablet", "capsule", "syrup", "injection", "topical", "drops", "inhaler", "other"}
    type_aliases = {
        "tab": "tablet", "tablets": "tablet", "goli": "tablet", "gulika": "tablet",
        "cap": "capsule", "capsules": "capsule", "syp": "syrup", "inj": "injection",
        "drop": "drops", "cream": "topical", "ointment": "topical", "gel": "topical",
    }
    cleaned: list[dict[str, Any]] = []
    for item in raw_meds:
        if not isinstance(item, dict):
            continue
        raw_name = str(item.get("name") or item.get("drug") or item.get("medication") or "").strip(" ,.-")
        if not raw_name:
            continue
        raw_name = re.sub(r"^(?:tab(?:let)?s?|cap(?:sule)?s?|syp|syrup|inj(?:ection)?|drop(?:s)?)\.?\s+", "", raw_name, flags=re.I)
        tokens = [t for t in re.split(r"\s+", raw_name) if t and t.lower() not in _MED_STOP_WORDS]
        if not tokens:
            continue
        name = " ".join(tokens)
        name = _PHONETIC_DRUG_CANONICAL.get(name.lower(), name)
        if name.lower() in _MED_STOP_WORDS or name.isdigit() or len(name) < 2:
            continue

        raw_type = str(item.get("type") or item.get("form") or item.get("dosage_form") or "tablet").strip().lower()
        med_type = type_aliases.get(raw_type, raw_type)
        if med_type not in valid_types:
            med_type = "tablet"

        dosage = str(item.get("dosage") or item.get("dose") or item.get("strength") or "").strip()
        if not dosage or dosage.lower() in {"null", "none", "n/a"}:
            dosage = "As prescribed"

        freq = str(item.get("frequency") or item.get("freq") or "").strip()
        timing = str(item.get("timing") or "").strip() or None
        instr = str(item.get("special_instructions") or item.get("instructions") or item.get("notes") or "").strip() or None

        combo = f"{freq} {timing or ''} {instr or ''}".lower()
        inferred_freq, inferred_tpd, inferred_timing = _parse_frequency_and_times(combo)
        if not freq or freq.lower() in {"null", "none"}:
            freq = inferred_freq or "As prescribed"
        if not timing and inferred_timing:
            timing = inferred_timing

        tpd_val = item.get("times_per_day")
        times_per_day: Optional[int] = None
        if isinstance(tpd_val, (int, float)) and 1 <= int(tpd_val) <= 12:
            times_per_day = int(tpd_val)
        elif inferred_tpd:
            times_per_day = inferred_tpd

        raw_rel = str(item.get("relation_to_food") or "").strip().lower().replace(" ", "_")
        if raw_rel in {"before", "after", "with", "empty_stomach", "any"}:
            rel_food = raw_rel
        else:
            rel_food = _parse_relation_to_food(combo or str(item.get("relation_to_food") or "").lower())

        dur_days: Optional[int] = None
        raw_dur = item.get("duration_days") if item.get("duration_days") is not None else item.get("duration")
        if raw_dur is not None:
            if isinstance(raw_dur, (int, float)) and 1 <= int(raw_dur) <= 365:
                dur_days = int(raw_dur)
            else:
                dur_days = _parse_duration_days(str(raw_dur).lower())

        cleaned.append(
            {
                "name": name.title() if name.isascii() and name.islower() else name,
                "type": med_type,
                "dosage": dosage,
                "frequency": freq,
                "times_per_day": times_per_day,
                "timing": timing,
                "relation_to_food": rel_food,
                "duration_days": dur_days,
                "special_instructions": instr,
                "instructions_hindi": item.get("instructions_hindi"),
            }
        )
    return cleaned


def _ensure_str_list(val: Any) -> list[str]:
    """Coerce a list or comma/semicolon-separated string into clean non-empty strings without iterating chars."""
    if not val:
        return []
    if isinstance(val, str):
        items = [x.strip(" .") for x in re.split(r"[,;\n]+", val)]
    elif isinstance(val, list):
        items = [str(x).strip(" .") for x in val]
    else:
        return []
    skip = {"none", "null", "nil", "n/a", "unknown", "not mentioned", "none stated"}
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        low = it.lower()
        if it and len(it) > 1 and low not in skip and low not in seen:
            seen.add(low)
            out.append(it)
    return out


def _clean_llm_hpi_text(hpi: Optional[str]) -> list[str]:
    """Strip conversational intros/filler sentences out of LLM HPI text."""
    if not hpi or not isinstance(hpi, str):
        return []
    out: list[str] = []
    for cl in _split_clauses(_normalize_latin_diacritics(hpi)):
        if _NOISE_CHITCHAT_RE.search(cl) and not _CONCRETE_CLINICAL_FACT_RE.search(cl):
            continue
        if re.match(r"^(?:this\s+is\s+(?:dr\.?|doctor)|i\s+am\s+(?:dr\.?|from)|no\s+clinical\s+(?:info|details))", cl, re.I):
            continue
        if len(cl.strip()) >= 4:
            out.append(_normalize_clinical_text_for_parsing(cl.strip().rstrip(".")))
    return out


def _merge_and_sanitize_clinical_bundles(
    chunk_bundles: list[dict[str, Any]],
    filtered_clinical_text: str,
    filter_info: dict[str, Any],
) -> dict[str, Any]:
    """Merge multi-chunk LLM extractions cleanly and cross-check with strict deterministic safety rules."""
    det = parse_transcript_strict(filtered_clinical_text)
    clauses = list(filter_info.get("clinical_focus_lines") or det["clinical_filter"]["clinical_focus_lines"] or [])

    merged_pd = dict(det["patient_details"])
    merged_allergies: list[str] = list(det["patient_details"].get("allergies") or [])

    merged_vitals = dict(det["vitals"])

    sym_map: dict[str, dict[str, Any]] = {}
    for s in det["symptoms"].get("symptoms") or []:
        if isinstance(s, dict) and s.get("description"):
            sym_map[s["description"].lower()] = dict(s)

    chief_complaint: Optional[str] = None
    diagnosis: Optional[str] = None
    diagnosis_code: Optional[str] = None
    llm_hpi_clauses: list[str] = []

    meds_by_key: dict[str, dict[str, Any]] = {}
    inj_by_key: dict[str, dict[str, Any]] = {}
    investigations: list[str] = list(det["prescription"].get("investigations") or [])
    follow_up: Optional[dict[str, Any]] = det["prescription"].get("follow_up")

    foods_to_avoid: list[str] = list(det["diet_plan"].get("foods_to_avoid") or [])
    hydration_parts: list[str] = [det["diet_plan"]["hydration_advice"]] if det["diet_plan"].get("hydration_advice") else []
    diet_notes: list[str] = []
    if det["diet_plan"].get("breakfast") and det["diet_plan"]["breakfast"].get("items"):
        diet_notes.extend(det["diet_plan"]["breakfast"]["items"])

    lifestyle: list[str] = list(det["care_instructions"].get("lifestyle_recommendations") or [])
    warning_signs: list[str] = list(det["care_instructions"].get("warning_signs") or [])
    additional_notes: list[str] = []

    for bundle in chunk_bundles:
        if not isinstance(bundle, dict):
            continue

        # 1. Patient details
        pd_clean = _sanitize_llm_patient_details(bundle.get("patient_details"))
        for k in ("name", "age", "gender", "blood_group", "weight_kg", "height_cm", "contact_number"):
            if pd_clean.get(k) is not None:
                merged_pd[k] = pd_clean[k]
        for al in pd_clean.get("allergies") or []:
            if al.lower() not in {x.lower() for x in merged_allergies}:
                merged_allergies.append(al)

        # 2. Vitals (strictly validated; deterministic backfill fills any gaps)
        v_clean = _sanitize_llm_vitals(bundle.get("vitals"))
        for vk in ("weight_kg", "height_cm", "blood_pressure", "pulse", "temperature", "spo2", "blood_sugar"):
            if v_clean.get(vk) is not None:
                merged_vitals[vk] = v_clean[vk]

        # 3. Symptoms & diagnosis
        raw_sym = bundle.get("symptoms") or {}
        if isinstance(raw_sym, dict):
            cc = raw_sym.get("chief_complaint")
            if isinstance(cc, str) and cc.strip() and not _NOISE_CHITCHAT_RE.search(cc):
                if cc.strip().lower() not in {"none", "null", "n/a", "not mentioned"}:
                    if not chief_complaint:
                        chief_complaint = cc.strip()[:220]

            for item in raw_sym.get("symptoms") or []:
                if isinstance(item, dict) and item.get("description"):
                    desc = str(item["description"]).strip()
                    if not desc or len(desc) < 2:
                        continue
                    key = desc.lower()
                    sev = str(item.get("severity") or "").lower()
                    if sev not in {"mild", "moderate", "severe"}:
                        sev = None
                    if key not in sym_map:
                        sym_map[key] = {
                            "description": desc,
                            "duration": str(item.get("duration")).strip() if item.get("duration") else None,
                            "severity": sev,
                            "location": str(item.get("location")).strip() if item.get("location") else None,
                        }

            cand_diag = raw_sym.get("diagnosis")
            if isinstance(cand_diag, str):
                cand_clean = cand_diag.strip()
                if (
                    cand_clean
                    and not _is_invalid_diagnosis_candidate(cand_clean)
                    and not re.search(r"\b(?:none|not\s+mentioned|not\s+stated|unspecified|unknown|n/a)\b", cand_clean, re.I)
                ):
                    diagnosis = cand_clean[:120]

            cand_code = raw_sym.get("diagnosis_code")
            if isinstance(cand_code, str) and re.fullmatch(r"[A-TV-Z]\d{2}(?:\.\d{1,3})?", cand_code.strip().upper()):
                diagnosis_code = cand_code.strip().upper()

            llm_hpi_clauses.extend(_clean_llm_hpi_text(raw_sym.get("history_of_present_illness")))

        # 4. Prescription
        raw_rx = bundle.get("prescription") or {}
        if isinstance(raw_rx, dict):
            for med in _sanitize_llm_medications(raw_rx.get("medications")):
                d_norm = re.sub(r"\s+", "", (med.get("dosage") or "").lower())
                mkey = f"{med['name'].lower()}|{d_norm}"
                # Replace/upgrade even if dosage was 'As prescribed'
                existing_alt = next((k for k in meds_by_key if k.startswith(f"{med['name'].lower()}|")), None)
                if existing_alt and meds_by_key[existing_alt].get("dosage") == "As prescribed" and med.get("dosage") != "As prescribed":
                    del meds_by_key[existing_alt]
                    meds_by_key[mkey] = med
                elif existing_alt is None:
                    meds_by_key[mkey] = med

            for inj in raw_rx.get("injections") or []:
                if isinstance(inj, dict) and inj.get("name"):
                    iname = str(inj["name"]).strip()
                    if iname and iname.lower() not in _MED_STOP_WORDS:
                        route = str(inj.get("route") or "IM").upper()
                        inj_by_key.setdefault(
                            iname.lower(),
                            {
                                "name": iname,
                                "dosage": str(inj.get("dosage") or "As directed"),
                                "frequency": str(inj.get("frequency") or "As directed"),
                                "route": route if route in {"IM", "IV", "SC"} else "IM",
                                "duration": str(inj.get("duration")) if inj.get("duration") else None,
                            },
                        )

            for tst in _ensure_str_list(raw_rx.get("investigations")):
                if tst.lower() not in {x.lower() for x in investigations}:
                    investigations.append(tst)

            fu = raw_rx.get("follow_up")
            if isinstance(fu, dict) and (fu.get("duration") or fu.get("notes")):
                fu_date = fu.get("date")
                if fu_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(fu_date).strip()):
                    fu_date = None
                follow_up = {
                    "duration": str(fu.get("duration")).strip() if fu.get("duration") else None,
                    "date": str(fu_date).strip() if fu_date else None,
                    "notes": str(fu.get("notes")).strip() if fu.get("notes") else None,
                }

        # 5. Diet & Care
        raw_diet = bundle.get("diet_plan") or {}
        if isinstance(raw_diet, dict):
            for fa_s in _ensure_str_list(raw_diet.get("foods_to_avoid")):
                if fa_s.lower() not in {x.lower() for x in foods_to_avoid}:
                    foods_to_avoid.append(fa_s)
            ha = raw_diet.get("hydration_advice")
            if isinstance(ha, str) and ha.strip() and ha.strip() not in hydration_parts:
                hydration_parts.append(ha.strip())
            for meal_k in ("breakfast", "lunch", "dinner", "snacks"):
                meal_v = raw_diet.get(meal_k)
                if isinstance(meal_v, dict):
                    for it_s in _ensure_str_list(meal_v.get("items")):
                        if it_s.lower() not in {x.lower() for x in diet_notes}:
                            diet_notes.append(it_s)

        raw_care = bundle.get("care_instructions") or {}
        if isinstance(raw_care, dict):
            for ls_s in _ensure_str_list(raw_care.get("lifestyle_recommendations")):
                if ls_s.lower() not in {x.lower() for x in lifestyle}:
                    lifestyle.append(ls_s)
            for ws_s in _ensure_str_list(raw_care.get("warning_signs")):
                if ws_s.lower() not in {x.lower() for x in warning_signs}:
                    warning_signs.append(ws_s)
            an = raw_care.get("additional_notes")
            if isinstance(an, str) and an.strip() and not _NOISE_CHITCHAT_RE.search(an):
                additional_notes.append(an.strip())

    # Cross-check backfill: ensure any explicit deterministic drug/diagnosis not caught by LLM is preserved
    for det_med in det["prescription"].get("medications") or []:
        det_name_l = det_med["name"].lower()
        if not any(k.startswith(f"{det_name_l}|") for k in meds_by_key):
            d_norm = re.sub(r"\s+", "", (det_med.get("dosage") or "").lower())
            meds_by_key[f"{det_name_l}|{d_norm}"] = det_med

    if not diagnosis:
        diagnosis = det["symptoms"].get("diagnosis")
    if not diagnosis_code:
        diagnosis_code = _infer_icd_code(diagnosis, filtered_clinical_text) or det["symptoms"].get("diagnosis_code")
    if not chief_complaint:
        chief_complaint = det["symptoms"].get("chief_complaint")

    merged_pd["allergies"] = merged_allergies or None
    medications = list(meds_by_key.values())
    sym_list = list(sym_map.values())

    combined_clauses = llm_hpi_clauses if llm_hpi_clauses else [_normalize_clinical_text_for_parsing(c) for c in clauses]
    structured_notes = _compose_clinical_notes(
        clauses=combined_clauses,
        symptoms=sym_list,
        vitals=merged_vitals,
        diagnosis=diagnosis,
        medications=medications,
        investigations=investigations,
        follow_up=follow_up,
    )

    return {
        "clinical_filter": {
            "raw_clause_count": filter_info.get("raw_clause_count", 0),
            "kept_clause_count": filter_info.get("kept_clause_count", 0),
            "filtered_count": filter_info.get("filtered_count", 0),
            "filtered_noise_lines": filter_info.get("filtered_noise_lines", []),
            "clinical_focus_lines": filter_info.get("clinical_focus_lines", []),
        },
        "patient_details": merged_pd,
        "vitals": merged_vitals,
        "symptoms": {
            "chief_complaint": chief_complaint,
            "symptoms": sym_list or None,
            "history_of_present_illness": structured_notes,
            "diagnosis": diagnosis,
            "diagnosis_code": diagnosis_code,
        },
        "prescription": {
            "medications": medications,
            "injections": list(inj_by_key.values()) or None,
            "investigations": investigations or None,
            "follow_up": follow_up,
        },
        "diet_plan": {
            "breakfast": {"items": diet_notes[:3], "timing": None, "portion_guidance": None} if diet_notes else None,
            "lunch": None,
            "dinner": None,
            "snacks": None,
            "foods_to_avoid": foods_to_avoid or None,
            "hydration_advice": "; ".join(hydration_parts) if hydration_parts else None,
            "dietary_restrictions": foods_to_avoid or None,
        },
        "care_instructions": {
            "lifestyle_recommendations": lifestyle or None,
            "exercise_plan": None,
            "sleep_recommendations": None,
            "stress_management": None,
            "warning_signs": warning_signs or None,
            "when_to_seek_help": warning_signs or None,
            "additional_notes": "; ".join(additional_notes) if additional_notes else None,
        },
    }


def _select_preferred_ollama_model(models: list[str]) -> Optional[str]:
    """Choose explicitly configured OLLAMA_MODEL or best clinical/instruct local model installed."""
    if not models:
        return None
    preferred = (getattr(settings, "OLLAMA_MODEL", None) or "").strip()
    if preferred and preferred in models:
        return preferred
    for cand in _PREFERRED_OLLAMA_MODELS:
        if cand in models:
            return cand
        base_tag = cand.split(":")[0]
        match = next((m for m in models if m.split(":")[0] == base_tag), None)
        if match:
            return match
    return models[0]


def _check_ollama_sync(timeout: float = 0.15) -> tuple[bool, Optional[str]]:
    """Fast cached local check for Ollama daemon availability without stalling event loop."""
    global _OLLAMA_CACHE
    now = time.monotonic()
    cached_ts, cached_ok, cached_model = _OLLAMA_CACHE
    if now - cached_ts < 30.0:
        return cached_ok, cached_model

    base = (getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434") or "").rstrip("/")
    ok, model = False, None
    if base:
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(f"{base}/api/tags")
                if resp.status_code == 200:
                    models = [m.get("name") for m in resp.json().get("models", []) if m.get("name")]
                    model = _select_preferred_ollama_model(models)
                    ok = bool(model)
        except Exception:
            pass
    _OLLAMA_CACHE = (now, ok, model)
    return ok, model


async def _probe_ollama_async(timeout: float = 0.20) -> tuple[bool, Optional[str]]:
    """Async cached check for local Ollama availability without blocking FastAPI loop."""
    global _OLLAMA_CACHE
    now = time.monotonic()
    cached_ts, cached_ok, cached_model = _OLLAMA_CACHE
    if now - cached_ts < 30.0:
        return cached_ok, cached_model

    base = (getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434") or "").rstrip("/")
    ok, model = False, None
    if base:
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(f"{base}/api/tags")
                if resp.status_code == 200:
                    models = [m.get("name") for m in resp.json().get("models", []) if m.get("name")]
                    model = _select_preferred_ollama_model(models)
                    ok = bool(model)
        except Exception:
            pass
    _OLLAMA_CACHE = (now, ok, model)
    return ok, model


def _parse_json_content(content: str) -> Optional[dict]:
    """Parse strict JSON object out of LLM responses, stripping markdown code fences."""
    if not content:
        return None
    cleaned = content.strip()
    if "```json" in cleaned:
        cleaned = cleaned.split("```json")[1].split("```")[0].strip()
    elif "```" in cleaned:
        cleaned = cleaned.split("```")[1].split("```")[0].strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group())
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _score_validated_payload(raw_data: dict) -> float:
    """Compute heuristic extraction confidence from populated fields."""
    non_null = 0
    total = 0

    def count_fields(obj: Any) -> None:
        nonlocal non_null, total
        if isinstance(obj, dict):
            for val in obj.values():
                if isinstance(val, (dict, list)):
                    count_fields(val)
                else:
                    total += 1
                    if val is not None and val != "":
                        non_null += 1
        elif isinstance(obj, list):
            total += 1
            if len(obj) > 0:
                non_null += 1

    count_fields(raw_data)
    if total == 0:
        return 0.5
    return round(min(1.0, 0.5 + (non_null / total) * 0.5), 2)


class LLMService:
    """Service for structured extraction via Groq Cloud LLM (multi-key failover + 1h chunking)."""

    GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self) -> None:
        self.model = _resolve_active_groq_model()

    def _candidate_keys(self, preferred_offset: int = 0) -> list[str]:
        keys = [k for k in settings.groq_api_keys_list if k not in _UNAVAILABLE_GROQ_KEYS]
        if preferred_offset and len(keys) > 1:
            shift = preferred_offset % len(keys)
            keys = keys[shift:] + keys[:shift]
        return keys

    def _candidate_models(self) -> list[str]:
        configured = (getattr(settings, "GROQ_MODEL", None) or "").strip()
        ordered: list[str] = []
        for m in ([self.model, configured] + list(_DEFAULT_GROQ_MODEL_CHAIN)):
            if m and m not in ordered and m not in _UNAVAILABLE_GROQ_MODELS:
                ordered.append(m)
        return ordered

    async def _call_groq_json(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: int = 3072,
        preferred_offset: int = 0,
    ) -> Optional[dict]:
        """Execute async Groq JSON completion via httpx rotating across all configured keys & models."""
        keys = self._candidate_keys(preferred_offset=preferred_offset)
        if not keys:
            return None

        sys_msg = system_prompt or STRICT_CLINICAL_SYSTEM_PROMPT
        candidates = self._candidate_models()
        if not candidates:
            return None
        if preferred_offset and len(candidates) > 1:
            shift = preferred_offset % len(candidates)
            candidates = candidates[shift:] + candidates[:shift]

        async with httpx.AsyncClient(timeout=35.0) as client:
            for api_key in keys:
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                }
                for cand_model in list(candidates):
                    if cand_model in _UNAVAILABLE_GROQ_MODELS:
                        continue
                    try:
                        resp = await client.post(
                            self.GROQ_CHAT_URL,
                            headers=headers,
                            json={
                                "model": cand_model,
                                "messages": [
                                    {"role": "system", "content": sys_msg},
                                    {"role": "user", "content": prompt},
                                ],
                                "temperature": temperature,
                                "max_tokens": max_tokens,
                                "response_format": {"type": "json_object"},
                            },
                        )
                        if resp.status_code == 200:
                            body = resp.json()
                            content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                            data = self._parse_json(content)
                            if data is not None:
                                self.model = cand_model
                                return data
                            logger.warning("Groq model %s returned empty/non-JSON content; rotating", cand_model)
                            continue

                        err_txt = (resp.text or "")[:300]
                        err_low = err_txt.lower()
                        if resp.status_code in {401, 402, 403} or (
                            resp.status_code == 429
                            and any(tok in err_low for tok in ("insufficient_quota", "credit", "billing", "expired"))
                        ):
                            _UNAVAILABLE_GROQ_KEYS.add(api_key)
                            logger.warning(
                                "Groq key rejected/exhausted (HTTP %s); failing over to next key/provider",
                                resp.status_code,
                            )
                            break
                        if resp.status_code == 404 or "model_not_found" in err_txt.lower() or "does not exist" in err_txt.lower():
                            _UNAVAILABLE_GROQ_MODELS.add(cand_model)
                            logger.info("Groq model %s unavailable on this key; trying next fallback", cand_model)
                        else:
                            logger.warning("Groq model %s failed (HTTP %s: %s); rotating", cand_model, resp.status_code, err_txt)
                    except Exception as exc:
                        logger.warning("Groq model %s request failed (%s); rotating/falling back", cand_model, exc)
        return None

    async def _try_bundle_chunk(self, prompt: str, chunk_index: int = 0) -> Optional[dict]:
        return await self._call_groq_json(
            prompt,
            system_prompt=STRICT_CLINICAL_SYSTEM_PROMPT,
            temperature=0.0,
            max_tokens=2048,
            preferred_offset=chunk_index,
        )

    async def _try_extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 2,
    ) -> Optional[tuple[T, float]]:
        try:
            transcript = _extract_transcript_body(prompt)
            filtered = filter_clinical_transcript(transcript)
            effective_prompt = prompt
            if filtered["kept_clause_count"] > 0 and len(transcript) > 6500:
                chunks = _chunk_clinical_clauses(filtered["clinical_focus_lines"], max_chars=5800)
                effective_prompt = prompt.replace(transcript, chunks[0]) if transcript in prompt else prompt

            for attempt in range(max_retries):
                data = await self._call_groq_json(
                    effective_prompt,
                    system_prompt=system_prompt or STRICT_CLINICAL_SYSTEM_PROMPT,
                    temperature=temperature,
                    max_tokens=2048,
                    preferred_offset=attempt,
                )
                if data is not None:
                    validated = response_model.model_validate(data)
                    return validated, self._calculate_confidence(validated, data)
        except Exception as exc:
            logger.warning("Groq LLM unavailable (%s); trying next provider", exc)
        return None

    async def extract_clinical_bundle(
        self,
        filtered_transcript: str,
        raw_transcript: Optional[str] = None,
        language: str = "en",
    ) -> dict[str, Any]:
        """Extract all 6 clinical entities across short or 1h+ consultations via chunked Groq + deterministic merge."""
        raw_src = raw_transcript if raw_transcript is not None else filtered_transcript
        filter_info = filter_clinical_transcript(raw_src)

        if filter_info["kept_clause_count"] == 0:
            return parse_transcript_strict(raw_src)

        clauses = filter_info["clinical_focus_lines"]
        chunks = _chunk_clinical_clauses(clauses, max_chars=5800)
        key_count = max(1, len(settings.groq_api_keys_list))
        max_groq_chunks = max(8, min(24, 8 * key_count))

        chunk_bundles: list[dict[str, Any]] = []
        total_chunks = len(chunks)
        for idx, chunk_text in enumerate(chunks):
            if idx < max_groq_chunks:
                prompt = FULL_CLINICAL_BUNDLE_PROMPT.format(
                    chunk_label=f"part {idx + 1} of {total_chunks}",
                    transcript=chunk_text,
                )
                data = await self._try_bundle_chunk(prompt, chunk_index=idx)
                if isinstance(data, dict):
                    chunk_bundles.append(data)
                    continue
            chunk_bundles.append(parse_transcript_strict(chunk_text))

        return _merge_and_sanitize_clinical_bundles(
            chunk_bundles=chunk_bundles,
            filtered_clinical_text=filter_info["clinical_transcript"],
            filter_info=filter_info,
        )

    async def extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 2,
    ) -> tuple[Optional[T], float]:
        """Extract structured JSON from Groq LLM, falling back cleanly to deterministic parser."""
        res = await self._try_extract_json(
            prompt,
            response_model,
            system_prompt=system_prompt,
            temperature=temperature,
            max_retries=max_retries,
        )
        if res is not None:
            return res
        return await DeterministicClinicalParser().extract_json(prompt, response_model)

    def _parse_json(self, content: str) -> Optional[dict]:
        return _parse_json_content(content)

    def _calculate_confidence(self, validated: BaseModel, raw_data: dict) -> float:
        return _score_validated_payload(raw_data)


class GeminiLLMService:
    """Google Gemini JSON extractor supporting 2-3 rotating backup API keys across 1h transcripts."""

    GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self) -> None:
        self.model = self._candidate_models()[0]

    def _candidate_keys(self, preferred_offset: int = 0) -> list[str]:
        keys = [k for k in settings.gemini_api_keys_list if k not in _UNAVAILABLE_GEMINI_KEYS]
        if preferred_offset and len(keys) > 1:
            shift = preferred_offset % len(keys)
            keys = keys[shift:] + keys[:shift]
        return keys

    def _candidate_models(self) -> list[str]:
        configured = (getattr(settings, "GEMINI_MODEL", None) or "").strip()
        ordered: list[str] = []
        for m in ([configured] + list(_DEFAULT_GEMINI_MODEL_CHAIN)):
            if m and m not in ordered and m not in _UNAVAILABLE_GEMINI_MODELS:
                ordered.append(m)
        return ordered or [list(_DEFAULT_GEMINI_MODEL_CHAIN)[0]]

    async def _call_gemini_json(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_output_tokens: int = 3072,
        preferred_offset: int = 0,
    ) -> Optional[dict]:
        keys = self._candidate_keys(preferred_offset=preferred_offset)
        if not keys:
            return None

        sys_msg = system_prompt or STRICT_CLINICAL_SYSTEM_PROMPT
        candidates = self._candidate_models()
        async with httpx.AsyncClient(timeout=35.0) as client:
            for api_key in keys:
                for cand_model in list(candidates):
                    if cand_model in _UNAVAILABLE_GEMINI_MODELS:
                        continue
                    url = f"{self.GEMINI_API_BASE}/{cand_model}:generateContent"
                    try:
                        resp = await client.post(
                            url,
                            headers={
                                "Content-Type": "application/json",
                                "x-goog-api-key": api_key,
                            },
                            json={
                                "systemInstruction": {"parts": [{"text": sys_msg}]},
                                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                                "generationConfig": {
                                    "temperature": temperature,
                                    "maxOutputTokens": max_output_tokens,
                                    "responseMimeType": "application/json",
                                },
                            },
                        )
                        if resp.status_code == 200:
                            body = resp.json()
                            parts = (((body.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
                            content = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                            parsed = _parse_json_content(content)
                            if parsed is not None:
                                self.model = cand_model
                                return parsed
                            logger.warning("Gemini model %s returned empty/non-JSON content; rotating", cand_model)
                            continue

                        err_txt = (resp.text or "")[:300]
                        low = err_txt.lower()
                        if resp.status_code in {401, 403} or "api_key_invalid" in low or "api key not valid" in low:
                            _UNAVAILABLE_GEMINI_KEYS.add(api_key)
                            logger.warning("Gemini key rejected (HTTP %s); failing over to next key", resp.status_code)
                            break
                        if resp.status_code == 404 or "not_found" in low or "is not supported" in low:
                            _UNAVAILABLE_GEMINI_MODELS.add(cand_model)
                            logger.info("Gemini model %s unavailable; rotating to fallback model", cand_model)
                        else:
                            logger.warning("Gemini model %s failed (HTTP %s: %s); rotating key/model", cand_model, resp.status_code, err_txt)
                            if resp.status_code == 429:
                                # Rate limited on this key -> try next Gemini key immediately
                                break
                    except Exception as exc:
                        logger.warning("Gemini model %s request failed (%s); rotating", cand_model, exc)
        return None

    async def _try_bundle_chunk(self, prompt: str, chunk_index: int = 0) -> Optional[dict]:
        return await self._call_gemini_json(
            prompt,
            system_prompt=STRICT_CLINICAL_SYSTEM_PROMPT,
            temperature=0.0,
            max_output_tokens=3072,
            preferred_offset=chunk_index,
        )

    async def _try_extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 2,
    ) -> Optional[tuple[T, float]]:
        try:
            transcript = _extract_transcript_body(prompt)
            filtered = filter_clinical_transcript(transcript)
            effective_prompt = prompt
            if filtered["kept_clause_count"] > 0 and len(transcript) > 12000:
                chunks = _chunk_clinical_clauses(filtered["clinical_focus_lines"], max_chars=9500)
                effective_prompt = prompt.replace(transcript, chunks[0]) if transcript in prompt else prompt

            for attempt in range(max_retries):
                data = await self._call_gemini_json(
                    effective_prompt,
                    system_prompt=system_prompt or STRICT_CLINICAL_SYSTEM_PROMPT,
                    temperature=temperature,
                    max_output_tokens=3072,
                    preferred_offset=attempt,
                )
                if data is not None:
                    validated = response_model.model_validate(data)
                    return validated, _score_validated_payload(data)
        except Exception as exc:
            logger.warning("Gemini extraction error (%s); trying fallback", exc)
        return None

    async def extract_clinical_bundle(
        self,
        filtered_transcript: str,
        raw_transcript: Optional[str] = None,
        language: str = "en",
    ) -> dict[str, Any]:
        raw_src = raw_transcript if raw_transcript is not None else filtered_transcript
        filter_info = filter_clinical_transcript(raw_src)
        if filter_info["kept_clause_count"] == 0:
            return parse_transcript_strict(raw_src)

        chunks = _chunk_clinical_clauses(filter_info["clinical_focus_lines"], max_chars=8000)
        chunk_bundles: list[dict[str, Any]] = []
        total_chunks = len(chunks)
        for idx, chunk_text in enumerate(chunks):
            if idx < 24:
                prompt = FULL_CLINICAL_BUNDLE_PROMPT.format(
                    chunk_label=f"part {idx + 1} of {total_chunks}",
                    transcript=chunk_text,
                )
                data = await self._try_bundle_chunk(prompt, chunk_index=idx)
                if isinstance(data, dict):
                    chunk_bundles.append(data)
                    continue
            chunk_bundles.append(parse_transcript_strict(chunk_text))

        return _merge_and_sanitize_clinical_bundles(
            chunk_bundles=chunk_bundles,
            filtered_clinical_text=filter_info["clinical_transcript"],
            filter_info=filter_info,
        )

    async def extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 2,
    ) -> tuple[Optional[T], float]:
        res = await self._try_extract_json(
            prompt,
            response_model,
            system_prompt=system_prompt,
            temperature=temperature,
            max_retries=max_retries,
        )
        if res is not None:
            return res
        return await DeterministicClinicalParser().extract_json(prompt, response_model)


class OllamaLLMService:
    """Local Ollama LLM service for private, offline structured clinical extraction."""

    def __init__(self, model_name: Optional[str] = None):
        self.base_url = (settings.OLLAMA_BASE_URL or "http://localhost:11434").rstrip("/")
        self.model = model_name or getattr(settings, "OLLAMA_MODEL", "llama3.2:3b")

    async def _try_bundle_chunk(self, prompt: str, chunk_index: int = 0) -> Optional[dict]:
        return await self._call_ollama_json(prompt, STRICT_CLINICAL_SYSTEM_PROMPT, temperature=0.0)

    async def _try_extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
    ) -> Optional[tuple[T, float]]:
        sys_msg = system_prompt or STRICT_CLINICAL_SYSTEM_PROMPT
        effective_prompt = prompt if len(prompt) <= 18000 else f"{prompt[:9000]}\n...\n{prompt[-8500:]}"
        data = await self._call_ollama_json(effective_prompt, sys_msg, temperature=temperature)
        if data is not None:
            try:
                validated = response_model.model_validate(data)
                return validated, _score_validated_payload(data)
            except Exception as exc:
                logger.warning("Ollama JSON validation failed (%s); cascading fallback", exc)
        return None

    async def extract_clinical_bundle(
        self,
        filtered_transcript: str,
        raw_transcript: Optional[str] = None,
        language: str = "en",
    ) -> dict[str, Any]:
        """Extract all clinical entities across 1h+ consultations using local Ollama + deterministic fallback."""
        raw_src = raw_transcript if raw_transcript is not None else filtered_transcript
        filter_info = filter_clinical_transcript(raw_src)
        if filter_info["kept_clause_count"] == 0:
            return parse_transcript_strict(raw_src)

        chunks = _chunk_clinical_clauses(filter_info["clinical_focus_lines"], max_chars=5800)
        chunk_bundles: list[dict[str, Any]] = []
        total_chunks = len(chunks)
        for idx, chunk_text in enumerate(chunks):
            prompt = FULL_CLINICAL_BUNDLE_PROMPT.format(
                chunk_label=f"part {idx + 1} of {total_chunks}",
                transcript=chunk_text,
            )
            data = await self._try_bundle_chunk(prompt, chunk_index=idx)
            chunk_bundles.append(data if isinstance(data, dict) else parse_transcript_strict(chunk_text))

        return _merge_and_sanitize_clinical_bundles(
            chunk_bundles=chunk_bundles,
            filtered_clinical_text=filter_info["clinical_transcript"],
            filter_info=filter_info,
        )

    async def _call_ollama_json(
        self,
        prompt: str,
        sys_msg: str,
        temperature: float = 0.0,
    ) -> Optional[dict]:
        global _OLLAMA_CACHE
        if not self.base_url:
            return None
        req_timeout = min(90.0, 22.0 + len(prompt) / 500.0)
        try:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
                resp = await client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": sys_msg},
                            {"role": "user", "content": prompt},
                        ],
                        "format": "json",
                        "stream": False,
                        "options": {"temperature": temperature, "num_ctx": 8192},
                    },
                )
                if resp.status_code == 200:
                    content = resp.json().get("message", {}).get("content", "")
                    parsed = _parse_json_content(content)
                    if parsed is not None:
                        return parsed
        except Exception as exc:
            logger.warning("Ollama extraction failed (%s); failing over cleanly", exc)
            _OLLAMA_CACHE = (0.0, False, None)
        return None

    async def extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 1,
    ) -> tuple[Optional[T], float]:
        res = await self._try_extract_json(prompt, response_model, system_prompt=system_prompt, temperature=temperature)
        if res is not None:
            return res
        return await DeterministicClinicalParser().extract_json(prompt, response_model)


class DeterministicClinicalParser:
    """Zero-hallucination rule-based clinical parser for completely offline operation."""

    async def extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 1,
    ) -> tuple[Optional[T], float]:
        transcript = _extract_transcript_body(prompt)
        parsed = parse_transcript_strict(transcript)
        section = _detect_prompt_section(prompt, response_model)
        section_data = parsed.get(section, {})
        validated = response_model.model_validate(section_data)
        has_content = any(
            v not in (None, [], {})
            for v in (section_data.values() if isinstance(section_data, dict) else [])
        )
        return validated, (0.86 if has_content else 0.7)


class HybridClinicalLLMService:
    """Resilient cascading clinical extractor: Local Ollama -> Groq (multi-key) -> Gemini (2-3 keys) -> Deterministic."""

    def __init__(self) -> None:
        self.deterministic = DeterministicClinicalParser()
        self.last_provider_used: Optional[str] = None

    async def extract_clinical_bundle(
        self,
        filtered_transcript: str,
        raw_transcript: Optional[str] = None,
        language: str = "en",
    ) -> dict[str, Any]:
        """Extract all 6 clinical entities across short or 1h+ transcripts with automatic multi-provider failover."""
        raw_src = raw_transcript if raw_transcript is not None else filtered_transcript
        filter_info = filter_clinical_transcript(raw_src)
        if filter_info["kept_clause_count"] == 0:
            return parse_transcript_strict(raw_src)

        clauses = filter_info["clinical_focus_lines"]
        chunks = _chunk_clinical_clauses(clauses, max_chars=5800)
        provider_order = settings.llm_provider_order_list

        ollama_checked = False
        ollama_svc: Optional[OllamaLLMService] = None
        ollama_broken = False

        groq_svc = LLMService() if settings.groq_api_keys_list else None
        groq_max_chunks = max(8, min(24, 8 * max(1, len(settings.groq_api_keys_list))))

        gemini_svc = GeminiLLMService() if settings.gemini_api_keys_list else None
        gemini_max_chunks = 24

        chunk_bundles: list[dict[str, Any]] = []
        total_chunks = len(chunks)

        for idx, chunk_text in enumerate(chunks):
            prompt = FULL_CLINICAL_BUNDLE_PROMPT.format(
                chunk_label=f"part {idx + 1} of {total_chunks}",
                transcript=chunk_text,
            )
            extracted: Optional[dict[str, Any]] = None

            for provider in provider_order:
                if provider == "ollama" and not ollama_broken:
                    if not ollama_checked:
                        ollama_checked = True
                        ok, model_name = await _probe_ollama_async(timeout=0.25)
                        if ok and model_name:
                            ollama_svc = OllamaLLMService(model_name)
                    if ollama_svc is not None:
                        data = await ollama_svc._try_bundle_chunk(prompt, chunk_index=idx)
                        if isinstance(data, dict):
                            self.last_provider_used = f"ollama-{ollama_svc.model}"
                            extracted = data
                            break
                        ollama_broken = True

                elif provider == "groq" and groq_svc is not None and idx < groq_max_chunks:
                    data = await groq_svc._try_bundle_chunk(prompt, chunk_index=idx)
                    if isinstance(data, dict):
                        self.last_provider_used = f"groq-{groq_svc.model}"
                        extracted = data
                        break

                elif provider == "gemini" and gemini_svc is not None and idx < gemini_max_chunks:
                    data = await gemini_svc._try_bundle_chunk(prompt, chunk_index=idx)
                    if isinstance(data, dict):
                        self.last_provider_used = f"gemini-{gemini_svc.model}"
                        extracted = data
                        break

                elif provider == "deterministic":
                    self.last_provider_used = "deterministic_clinical_parser"
                    extracted = parse_transcript_strict(chunk_text)
                    break

            chunk_bundles.append(extracted if isinstance(extracted, dict) else parse_transcript_strict(chunk_text))

        return _merge_and_sanitize_clinical_bundles(
            chunk_bundles=chunk_bundles,
            filtered_clinical_text=filter_info["clinical_transcript"],
            filter_info=filter_info,
        )

    async def extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 2,
    ) -> tuple[Optional[T], float]:
        """Cascade single-section extraction cleanly across Ollama -> Groq -> Gemini -> Deterministic."""
        for provider in settings.llm_provider_order_list:
            if provider == "ollama":
                ok, model_name = await _probe_ollama_async(timeout=0.25)
                if ok and model_name:
                    res = await OllamaLLMService(model_name)._try_extract_json(
                        prompt, response_model, system_prompt=system_prompt, temperature=temperature
                    )
                    if res is not None:
                        self.last_provider_used = f"ollama-{model_name}"
                        return res
            elif provider == "groq" and settings.groq_api_keys_list:
                svc = LLMService()
                res = await svc._try_extract_json(
                    prompt, response_model, system_prompt=system_prompt, temperature=temperature, max_retries=max_retries
                )
                if res is not None:
                    self.last_provider_used = f"groq-{svc.model}"
                    return res
            elif provider == "gemini" and settings.gemini_api_keys_list:
                gsvc = GeminiLLMService()
                res = await gsvc._try_extract_json(
                    prompt, response_model, system_prompt=system_prompt, temperature=temperature, max_retries=max_retries
                )
                if res is not None:
                    self.last_provider_used = f"gemini-{gsvc.model}"
                    return res
            elif provider == "deterministic":
                self.last_provider_used = "deterministic_clinical_parser"
                return await self.deterministic.extract_json(prompt, response_model)

        return await self.deterministic.extract_json(prompt, response_model)


# Alias kept for test/import backwards compatibility
MockLLMService = DeterministicClinicalParser


async def get_llm_engine_status() -> dict[str, Any]:
    """Report active clinical extraction cascade honestly without blocking event loop."""
    ok_ollama, ollama_model = await _probe_ollama_async(timeout=0.20)
    groq_keys = [k for k in settings.groq_api_keys_list if k not in _UNAVAILABLE_GROQ_KEYS]
    gemini_keys = [k for k in settings.gemini_api_keys_list if k not in _UNAVAILABLE_GEMINI_KEYS]
    active_groq = _resolve_active_groq_model() if groq_keys else None
    active_gemini = GeminiLLMService()._candidate_models()[0] if gemini_keys else None

    fallback_chain: list[str] = []
    primary_engine: Optional[str] = None
    for provider in settings.llm_provider_order_list:
        if provider == "ollama" and ok_ollama and ollama_model:
            fallback_chain.append(f"ollama:{ollama_model}")
            primary_engine = primary_engine or f"ollama-{ollama_model}"
        elif provider == "groq" and groq_keys and active_groq:
            fallback_chain.append(f"groq:{active_groq} ({len(groq_keys)} key{'s' if len(groq_keys) != 1 else ''})")
            primary_engine = primary_engine or f"groq-{active_groq}"
        elif provider == "gemini" and gemini_keys and active_gemini:
            fallback_chain.append(f"gemini:{active_gemini} ({len(gemini_keys)} key{'s' if len(gemini_keys) != 1 else ''})")
            primary_engine = primary_engine or f"gemini-{active_gemini}"
        elif provider == "deterministic":
            fallback_chain.append("deterministic_clinical_parser")

    primary_engine = primary_engine or "deterministic_clinical_parser"
    return {
        "extractor_engine": primary_engine,
        "provider_order": settings.llm_provider_order_list,
        "fallback_chain": fallback_chain,
        "ollama_available": bool(ok_ollama and ollama_model),
        "ollama_model": ollama_model,
        "groq_configured": bool(groq_keys),
        "groq_key_count": len(groq_keys),
        "groq_model": active_groq,
        "gemini_configured": bool(gemini_keys),
        "gemini_key_count": len(gemini_keys),
        "gemini_model": active_gemini,
        "strict_no_suggestions": True,
    }


def get_llm_service() -> HybridClinicalLLMService | DeterministicClinicalParser:
    """Select resilient cascading extractor (Local Ollama -> Groq keys -> Gemini keys -> Deterministic)."""
    ok_ollama, _ = _check_ollama_sync(timeout=0.20)
    if ok_ollama or settings.groq_api_keys_list or settings.gemini_api_keys_list:
        return HybridClinicalLLMService()
    return DeterministicClinicalParser()
