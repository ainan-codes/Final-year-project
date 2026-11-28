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
    r"how\s+are\s+you(?:\s+(?:doing|today))?|kaise\s+(?:ho|hain)|kya\s+haal\s+hai|sukhamaano)"
    r"(?:\s+(?:doctor|sir|ma'am|madam|ji|bhai))?)"
    r"[,:\-\s]+(.+)$",
    re.IGNORECASE,
)

_CLINICAL_SIGNAL_RE = re.compile(
    r"(?:"
    r"\b(?:fever|bukhar|bookhar|bukar|pani|temperature|temp|pyrexia|cough|khansi|khasi|khan\s*si|chuma|"
    r"headache|sar\s*dard|head\s*pain|migraine|thalavedana|thala\s*vedana|throat|gale|thondavedana|thonda\s*vedana|"
    r"cold|zukam|sardi|runny\s*nose|jaladosham|nasal|pain|ache|dard|vedana|acidity|heartburn|reflux|gastritis|gas|"
    r"nausea|vomit|vomiting|ulti|chardi|diarrhea|loose\s*motion|dast|dizzy|dizziness|vertigo|chakkar|"
    r"chest|breathless|wheez|dyspnea|shortness\s*of\s*breath|saans|shwasam|fatigue|weakness|kamzori|ksheenam|tired|"
    r"rash|itch|itching|khujli|swelling|swollen|numb|tingling|burn|burning|bleed|bleeding|infection|wound|injury|"
    r"sugar|glucose|diabetes|diabetic|hypertension|bp|blood\s*pressure|pulse|heart\s*rate|hr|spo2|oxygen|saturation|"
    r"thyroid|asthma|allergic|allergy|diagnosis|diagnosed|impression|symptom|problem|issue|suffering|illness|"
    r"weight|height|kg|kgs|cm|blood\s*group|years?\s*old|yrs?\s*old|saal|age|my\s*name\s*is|patient(?:'s)?\s*name|"
    r"tablet|tablets|tab|capsule|capsules|cap|syrup|syp|injection|inj|drop|drops|ointment|cream|gel|inhaler|"
    r"goli|gulika|medicine|medication|prescrib|dose|dosage|mg|mcg|ml|iu|"
    r"twice|thrice|once|times\s*(?:a\s*day|daily|per\s*day)|daily|od|bd|tds|tid|qid|hs|sos|"
    r"subah|shaam|raat|neram|thavana|ravile|uchakku|raathri|bhakshanam|din|divasam|aazhcha|weeks?|months?|"
    r"paracetamol|dolo|dollo|crocin|azithromycin|amoxicillin|augmentin|amoxyclav|pantoprazole|pan\s*40|"
    r"omeprazole|rabeprazole|cetirizine|levocetirizine|montair|montelukast|ibuprofen|combiflam|diclofenac|"
    r"aceclofenac|metformin|glimepiride|amlodipine|telmisartan|atorvastatin|rosuvastatin|ondansetron|domperidone|"
    r"ors|electral|zinc|vitamin|calcium|cefixime|ciprofloxacin|ofloxacin|metronidazole|doxycycline|prednisolone|"
    r"salbutamol|budesonide|thyroxine|eltroxin|calpol|"
    r"cbc|complete\s*blood\s*count|blood\s*test|x[-\s]?ray|crp|dengue|widal|typhoid|hba1c|fbs|rbs|lft|kft|rft|"
    r"lipid|tsh|ecg|ultrasound|usg|sonography|urine|scan|follow\s*up|review|revisit|come\s*back|"
    r"avoid|oily|spicy|fried|junk|diet|khichdi|soup|water|fluids?|hydrate|hydration|paani|vellam|chooduvellam|"
    r"rest|sleep|steam|gargle|vishramam|warning|emergency|hospital|worse)\b"
    r"|\b[01]\s*[-/]\s*[01]\s*[-/]\s*[01]\b"
    r"|\d{2,3}\s*(?:/|over|by)\s*\d{2,3}"
    r"|°\s*[fc]"
    r"|बुखार|खांसी|खाँसी|जुकाम|सर्दी|दर्द|दस्त|उल्टी|कमजोरी|चक्कर|सांस|खुजली|दाने|एसिडिटी|जलन|बीपी|"
    r"पैरासिटामोल|डोलो|एज़िथ्रोमाइसिन|अमोक्सिसिलिन|पैंटोप्राज़ोल|सेटिरिज़िन|मेटफॉर्मिन|आइबुप्रोफेन|कॉम्बिफ्लैम|"
    r"टैबलेट|गोली|कैप्सूल|सिरप|दवा|खाने|भोजन|खाली\s*पेट|सुबह|दोपहर|शाम|रात|दिन|सप्ताह|हफ्ते|महीने|"
    r"आराम|भाप|गरारे|पानी|परहेज|तला|ठंडा"
    r"|പനി|ചുമ|തലവേദന|തൊണ്ടവേദന|ജലദോഷം|വേദന|വയറു|ഛർദ്ദി|ക്ഷീണം|ശ്വാസമുട്ടൽ|തലകറക്കം|"
    r"ഗുളിക|മരുന്ന്|നേരം|തവണ|രാവിലെ|ഉച്ചയ്ക്ക്|രാത്രി|ഭക്ഷണ|വെറും\s*വയറ്റിൽ|ദിവസം|ആഴ്ച|"
    r"വെള്ളം|ചൂടുവെള്ളം|വിശ്രമം|വീണ്ടും|തിരികെ|പാരസെറ്റമോൾ|ഡോളോ"
    r")",
    re.IGNORECASE,
)

