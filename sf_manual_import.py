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

Les champs absents de la liste (description, prix, divisions) restent vides.
"""

import sys, json, re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

import daily_import as d

RUN        = "--run" in sys.argv
WITH_LOGOS = "--avec-logos" in sys.argv
INPUT_DIR  = Path(__file__).parent / "sf_manual"
CC_RESULTS = Path(__file__).parent / "cc_import_results.json"


def load_events(paths: list[Path]) -> list[dict]:
    seen, events = set(), []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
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
    category = (comp.get("_event") or {}).get("category") or ""
    name     = comp.get("name") or ""
    source   = (comp.get("buttonLink") or {}).get("url") or ""
    if source:   # un '#' ou '?' brut dans le slug casserait le lien d'inscription
        link = f"https://scoring.fit/{quote(source, safe='-_.~()')}"
        payload["meta"]["ova_mb_event_ticket_external_link"] = link
    if category == "Hybrid Race" or d._is_hyrox(name):
        payload["event_type"] = [d.TYPE_TAX["hyrox"]]
    elif category == "Functional Fitness":
        payload["event_type"] = [d.TYPE_TAX["crossfit"]]
    else:
        payload["event_type"] = []
    # Sans divisions ni taille d'équipe dans le nom, on ne devine pas la catégorie
    if not detail["leaderboard"]["divisions"] and not re.search(r"team[- _]?\d", name, re.I):
        payload["event_cat"] = []
    return payload


def main() -> None:
    d.DRY_RUN = not RUN
    paths = [Path(a) for a in sys.argv[1:] if not a.startswith("--")]
    paths = paths or sorted(INPUT_DIR.glob("*.json"))
    if not paths:
        d.log.error(f"Aucun fichier JSON. Enregistrez les pages dans {INPUT_DIR}")
        sys.exit(1)

    events = load_events(paths)
    d.log.info(f"▶ Import semi-manuel scoring.fit — {len(events)} événements, DRY_RUN={d.DRY_RUN}")

    results = json.loads(d.RESULTS_FILE.read_text(encoding="utf-8")) if d.RESULTS_FILE.exists() else []
    known = [r for r in results if r.get("action") in ("created", "existing")]
    slugs  = {r["slug"] for r in known} | d.fetch_wp_slugs()
    titles = {d.normalize_title(r["title"]) for r in known}
    cc = json.loads(CC_RESULTS.read_text(encoding="utf-8")) if CC_RESULTS.exists() else []
    cc_titles = {d.normalize_title(r["title"]) for r in cc
                 if r.get("action") in ("created", "existing")}

    new, stats = [], {}
    def count(key):
        stats[key] = stats.get(key, 0) + 1

    for comp in events:
        title  = (comp.get("name") or "").strip()
        detail = as_detail(comp)
        pres   = detail["presentation"]
        end    = detail["leaderboard"]["date"]["end"]["day"] or detail["leaderboard"]["date"]["start"]["day"]
        slug   = d.make_slug(comp)
        norm   = d.normalize_title(title)

        if pres["country"] not in d.COUNTRIES_FILTER and comp.get("type") != "online":
            count("hors pays"); continue
        if end and datetime.strptime(end, "%d/%m/%Y").date() < date.today():
            count("passés"); continue
        if slug in slugs or norm in titles:
            count("déjà importés"); continue
        if norm in cc_titles:
            d.log.info(f"  [doublon probable Competition Corner] {title}")
            count("doublons CC"); continue
        if d._is_internal(title):
            count("internes"); continue

        payload = build(comp, detail, slug)
        titles.add(norm)
        d.log.info(f"  [NEW] {title} — {detail['leaderboard']['date']['start']['day']} — "
                   f"{pres['location'] or '[lieu absent]'} — {payload['meta']['ova_mb_event_ticket_external_link']}")
        if not RUN:
            count("à créer"); continue

        try:
            wp_id = int(d.wp_rest("post", "events", json=payload)["id"])
        except Exception as e:
            d.log.error(f"    [ERR] {e}")
            count("erreurs"); continue
        new.append({"wp_id": wp_id, "slug": slug, "title": title,
                    "action": "created", "event_number": comp.get("eventNumber")})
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

    d.log.info(f"✅ Terminé : {stats}")
    if new:
        d.log.info("Pensez à purger LiteSpeed Cache et à commiter import_results.json.")


if __name__ == "__main__":
    main()
