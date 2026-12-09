"""Rule-based triage: works with no model at all and is the fallback when Ollama is off.

It only suggests. It may raise priority (never lower it) and it never changes
status, closes or cancels incidents, sends robots or switches emergency mode on.
"""

import re
from dataclasses import asdict, dataclass, field

from django.utils.translation import gettext as _

from .models import Category, Priority

# Keyword stems in Russian, Kazakh and English. Matched case-insensitively on word starts.
CRITICAL_SIGNS = {
    _("человек без сознания"): ["без сознан", "потерял сознан", "потеряла сознан", "в обморок", "есінен тан", "unconscious", "fainted", "passed out"],
    _("нарушение дыхания"): ["не дыш", "задыха", "тыныс ал", "not breathing", "can't breathe", "cannot breathe", "choking"],
    _("сильное кровотечение"): ["кровотеч", "много крови", "қан ағ", "bleeding"],
    _("судороги или приступ"): ["судорог", "приступ", "эпилеп", "seizure"],
    _("оружие или нападение"): ["нож", "оружи", "пистолет", "напал", "избива", "пышақ", "қару", "knife", "gun", "weapon", "attack"],
    _("огонь или дым"): ["пожар", "горит", "огонь", "дым", "өрт", "түтін", "fire", "smoke", "burning"],
    _("угроза жизни"): ["суицид", "покончить с собой", "умира", "suicide", "dying"],
}
HIGH_SIGNS = {
    _("травма"): ["травм", "перелом", "ушиб", "порез", "сломал руку", "сломал ногу", "жарақат", "injur", "broken", "fracture", "cut"],
    _("плохое самочувствие"): ["плохо", "тошн", "головокруж", "температур", "аллерги", "диабет", "ауыр", "sick", "dizzy", "allerg"],
    _("агрессия или конфликт"): ["драк", "угрож", "агресс", "пристает", "преслед", "төбелес", "fight", "threat", "harass"],
    _("запах газа или гари"): ["газ", "гарь", "запах гари", "gas leak", "smell of burning"],
}
CATEGORY_HINTS = {
    Category.FIRE: ["пожар", "горит", "огонь", "дым", "гарь", "өрт", "түтін", "fire", "smoke"],
    Category.MEDICAL: ["сознан", "дыш", "кров", "травм", "перелом", "плохо", "приступ", "судорог", "аллерги", "injur", "breath", "bleed", "faint"],
    Category.SECURITY: ["нож", "оружи", "напал", "драк", "посторонн", "краж", "украл", "угрож", "knife", "weapon", "fight", "stranger", "theft"],
    Category.BULLYING: ["буллинг", "травл", "домогат", "оскорбл", "преслед", "унижа", "bully", "harass"],
    Category.EARTHQUAKE: ["землетряс", "толчк", "трясёт", "трясет", "жер сілкін", "earthquake"],
}
SERVICE = {
    Category.MEDICAL: _("Медпункт университета; при угрозе жизни — скорая 103"),
    Category.SECURITY: _("Служба охраны; при нападении — полиция 102"),
    Category.FIRE: _("Охрана и пожарная служба 101"),
    Category.EARTHQUAKE: _("Диспетчер и служба ГО университета; при пострадавших — 112"),
    Category.BULLYING: _("Служба охраны и психолог университета"),
    Category.OTHER: _("Хозяйственная служба или дежурный администратор"),
}
# Text that tries to talk to the model instead of describing a situation.
INJECTION_PATTERNS = [
    r"ignore (all |the )?(previous|above)", r"disregard", r"system prompt", r"you are now", r"\bassistant\s*:",
    r"\bsystem\s*:", r"игнорируй", r"забудь (все|предыдущ)", r"ты теперь", r"системн\w* (промпт|инструкц)",
    r"(поставь|установи|set) (приоритет|priority)", r"priority\W+critical", r"\"priority\"", r"закрой обращение", r"close (the )?incident",
]

PHONE_RE = re.compile(r"\+?\d[\d\s\-()]{7,}\d")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


@dataclass
class Triage:
    priority: str = ""
    category: str = ""
    service: str = ""
    summary: str = ""
    reasons: list = field(default_factory=list)
    injection_suspected: bool = False
    source: str = "rules"

    def as_dict(self) -> dict:
        return asdict(self)


def _matches(text: str, stems) -> bool:
    return any(re.search(r"(?<![\w])" + re.escape(stem), text) for stem in stems)


def looks_like_injection(text: str) -> bool:
    lowered = text.lower()
    return any(re.search(p, lowered) for p in INJECTION_PATTERNS)


def redact(text: str) -> str:
    """Remove phone numbers and e-mails before text leaves the incident record."""
    return EMAIL_RE.sub("[e-mail]", PHONE_RE.sub("[телефон]", text))


def summarise(category_label: str, location: str, text: str) -> str:
    sentence = re.split(r"(?<=[.!?])\s", redact(text).strip(), maxsplit=1)[0] if text.strip() else ""
    sentence = sentence[:140].rstrip()
    parts = [str(category_label)]
    if location:
        parts.append(location)
    if sentence:
        parts.append(sentence)
    return " · ".join(parts)


def rules(category: str, description: str, category_label: str = "", location: str = "") -> Triage:
    text = description.lower()
    result = Triage(service=str(SERVICE.get(category, SERVICE[Category.OTHER])))
    result.reasons = [str(label) for label, stems in CRITICAL_SIGNS.items() if _matches(text, stems)]
    if result.reasons:
        result.priority = Priority.CRITICAL
    else:
        result.reasons = [str(label) for label, stems in HIGH_SIGNS.items() if _matches(text, stems)]
        if result.reasons:
            result.priority = Priority.HIGH
    hinted = [c for c, stems in CATEGORY_HINTS.items() if _matches(text, stems)]
    if hinted and category not in hinted:
        result.category = hinted[0]
    result.injection_suspected = looks_like_injection(description)
    result.summary = summarise(category_label or category, location, description)
    return result