_NOISE_CHITCHAT_RE = re.compile(
    r"(?:"
    r"\b(?:hello|hi|hey|good\s+(?:morning|afternoon|evening)|namaste|namaskaram|vanakkam|"
    r"how\s+are\s+you|kaise\s+(?:ho|hain)|kya\s+haal|sukhamaano|"
    r"traffic|weather|rain|barish|mazha|mausam|climate|hot\s+today|cold\s+outside|"
    r"cricket|match|score|football|movie|film|serial|song|music|politics|election|news|"
    r"kids|children|school|college|exam|office|salary|market|shopping|wedding|party|holiday|"
    r"car|bus|train|flight|parking|reception|wait\s+a\s*(?:second|minute|sec|min)|hold\s+on|"
    r"ek\s+minute|oru\s+nimisham|sit\s+down|baithiye|irikk|can\s+you\s+hear|testing\s+mic|"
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
    greetings, acoustic filler, and casual doctor-patient small talk.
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

        has_clinical = bool(_CLINICAL_SIGNAL_RE.search(working))
        has_noise = bool(_NOISE_CHITCHAT_RE.search(working))

        if has_clinical:
            # Strip trailing pure sign-off words only if attached cleanly after comma
            clinical_lines.append(working)
        elif has_noise:
            filtered_noise.append(working)
        else:
            # Drop short non-clinical conversational filler (<= 5 words with no digits or clinical cues)
            word_count = len(working.split())
            if word_count <= 5 and not re.search(r"\d", working):
                filtered_noise.append(working)
            else:
                clinical_lines.append(working)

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
        r"(?:times?\s*(?:a\s*day|daily|per\s*day|in\s*a\s*day)|ba+r(?:\s*roz|\s*din\s*mein)?|neram|thavana)\b|"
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

    # Pattern 2: Indian prescription shorthand "1-0-1", "1-1-1", "0-0-1", "1-0-0"
    if freq_label is None:
        m_dash = re.search(r"\b([01])\s*[-/]\s*([01])\s*[-/]\s*([01])\b", clause_lower)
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
    if re.search(r"(?:\b(?:after\s*(?:food|meal|meals|eating|breakfast|lunch|dinner)|khan[ei]\s*ke\s*ba+d|bhakshanathinu\s*shesham)\b|(?:खाने|भोजन|नाश्ते)\s*के\s*बाद|ഭക്ഷണത്തിന്\s*ശേഷം)", clause_lower):
        return "after"
    if re.search(r"(?:\b(?:with\s*(?:food|meal|meals)|khan[ei]\s*ke\s*saath)\b|(?:खाने|भोजन)\s*के\s*साथ|ഭക്ഷണത്തോടൊപ്പം)", clause_lower):
        return "with"
    return None


def _parse_duration_days(clause_lower: str) -> Optional[int]:
    word_nums = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "seven": 7, "ten": 10, "fourteen": 14, "fifteen": 15, "thirty": 30,
        "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "saat": 7, "das": 10,
        "oru": 1, "randu": 2, "moonu": 3, "moonnu": 3, "naalu": 4, "anchu": 5, "ezhu": 7,
        "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "सात": 7, "दस": 10,
        "ഒരു": 1, "രണ്ട്": 2, "രണ്ടു": 2, "മൂന്ന്": 3, "മൂന്നു": 3, "നാല്": 4, "അഞ്ച്": 5, "ഏഴ്": 7,
    }
    num_alt = r"\d+|one|two|three|four|five|six|seven|ten|fourteen|fifteen|thirty|ek|do|teen|char|paanch|saat|das|oru|randu|moonu|moonnu|naalu|anchu|ezhu|एक|दो|तीन|चार|पांच|पाँच|छह|सात|दस|ഒരു|രണ്ട്|രണ്ടു|മൂന്ന്|മൂന്നു|നാല്|അഞ്ച്|ഏഴ്"
    unit_alt = r"days?|din(?:tak|on)?|divasam|weeks?|hafta|hafte|aazhcha|months?|mahine|दिनों|दिन|सप्ताह|हफ्ते|हफ़्ते|महीने|माह|ദിവസം|ആഴ്ച|മാസം"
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


