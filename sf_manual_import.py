"""
sf_manual_import.py - Import semi-manuel scoring.fit (depuis des fichiers JSON)

L'API scoring.fit répond 403 à nos scripts : ce mode ne fait AUCUN appel à
leur API. Les pages JSON sont enregistrées à la main depuis un navigateur,
puis lues ici.

Usage :
  python sf_manual_import.py                     → simulation sur sf_manual/*.json
  python sf_manual_import.py --run               → création des brouillons WP
  python sf_manual_import.py page1.json --run    → fichiers précis
  --avec-logos : télécharge les logos (iconLink) comme image à la une

Exclusions par _id : sf_exclusions.json. Pays acceptés : config.py (un online sans pays passe).
Les champs absents de la liste (description, prix, organisateur…) restent vides.
Les heures absentes prennent 09:00 / 18:00, convention des imports du site.
"""

import sys, json
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote

import daily_import as d
import dedup
from config import ALLOWED_COUNTRIES, country_allowed   # pays acceptés : voir config.py

RUN        = "--run" in sys.argv
WITH_LOGOS = "--avec-logos" in sys.argv
_HERE      = Path(__file__).parent
INPUT_DIR  = _HERE / "sf_manual"
CC_RESULTS = _HERE / "cc_import_results.json"
EXCLUSIONS = _HERE / "sf_exclusions.json"
ALERT_SIMILARITY = 0.85  # alerte doublon CC : nom proche ET même date ET même ville
MIN_DAYS_AHEAD   = 2     # début passé, aujourd'hui ou sous 2 jours : écarté


def read_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def load_events(paths: list[Path]) -> list[dict]:
    seen, events = set(), []
    for path in paths:
        data = read_json(path, [])
        items = data if isinstance(data, list) else data.get("data")
        if not isinstance(items, list):
            d.log.warning(f"  [fichier ignoré] {path.name} : pas une liste d'événements")
            continue
        for comp in items:
            if comp.get("_id") and comp["_id"] not in seen:
                seen.add(comp["_id"])
                events.append(comp)
    return events


def dmy(node: dict | None) -> str:
    """'DD/MM/YYYY' depuis date.start/end (champ day, sinon date de l'ISO)."""
    node = node or {}
    if node.get("day"):
        return node["day"]
    iso = node.get("iso") or ""
    return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%d/%m/%Y") if iso else ""


def iso_day(day_dmy: str) -> str:
    return datetime.strptime(day_dmy, "%d/%m/%Y").date().isoformat() if day_dmy else ""


def as_detail(comp: dict) -> dict:
    """Reconstitue la structure attendue par build_post à partir de la liste."""
    dates = comp.get("date") or {}
    ev    = comp.get("_event") or {}
    return {
        "leaderboard": {
            "date": {k: {"day": dmy(dates.get(k)), "hour": (dates.get(k) or {}).get("hour", "")}
                     for k in ("start", "end")},
            "buttonLink": comp.get("buttonLink") or {},
            "type": comp.get("type"),
            "divisions": comp.get("divisions") or [],
        },
        "presentation": {"location": ev.get("location") or "",
                         "country": ev.get("country") or ""},
    }


def build(comp: dict, detail: dict, slug: str) -> dict:
    payload  = d.build_post(comp, detail, slug)
    meta     = payload["meta"]
    category = (comp.get("_event") or {}).get("category") or ""
    source   = (comp.get("buttonLink") or {}).get("url") or ""
    if source:   # un '#' ou '?' brut dans le slug casserait le lien d'inscription
        meta["ova_mb_event_ticket_external_link"] = f"https://scoring.fit/{quote(source, safe='-_.~()')}"
    # Rien de deviné : type d'après la catégorie source, catégories d'après les divisions
    type_key = {"Hybrid Race": "hyrox", "Functional Fitness": "crossfit"}.get(category)
    payload["event_type"] = [d.TYPE_TAX[type_key]] if type_key else []
    if not detail["leaderboard"]["divisions"]:
        payload["event_cat"] = []
    meta["ova_mb_event_name_organizer"] = ""
    return payload


def describe_cc(title: str, date_debut: str, ville: str, cc_entries: list[dict]) -> str:
    mine = d.to_slug(title)
    scored = sorted(((SequenceMatcher(None, mine, d.to_slug(e["title"])).ratio(), e)
                     for e in cc_entries), key=lambda s: s[0], reverse=True)
    close = [(s, e) for s, e in scored if s >= ALERT_SIMILARITY]
    for score, e in close:
        if (date_debut and ville and e.get("date_debut") == date_debut
                and dedup.normalize_city(e.get("ville")) == dedup.normalize_city(ville)):
            return f"⚠️ DOUBLON PROBABLE « {e['title']} » (similarité {score:.2f}, même date, même ville)"
    # Nom très proche mais l'historique CC ancien n'a ni date ni ville : signalé sans alerte
    for score, e in close:
        if not (e.get("date_debut") and e.get("ville") and date_debut and ville):
            return f"pas d'alerte (nom proche « {e['title']} » {score:.2f}, date/ville non comparables)"
    return "pas d'alerte"


