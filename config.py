"""Configuration partagée des imports scoring.fit (daily_import.py, sf_manual_import.py)."""

# Pays acceptés d'après le champ « country » de scoring.fit (nom, pas code ISO).
# Comparaison insensible à la casse et aux espaces : ajouter ici en minuscules.
# (cc_import.py filtre sur les codes ISO de Competition Corner : COUNTRIES_FILTER = FR/BE/CH.)
ALLOWED_COUNTRIES = {"france", "suisse", "switzerland", "belgique", "belgium"}


def country_allowed(country: str | None, event_type: str | None = None) -> bool:
    """Pays accepté ? Un événement « online » SANS pays est accepté (quasi toujours
    francophone) ; un online avec un pays hors liste est écarté, comme les autres."""
    key = (country or "").strip().lower()
    if not key:
        return (event_type or "") == "online"
    return key in ALLOWED_COUNTRIES