def parse_transcript_strict(transcript: str) -> dict[str, Any]:
    """
    Deterministically parse a consultation transcript WITHOUT inventing or suggesting
    any medication, dosage, test, or diagnosis not stated in the conversation.

    Filters out non-clinical small talk/noise first so chit-chat never pollutes
    chief complaints, history of present illness, diet, or care sections.
    """
    raw_text = (transcript or "").strip()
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

    # 2. Vitals (explicit mentions only)
    bp = None
    m_bp = re.search(r"\b(?:bp|blood\s*pressure)\s*(?:is|was|:)?\s*(\d{2,3})\s*(?:/|over|by)\s*(\d{2,3})\b", lowered)
    if m_bp:
        bp = f"{m_bp.group(1)}/{m_bp.group(2)}"

    pulse = None
    m_pulse = re.search(r"\b(?:pulse|heart\s*rate|hr)\s*(?:is|was|:)?\s*(\d{2,3})\b", lowered)
    if m_pulse:
        p = int(m_pulse.group(1))
        if 30 < p < 240:
            pulse = p

    temp = None
    m_temp = re.search(r"\b(?:temp|temperature|fever\s*(?:of|is|was)?)\s*(?:is|was|:)?\s*(\d{2,3}(?:\.\d+)?)\s*(?:°?\s*[fc]|degrees?)?\b", lowered)
    if m_temp:
        t_val = float(m_temp.group(1))
        if 30.0 < t_val < 112.0:
            temp = t_val

    spo2 = None
    m_spo2 = re.search(r"\b(?:spo2|oxygen|saturation)\s*(?:is|was|:)?\s*(\d{2,3})\s*%?", lowered)
    if m_spo2:
        s_val = int(m_spo2.group(1))
        if 50 <= s_val <= 100:
            spo2 = s_val

    # 3. Symptoms & Chief Complaint (strictly from transcript keywords + clauses)
    known_symptoms = [
        ("Fever", r"(?:\b(?:fever|bukhar|bookhar|bukar|temperature|pyrexia|pani)\b|बुखार|तेज\s*बुखार|പനി)"),
        ("Cough", r"(?:\b(?:cough|khansi|khasi|khan\s*si|chuma)\b|खांसी|खाँसी|ചുമ)"),
        ("Headache", r"(?:\b(?:headache|s[ai]r\s*(?:mein\s*)?dard|head\s*pain|migraine|t[ah]?l[ae]\s*ved[ah]n\w*)\b|(?:सर|सिर)\s*(?:में\s*)?दर्द|തലവേദന)"),
        ("Sore throat", r"(?:\b(?:sore\s*throat|throat\s*pain|gale\s*(?:mein\s*)?dard|t[oh]?nd[ae]\s*ved[ah]n\w*)\b|गले\s*में\s*(?:दर्द|खराश)|തൊണ്ടവേദന)"),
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

    # Explicitly stated diagnosis ONLY (never invented)
    diagnosis = None
    m_diag = re.search(
        r"\b(?:diagnosis\s*(?:is|:)|impression\s*(?:is|:)|diagnosed\s+with|looks\s+like|appears\s+to\s+be|you\s+have)\s+([a-zA-Z0-9\s/-]{3,80})",
        text,
        re.IGNORECASE,
    )
    if m_diag:
        cand_diag = re.split(r"[.;,\n]|and\s+i\s+am", m_diag.group(1), maxsplit=1)[0].strip()
        if cand_diag and len(cand_diag) >= 3:
            diagnosis = cand_diag

    complaint_clauses = [
        cl
        for cl in clauses
        if not re.search(r"^(hello|hi|good\s+(morning|afternoon|evening)|namaste|namaskaram|how\s+are\s+you)\b", cl, re.I)
        and re.search(r"(?:pain|fever|cough|ache|cold|bukhar|pani|chuma|dard|vedana|problem|issue|since|days|divasam|suffering|vomit|chardi|dizzy|breath|weak|ksheenam|sugar|pressure|बुखार|खांसी|जुकाम|दर्द|दस्त|उल्टी|कमजोरी|चक्कर|പനി|ചുമ|തലവേദന|തൊണ്ടവേദന|വയറുവേദന|ക്ഷീണം)", cl, re.I)
    ]
    chief_complaint = None
    if complaint_clauses:
        chief_complaint = complaint_clauses[0][:220]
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
        r"paracetamol|paracemol|parasetamol|paracitamol|parasitamol|paracetemol|paracetmol|"
        r"para\s+set\s+a\s+mol\w*|para\s+seem\s+all|para\s+sita\s+mall|"
        r"dolo|dollo|crocin|azithromycin|azithromysin|azitromicin|amoxicillin|amoxycillin|amoxisilin|augmentin|augmentine|"
        r"amoxyclav|pantoprazole|pantaprazole|pantoprazol|pentoprazole|pan\s*40|"
        r"omeprazole|rabeprazole|cetirizine|cetrizine|setirizine|citrizine|levocetirizine|levocetrizine|"
        r"montair|montelukast|montelucast|ibuprofen|ibuprufen|combiflam|combiflame|"
        r"diclofenac|aceclofenac|metformin|metformine|glimepiride|amlodipine|amlodipin|telmisartan|telmisarton|"
        r"atorvastatin|rosuvastatin|ondansetron|ondansetrone|domperidone|domperidon|ors|electral|zinc|vitamin|calcium|"
        r"azithral|cefixime|cefixim|ciprofloxacin|ciprofloxasin|ofloxacin|"
        r"metronidazole|doxycycline|prednisolone|salbutamol|budesonide|thyroxine|eltroxin|calpol|"
        r"पैरासिटामोल|डोलो|एज़िथ्रोमाइसिन|अमोक्सिसिलिन|पैंटोप्राज़ोल|सेटिरिज़िन|मेटफॉर्मिन|आइबुप्रोफेन|कॉम्बिफ्लैम|"
        r"പാരസെറ്റമോൾ|ഡോളോ|അസിത്രോമൈസിൻ|അമോക്സിസിലിൻ|പാന്റോപ്രാസോൾ|സെറ്റിരിസിൻ|മെറ്റ്ഫോർമിൻ"
    )

    phonetic_drug_canonical = {
        "paracemol": "Paracetamol",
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
        "pan 40": "Pantoprazole",
    }

    hindi_drug_canonical = {
        "पैरासिटामोल": "Paracetamol",
        "डोलो": "Dolo",
        "एज़िथ्रोमाइसिन": "Azithromycin",
        "अमोक्सिसिलिन": "Amoxicillin",
        "पैंटोप्राज़ोल": "Pantoprazole",
        "सेटिरिज़िन": "Cetirizine",
        "मेटफॉर्मिन": "Metformin",
        "आइबुप्रोफेन": "Ibuprofen",
        "कॉम्बिफ्लैम": "Combiflam",
        "പാരസെറ്റമോൾ": "Paracetamol",
        "ഡോളോ": "Dolo",
        "അസിത്രോമൈസിൻ": "Azithromycin",
        "അമോക്സിസിലിൻ": "Amoxicillin",
        "പാന്റോപ്രാസോൾ": "Pantoprazole",
        "സെറ്റിരിസിൻ": "Cetirizine",
        "മെറ്റ്ഫോർമിൻ": "Metformin",
    }

    med_form_pattern = re.compile(
        r"\b(tablet|tablets|tab\.?|capsule|capsules|cap\.?|syrup|syp\.?|injection|inj\.?|drops?|ointment|cream|gel|inhaler)[,\s]+"
        r"([a-zA-Z][a-zA-Z0-9\-]*(?:\s+[a-zA-Z0-9\-]+){0,2}?)"
        r"(?:\s+(\d+(?:\.\d+)?[,\s]*(?:mg|mcg|g|ml|iu|%))|\s+(\d{2,4}))?"
        r"(?=[,\s]+(?:for|once|twice|thrice|one|two|three|four|daily|bd|od|tds|tid|qid|hs|sos|at|in|before|after|with|empty|\d+\s*(?:times|bar|baar|din)|khan[ei]|\d-\d-\d|morning|night|evening|subah|shaam|raat)|$|[,.।])",
        re.IGNORECASE,
    )

    named_drug_pattern = re.compile(
        rf"({known_drug_names})\s*[-]?\s*(\d+(?:\.\d+)?(?:[,\s]*(?:mg|mcg|g|ml|एमजी|मिग्रा))?)?",
        re.IGNORECASE,
    )

    stop_words = {
        "the", "this", "that", "for", "with", "after", "before", "and", "or",
        "one", "two", "three", "take", "medicine", "medication", "prescription",
    }

    for cl in clauses:
        cl_lower = cl.lower()
        clause_matched_names: set[str] = set()
        form_matches = list(med_form_pattern.finditer(cl))
        named_matches = list(named_drug_pattern.finditer(cl))

        # Build non-overlapping distinct drug slots (avoiding double-counting "Tablet X" and "X")
        distinct_spans: list[tuple[int, int]] = []
        for m_any in sorted(form_matches + named_matches, key=lambda x: (x.start(), -(x.end() - x.start()))):
            if any(s <= m_any.start() < e for s, e in distinct_spans):
                continue
            distinct_spans.append((m_any.start(), m_any.end()))
        slot_starts = [s for s, _ in distinct_spans]
        is_multi_drug_clause = len(slot_starts) >= 2

        def _regimen_slice(start_pos: int, match_end: int) -> str:
            """Isolate per-drug span whenever 2+ distinct medications share one sentence."""
            if not is_multi_drug_clause:
                return cl_lower
            later = [p for p in slot_starts if p >= match_end]
            end_pos = min(later) if later else len(cl_lower)
            return cl_lower[start_pos:end_pos]

        # Look for explicit form-prefixed medications first ("Tablet Paracetamol 500mg twice daily after food for 5 days")
        for m in form_matches:
            raw_form = m.group(1).lower().rstrip(".")
            raw_name = (m.group(2) or "").strip(" ,.-")
            # Strip trailing stop-words or dosage tokens absorbed into name
            name_tokens = [tok for tok in raw_name.split() if tok.lower() not in stop_words]
            if not name_tokens:
                continue
            med_name = " ".join(name_tokens)
            med_name = phonetic_drug_canonical.get(med_name.lower(), med_name)
            raw_dose = (m.group(3) or m.group(4) or "").strip()
            if not raw_dose:
                # Check if trailing token in med_name is numeric dosage like "Dolo 650"
                m_tail_dose = re.match(r"^(.*?)\s+(\d+(?:\.\d+)?\s*(?:mg|mcg|ml|g)?)$", med_name, re.I)
                if m_tail_dose:
                    med_name = m_tail_dose.group(1).strip()
                    raw_dose = m_tail_dose.group(2).strip()
            if raw_dose:
                raw_dose = re.sub(r"\s*,\s*", " ", raw_dose).strip()
            if raw_dose and raw_dose.isdigit():
                raw_dose = f"{raw_dose}mg"

            med_type = form_map.get(raw_form, "tablet")
            ctx_slice = _regimen_slice(m.start(), m.end())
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
                        "name": med_name.title() if med_name.islower() else med_name,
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

        # Fallback inside same clause for any additional/un-prefixed known drug with clinician verb or regimen
        is_allergy_or_stop = bool(
            re.search(r"\b(?:allergic|allergy|avoid|stop(?:ped)?|reaction|side\s*effect)\b", cl_lower)
        )
        has_prescribe_verb = bool(
            re.search(
                r"(?:\b(?:take|prescrib|start|give|advise|use|khana|lena|lein|lijiye|kazhikkuka|kudikkuka|edukkuka)\b|"
                r"टैबलेट|गोली|कैप्सूल|सिरप|दवा|लें|खाएं|पीएं|लीजिए|ഗുളിക|കഴിക്കുക|കുടിക്കുക|എടുക്കുക)",
                cl_lower,
            )
        )
        freq_label_cl, times_cl, timing_cl = _parse_frequency_and_times(cl_lower)
        rel_food_cl = _parse_relation_to_food(cl_lower)
        dur_cl = _parse_duration_days(cl_lower)
        has_regimen = bool(times_cl or dur_cl or rel_food_cl or clause_matched_names)
        if not is_allergy_or_stop and (has_prescribe_verb or has_regimen):
            for m2 in named_matches:
                raw_matched_name = (m2.group(1) or "").strip()
                med_name = hindi_drug_canonical.get(
                    raw_matched_name,
                    phonetic_drug_canonical.get(raw_matched_name.lower(), raw_matched_name),
                )
                if med_name.lower() in clause_matched_names:
                    continue
                raw_dose = re.sub(r"\s*,\s*", " ", (m2.group(2) or "")).strip().replace("एमजी", "mg").replace("मिग्रा", "mg")
                if raw_dose and raw_dose.isdigit():
                    raw_dose = f"{raw_dose}mg"

                ctx_slice = _regimen_slice(m2.start(), m2.end())
                freq_label_fb, times_fb, timing_fb = _parse_frequency_and_times(ctx_slice)
                rel_food_fb = _parse_relation_to_food(ctx_slice)
                dur_fb = _parse_duration_days(ctx_slice)

                if not has_prescribe_verb and not raw_dose and not (times_fb and dur_fb):
                    continue
                dose_norm = re.sub(r"\s+", "", raw_dose.lower())
                key = f"{med_name.lower()}|{dose_norm}"
                if key in seen_meds:
                    continue
                seen_meds.add(key)
                clause_matched_names.add(med_name.lower())
                medications.append(
                    {
                        "name": med_name.title() if med_name.isascii() else med_name,
                        "type": "syrup" if ("syrup" in ctx_slice or "सिरप" in ctx_slice) else "tablet",
                        "dosage": raw_dose or "As prescribed",
                        "frequency": freq_label_fb or "As prescribed",
                        "times_per_day": times_fb,
                        "timing": timing_fb,
                        "relation_to_food": rel_food_fb,
                        "duration_days": dur_fb,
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
        "vitals": {
            "weight_kg": weight_kg,
            "height_cm": height_cm,
            "bmi": None,
            "blood_pressure": bp,
            "pulse": pulse,
            "temperature": temp,
            "spo2": spo2,
        },
        "symptoms": {
            "chief_complaint": chief_complaint,
            "symptoms": found_symptoms or None,
            "history_of_present_illness": (
                f"{text[:5950].rsplit('.', 1)[0]}."
                if len(text) > 6000
                else (text if len(text) > 10 else None)
            ),
            "diagnosis": diagnosis,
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


_OLLAMA_CACHE: tuple[float, bool, Optional[str]] = (0.0, False, None)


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
                    preferred = getattr(settings, "OLLAMA_MODEL", None)
                    if preferred and preferred in models:
                        ok, model = True, preferred
                    elif models:
                        ok, model = True, models[0]
        except Exception:
            pass
    _OLLAMA_CACHE = (now, ok, model)
    return ok, model


class LLMService:
    """Service for structured extraction via Groq Cloud LLM (no hallucinations)."""

    def __init__(self) -> None:
        self.model = "llama-3.3-70b-versatile"
        self._client = None

    def _get_client(self):
        if self._client is None:
            if not settings.GROQ_API_KEY:
                raise ValueError("GROQ_API_KEY not configured")
            from groq import Groq

            self._client = Groq(api_key=settings.GROQ_API_KEY)
        return self._client

    async def extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 2,
    ) -> tuple[Optional[T], float]:
        """Extract structured JSON from Groq LLM, falling back cleanly to deterministic parser."""
        try:
            client = self._get_client()
            sys_msg = system_prompt or STRICT_CLINICAL_SYSTEM_PROMPT
            effective_prompt = prompt if len(prompt) <= 45000 else f"{prompt[:22000]}\n...\n{prompt[-22000:]}"
            for _ in range(max_retries):
                response = client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": sys_msg},
                        {"role": "user", "content": effective_prompt},
                    ],
                    temperature=temperature,
                    max_tokens=2048,
                    response_format={"type": "json_object"},
                )
                content = response.choices[0].message.content or ""
                data = self._parse_json(content)
                if data is not None:
                    validated = response_model.model_validate(data)
                    return validated, self._calculate_confidence(validated, data)
        except Exception as exc:
            logger.warning("Groq LLM unavailable (%s); falling back to deterministic clinical parser", exc)

        return await DeterministicClinicalParser().extract_json(prompt, response_model)

    def _parse_json(self, content: str) -> Optional[dict]:
        """Parse JSON cleanly from LLM output."""
        if not content:
            return None
        content = content.strip()
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", content, re.DOTALL)
            if m:
                try:
                    return json.loads(m.group())
                except json.JSONDecodeError:
                    return None
        return None

    def _calculate_confidence(self, validated: BaseModel, raw_data: dict) -> float:
        """Calculate heuristic confidence based on populated structured fields."""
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