def main() -> None:
    d.DRY_RUN = not RUN
    paths = [Path(a) for a in sys.argv[1:] if not a.startswith("--")]
    paths = paths or sorted(INPUT_DIR.glob("*.json"))
    if not paths:
        d.log.error(f"Aucun fichier JSON. Enregistrez les pages dans {INPUT_DIR}")
        sys.exit(1)

    events = load_events(paths)
    d.log.info(f"▶ Import semi-manuel scoring.fit — {len(events)} événements, DRY_RUN={d.DRY_RUN}")

    excluded = read_json(EXCLUSIONS, {}).get("exclusions", {})
    results  = read_json(d.RESULTS_FILE, [])
    slugs    = {r["slug"] for r in results if r.get("action") in ("created", "existing")}
    slugs   |= d.fetch_wp_slugs()
    sf_index = dedup.index_by_title(results, d.normalize_title)
    cc = [r for r in read_json(CC_RESULTS, [])
          if r.get("action") in ("created", "existing") and r.get("title")]
    cc_index = dedup.index_by_title(cc, d.normalize_title)

    new, stats, skipped_country = [], {}, []
    def count(key):
        stats[key] = stats.get(key, 0) + 1

    for comp in events:
        title  = (comp.get("name") or "").strip()
        if comp["_id"] in excluded:
            d.log.info(f"  [exclu par _id] {title}")
            count("exclus"); continue

        detail = as_detail(comp)
        pres   = detail["presentation"]
        start  = detail["leaderboard"]["date"]["start"]["day"]
        end    = detail["leaderboard"]["date"]["end"]["day"] or start
        slug   = d.make_slug(comp)
        norm   = d.normalize_title(title)
        date_debut = iso_day(start)
        ville      = dedup.city_from_location(pres["location"])

        if date_debut and date.fromisoformat(date_debut) <= date.today() + timedelta(days=MIN_DAYS_AHEAD):
            count("passés ou sous 2 jours"); continue
        if not country_allowed(pres["country"], comp.get("type")):
            online = " | online" if comp.get("type") == "online" else ""
            skipped_country.append(f"{title} — pays : {pres['country'].strip() or '[absent]'}{online} "
                                   f"| début : {start or '[inconnu]'} | _id : {comp['_id']}")
            count("écartés (pays)"); continue
        if slug in slugs or dedup.find_duplicate(sf_index, norm, date_debut, ville):
            count("déjà importés"); continue
        twin = dedup.find_duplicate(cc_index, norm, date_debut, ville)
        if twin:
            d.log.info(f"  [écarté : même nom sur Competition Corner] {title} ({start}) "
                       f"↔ cc_id={twin.get('cc_id')} date={twin.get('date_debut') or '[inconnue]'}")
            count("doublons CC"); continue
        if d._is_internal(title):
            d.log.info(f"  [écarté : interne d'après le nom] {title}")
            count("internes"); continue

        payload = build(comp, detail, slug)
        entry = {"slug": slug, "title": title, "action": "created",
                 "event_number": comp.get("eventNumber"),
                 "date_debut": date_debut, "ville": ville}
        sf_index.setdefault(norm, []).append(entry)
        place = ville or f"[ville non identifiée] {pres['location'] or '[lieu absent]'}"
        if comp.get("type") == "online":
            place += " | ONLINE" + ("" if pres["country"].strip() else " (sans pays)")
        d.log.info(f"  [NEW] {title}\n"
                   f"        dates : {start or '[inconnue]'} → {end or '[inconnue]'} | ville : {place}\n"
                   f"        Competition Corner : {describe_cc(title, date_debut, ville, cc)}\n"
                   f"        _id : {comp['_id']} | {payload['meta']['ova_mb_event_ticket_external_link']}")
        if not RUN:
            count("à créer"); continue

        try:
            wp_id = int(d.wp_rest("post", "events", json=payload)["id"])
        except Exception as e:
            d.log.error(f"    [ERR] {e}")
            count("erreurs"); continue
        new.append({"wp_id": wp_id, **entry})
        d.RESULTS_FILE.write_text(json.dumps(results + new, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
        count("créés")

        d.enrich_post(wp_id, detail, title, comp.get("iconLink") if WITH_LOGOS else "", slug)
        ev = comp.get("_event") or {}
        if ev.get("latitude") and ev.get("longitude"):
            try:
                d.wp_rest("patch", f"events/{wp_id}", json={"meta": {
                    "ova_mb_event_map_lat": str(ev["latitude"]),
                    "ova_mb_event_map_lng": str(ev["longitude"])}})
            except Exception as e:
                d.log.warning(f"    [coordonnées] {e}")

    if skipped_country:
        d.log.info(f"— écartés (pays) : {len(skipped_country)} (non créés ; pays acceptés : "
                   f"{', '.join(sorted(ALLOWED_COUNTRIES))})")
        for line in skipped_country:
            d.log.info(f"  [écarté (pays)] {line}")
    d.log.info(f"✅ Terminé : {stats}")
    if new:
        d.log.info("Pensez à purger LiteSpeed Cache et à commiter import_results.json.")


if __name__ == "__main__":
    main()
