import re


_CATEGORY_PATTERNS = {
    "technical_sketch": (
        r"\btechnical\s+(?:flat\s+)?sketch(?:es)?\b",
        r"\bflat\s+(?:drawing|sketch)(?:es)?\b",
        r"\btechnical\s+drawing\b",
        r"\bgarment\s+sketch(?:es)?\b",
        r"\bfront\s*(?:and|&|/)\s*back\s+views?\b",
        r"\b(?:front|back|side)\s+view\b",
    ),
    "measurement_sheet": (
        r"\bmeasurements?\s+(?:sheet|chart|table|specification)\b",
        r"\bpoints?\s+of\s+measure(?:ment)?\b",
        r"\b(?:neck|chest|waist|hips?|shoulder|sleeve|bicep|wrist|inseam|outseam)"
        r"\s*(?:length|width)?\s*[:=|\-]?\s*\d+(?:\.\d+)?\b",
    ),
    "grading": (
        r"\bsize\s+grading\b",
        r"\bgrading\b",
        r"\bgrade\s+rules?\b",
        r"\bgrade\s+increments?\b",
        r"\bsize\s+(?:range|break|chart)\b",
    ),
    "fabric_specification": (
        r"\bfabric\s+(?:specification|composition|content|details?)\b",
        r"\b(?:fiber|fibre)\s+content\b",
        r"\b(?:shell|lining)\s+fabric\b",
        r"\bmain\s+fabric\b",
        r"\b\d+\s*gsm\b",
        r"\bcomposition\s*[:=]\s*(?:\d+(?:\.\d+)?\s*%\s*)?"
        r"(?:cotton|polyester|nylon|linen|wool|elastane|spandex|viscose|"
        r"rayon|acrylic)\b",
        r"\bweave\s*[:=]\s*(?:plain|twill|satin|jersey|rib|poplin)\b",
    ),
    "construction": (
        r"\bconstruction\b",
        r"\b(?:collar|cuffs?|plackets?|hems?|pockets?)\s+(?:details?|construction)\b",
        r"\bcollar\s+and\s+cuffs?\s+details?\b",
        r"\bseam\s+allowance\b",
        r"\bassembly\s+instructions?\b",
    ),
    "stitch_details": (
        r"\bstitch(?:ing|es)?\b",
        r"\btopstitch(?:ing)?\b",
        r"\b(?:overlock|coverstitch|lockstitch)\b",
        r"\bstitches?\s+per\s+inch\b",
        r"\bspi\b",
        r"\bneedle\s+(?:type|size)\b",
    ),
    "trims": (
        r"\btrims?\b",
        r"\bbuttons?\b",
        r"\bzip(?:per)?s?\b",
        r"\bsnaps?\b",
        r"\brivets?\b",
        r"\bbuckles?\b",
        r"\b(?:hook\s*(?:and|&)\s*eye|eyelets?)\b",
    ),
    "colorways": (
        r"\bcolou?rways?\b",
        r"\bcolou?r\s+(?:variations?|options?|code|palette)\b",
        r"\bpantone\b",
        r"\bcolou?r\s*:\s*[a-z]",
        r"\bshade\s+(?:name|code)\b",
    ),
}

_COMPILED_PATTERNS = {
    label: tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)
    for label, patterns in _CATEGORY_PATTERNS.items()
}


def classify_document_text(text: str) -> list[dict[str, str | float]]:
    """Classify one document unit using local text evidence.

    Confidence is a heuristic evidence score, not a calibrated probability.
    """
    classifications = []

    for label, patterns in _COMPILED_PATTERNS.items():
        evidence_count = sum(pattern.search(text) is not None for pattern in patterns)
        if evidence_count:
            confidence = min(0.45 + 0.15 * evidence_count, 0.95)
            classifications.append({
                "label": label,
                "confidence": round(confidence, 2),
            })

    if not classifications:
        return [{"label": "unrecognized", "confidence": 0.0}]

    return classifications