class OllamaLLMService:
    """Optional local Ollama LLM service for offline structured clinical extraction."""

    def __init__(self, model_name: str):
        self.base_url = (settings.OLLAMA_BASE_URL or "http://localhost:11434").rstrip("/")
        self.model = model_name

    async def extract_json(
        self,
        prompt: str,
        response_model: Type[T],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_retries: int = 1,
    ) -> tuple[Optional[T], float]:
        sys_msg = system_prompt or STRICT_CLINICAL_SYSTEM_PROMPT
        effective_prompt = prompt if len(prompt) <= 24000 else f"{prompt[:12000]}\n...\n{prompt[-11500:]}"
        req_timeout = min(120.0, 25.0 + len(effective_prompt) / 500.0)
        try:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
                resp = await client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": sys_msg},
                            {"role": "user", "content": effective_prompt},
                        ],
                        "format": "json",
                        "stream": False,
                        "options": {"temperature": temperature},
                    },
                )
                if resp.status_code == 200:
                    content = resp.json().get("message", {}).get("content", "")
                    data = json.loads(content)
                    validated = response_model.model_validate(data)
                    return validated, 0.88
        except Exception as exc:
            logger.warning("Ollama extraction failed (%s); falling back to deterministic parser", exc)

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
        # Higher confidence if concrete items were actually captured
        has_content = any(
            v not in (None, [], {})
            for v in (section_data.values() if isinstance(section_data, dict) else [])
        )
        return validated, (0.86 if has_content else 0.7)


