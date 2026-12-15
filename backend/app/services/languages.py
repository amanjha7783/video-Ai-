"""One set of language instructions for all student-facing AI outputs."""

LANGUAGES = {
    "hi": "Hindi in Devanagari",
    "en": "English",
    "bn": "Bengali",
    "mr": "Marathi",
    "gu": "Gujarati",
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
    "ur": "Urdu",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "zh": "Chinese",
    "ja": "Japanese",
    "ar": "Arabic",
    "pt": "Portuguese",
    "original": "the source language, keeping its original script",
    "auto": "the language requested in the question, otherwise the language of the question",
}

HINGLISH = (
    "Hinglish (Hindi written with the English alphabet). Use conversational Hindi grammar "
    "with English technical terms, like a bilingual Indian tutor. Write in Roman letters only. "
    "Never use Devanagari. Har explanation aur summary ko aasaan Hinglish mein likho. "
    "Keep names, numbers, code, formulas and citations unchanged."
)


def output_language(code: str) -> str:
    key = code.casefold().strip()
    return HINGLISH if key == "hinglish" else LANGUAGES.get(key, code)
