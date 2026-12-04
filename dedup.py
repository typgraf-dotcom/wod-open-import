"""Dédoublonnage croisé des imports : nom normalisé + date de début + ville."""
import re, unicodedata

_POSTAL_CITY = re.compile(r"(?:[FB]-|CH-)?\d{4,5}\s+(\D+)")
_STREET = re.compile(r"\d|\b(rue|avenue|av|chemin|route|rte|all|allée|boulevard|bd|impasse|place|za|zi)\b", re.I)


def _plain(text: str) -> str:
    nfkd = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in nfkd if unicodedata.category(c) != "Mn")


def normalize_city(city: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _plain(city))


def city_from_location(location: str) -> str:
    """Ville tirée d'une adresse scoring.fit, ou '' si elle n'est pas explicite."""
    parts = [p.strip() for p in (location or "").split(",") if p.strip()]
    for part in parts:
        m = _POSTAL_CITY.fullmatch(part)
        if m:
            return re.sub(r"\s+cedex.*$", "", m.group(1), flags=re.I).strip()
    # Format "Ville, Ville, Département, France"
    if len(parts) > 1 and parts[0].lower() == parts[1].lower() and not _STREET.search(parts[0]):
        return parts[0]
    return ""


def same_event(entry: dict, date_debut: str, ville: str) -> bool:
    """Pour deux événements de même nom normalisé : distincts seulement si la
    date ou la ville sont connues des deux côtés ET différentes. Les anciennes
    entrées d'historique (sans date ni ville) restent comparées sur le nom."""
    if entry.get("date_debut") and date_debut and entry["date_debut"] != date_debut:
        return False
    if entry.get("ville") and ville and normalize_city(entry["ville"]) != normalize_city(ville):
        return False
    return True


def index_by_title(entries: list[dict], normalize) -> dict[str, list[dict]]:
    index: dict[str, list[dict]] = {}
    for entry in entries:
        if entry.get("action") in ("created", "existing") and entry.get("title"):
            index.setdefault(normalize(entry["title"]), []).append(entry)
    return index


def find_duplicate(index: dict, norm_title: str, date_debut: str, ville: str) -> dict | None:
    return next((e for e in index.get(norm_title, []) if same_event(e, date_debut, ville)), None)