# Alias kept for test/import backwards compatibility
MockLLMService = DeterministicClinicalParser


async def get_llm_engine_status() -> dict[str, Any]:
    """Report active clinical extraction engine honestly without blocking event loop."""
    global _OLLAMA_CACHE
    if settings.GROQ_API_KEY:
        return {
            "extractor_engine": "groq-llama-3.3-70b-versatile",
            "ollama_available": False,
            "strict_no_suggestions": True,
        }
    now = time.monotonic()
    cached_ts, ok, model_name = _OLLAMA_CACHE
    if now - cached_ts >= 30.0:
        base = (getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434") or "").rstrip("/")
        ok, model_name = False, None
        if base:
            try:
                async with httpx.AsyncClient(timeout=0.15) as client:
                    resp = await client.get(f"{base}/api/tags")
                    if resp.status_code == 200:
                        models = [m.get("name") for m in resp.json().get("models", []) if m.get("name")]
                        preferred = getattr(settings, "OLLAMA_MODEL", None)
                        ok = bool(models)
                        model_name = preferred if (preferred and preferred in models) else (models[0] if models else None)
            except Exception:
                pass
        _OLLAMA_CACHE = (now, ok, model_name)

    if ok and model_name:
        return {
            "extractor_engine": f"ollama-{model_name}",
            "ollama_available": True,
            "ollama_model": model_name,
            "strict_no_suggestions": True,
        }
    return {
        "extractor_engine": "deterministic_clinical_parser",
        "ollama_available": False,
        "strict_no_suggestions": True,
    }


def get_llm_service() -> LLMService | OllamaLLMService | DeterministicClinicalParser:
    """Select best available clinical extraction engine cleanly."""
    if settings.GROQ_API_KEY:
        return LLMService()
    ok, model_name = _check_ollama_sync(timeout=0.25)
    if ok and model_name:
        return OllamaLLMService(model_name)
    return DeterministicClinicalParser()
