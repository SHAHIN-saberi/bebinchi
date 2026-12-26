#!/usr/bin/env python3
"""Expand and enrich Bebinchi's catalogue from legal open sources.

Sources (strictly respecting PROJECT_SPEC.md & data-source guidelines):
  1. Existing local Wikidata snapshot (`datasets/raw/wikidata/catalog_seed.csv`).
  2. Top popular MovieLens 25M works joined via `wdt:P345` (IMDb ID on Wikidata
     CC0 only — zero IMDb or TMDB scraping or content ingestion).
  3. Wikidata CC0 SPARQL properties: fa/en labels & descriptions, P577 & P580
     dates, P2047 runtime, P136 genres, P57/P161/P725 people (fa+en), P18 image,
     and official age certifications (MPA/BBFC/ACB/EIRIN/FSK/JMK).
  4. Wikipedia REST API (CC BY-SA): Persian & English extracts + fallback thumbnails.
  5. TVmaze API (CC BY-SA): series metadata, genres & posters via IMDb lookup.
  6. AniList GraphQL API: animation/anime metadata, genres & cover images.
  7. Local `data/raw/ml-25m/movies.csv`: MovieLens genre taxonomy crosswalk.

All posters are cached locally under `data/posters/<uuid>.(jpg|png|webp)` so
the browser never makes third-party requests (§16.10).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.catalog.taxonomy import age as age_taxonomy
from apps.api.catalog.taxonomy import genres as genre_taxonomy
from apps.api.catalog.taxonomy import media as media_taxonomy
from scripts import enrich_wikidata, import_catalogue

WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
USER_AGENT = "BebinchiAcademicRecommender/1.0 (https://github.com/SHAHIN-saberi/bebinchi)"
CACHE_DIR = ROOT / "data" / "cache" / "enrichment"
POSTER_DIR = ROOT / "data" / "posters"

# Extended Wikidata genre QID -> canonical Bebinchi core genre key
EXTENDED_GENRE_QIDS: dict[str, str | None] = {
    **import_catalogue.WIKIDATA_GENRE_QIDS,
    "Q157394": "fantasy",       # fantasy film
    "Q319221": "adventure",     # adventure film
    "Q188473": "action",        # action film
    "Q9335576": "comedy",       # comedy television series
    "Q1366112": "drama",        # drama television series
    "Q56064758": "adventure",   # adventure television series
    "Q15712918": "adventure",   # adventure anime and manga
    "Q5366020": "science_fiction",
    "Q15637301": "fantasy",     # fantasy anime and manga
    "Q140472311": "science_fiction",
    "Q98526245": "fantasy",     # fantasy television series
    "Q343782": "action",        # action television series
    "Q471839": "science_fiction",
    "Q2484376": "action",
    "Q859369": "comedy",        # comedy drama (plus drama handled in label map)
    "Q226730": None,            # silent film (format)
    "Q2143665": "comedy",       # children's film (also mapped via MovieLens)
    "Q1273568": "comedy",       # children's television series
    "Q663106": "comedy",        # romantic comedy
    "Q860626": "romance",       # romance film
    "Q12737077": None,          # occupation/noise
    "Q1535153": "drama",        # teen drama
    "Q1999690": "drama",        # melodrama
    "Q20442589": "comedy",      # sitcom
    "Q5398426": None,           # television series medium
    "Q506240": None,            # television film medium
    "Q24856": None,             # film series
    "Q1341051": "crime",        # mystery/crime fiction
    "Q1200678": "mystery",      # mystery film
    "Q1146335": "horror",       # slasher / horror
    "Q1342372": "drama",        # historical drama
    "Q1259759": "documentary",  # miniseries / doc
    "Q1190039": "thriller",     # suspense
    "Q1054574": "romance",
    "Q959790": "crime",         # crime film
    "Q182015": "thriller",      # thriller
    "Q200092": "horror",        # horror film
    "Q622291": "war",           # war film
    "Q52162262": "animation",
    "Q1107": "animation",
}

EXTENDED_GENRE_LABELS: dict[str, tuple[str, ...]] = {
    "action": ("action",),
    "adventure": ("adventure",),
    "animation": ("animation",),
    "comedy": ("comedy",),
    "comedy drama": ("comedy", "drama"),
    "romantic comedy": ("romance", "comedy"),
    "romantic drama": ("romance", "drama"),
    "crime": ("crime",),
    "detective": ("mystery",),
    "documentary": ("documentary",),
    "drama": ("drama",),
    "fantasy": ("fantasy",),
    "horror": ("horror",),
    "mystery": ("mystery",),
    "romance": ("romance",),
    "science fiction": ("science_fiction",),
    "sci-fi": ("science_fiction",),
    "thriller": ("thriller",),
    "suspense": ("thriller",),
    "supernatural": ("supernatural",),
    "psychological": ("psychological",),
    "sports": ("sports",),
    "musical": ("musical",),
    "music": ("musical",),
    "war": ("war",),
    "western": ("western",),
    "slice of life": ("slice_of_life",),
    "mecha": ("mecha",),
    "historical": ("historical",),
    "family": ("family",),
    "children": ("family",),
    "film-noir": ("noir",),
    "noir": ("noir",),
}

# Full official age label crosswalk complementing scripts/enrich_wikidata.py
FULL_AGE_CROSSWALK: dict[tuple[str, str], tuple[int, str]] = {
    **enrich_wikidata.AGE_LABEL_CROSSWALK,
    ("MPA", "G"): (0, "0+"),
    ("MPA", "PG"): (6, "6+"),
    ("MPA", "PG-13"): (13, "12+"),
    ("MPA", "R"): (17, "16+"),
    ("MPA", "NC-17"): (18, "18+"),
    ("MPA", "TV-Y"): (0, "0+"),
    ("MPA", "TV-Y7"): (7, "6+"),
    ("MPA", "TV-G"): (0, "0+"),
    ("MPA", "TV-PG"): (10, "6+"),
    ("MPA", "TV-14"): (14, "12+"),
    ("MPA", "TV-MA"): (18, "18+"),
    ("BBFC", "U"): (0, "0+"),
    ("BBFC", "PG"): (8, "6+"),
    ("BBFC", "12"): (12, "12+"),
    ("BBFC", "12A"): (12, "12+"),
    ("BBFC", "15"): (16, "16+"),
    ("BBFC", "18"): (18, "18+"),
    ("ACB", "G"): (0, "0+"),
    ("ACB", "PG"): (8, "6+"),
    ("ACB", "M"): (15, "12+"),
    ("ACB", "MA15+"): (16, "16+"),
    ("ACB", "MA 15+"): (16, "16+"),
    ("ACB", "R18+"): (18, "18+"),
    ("ACB", "R 18+"): (18, "18+"),
    ("EIRIN", "G"): (0, "0+"),
    ("EIRIN", "PG12"): (12, "12+"),
    ("EIRIN", "PG-12"): (12, "12+"),
    ("EIRIN", "R15+"): (16, "16+"),
    ("EIRIN", "R18+"): (18, "18+"),
    ("FSK", "0"): (0, "0+"),
    ("FSK", "FSK 0"): (0, "0+"),
    ("FSK", "6"): (6, "6+"),
    ("FSK", "FSK 6"): (6, "6+"),
    ("FSK", "12"): (12, "12+"),
    ("FSK", "FSK 12"): (12, "12+"),
    ("FSK", "16"): (16, "16+"),
    ("FSK", "FSK 16"): (16, "16+"),
    ("FSK", "18"): (18, "18+"),
    ("FSK", "FSK 18"): (18, "18+"),
}

# Conservative genre -> mood baseline mapping when source does not carry explicit mood tags
GENRE_TO_MOODS: dict[str, list[str]] = {
    "thriller": ["tense"],
    "mystery": ["tense", "dark"],
    "horror": ["dark", "visceral"],
    "crime": ["tense", "dark"],
    "drama": ["melancholic"],
    "war": ["melancholic", "visceral"],
    "romance": ["warm", "hopeful"],
    "comedy": ["playful", "warm"],
    "musical": ["playful", "hopeful"],
    "adventure": ["hopeful", "playful"],
    "fantasy": ["dreamlike", "hopeful"],
    "science_fiction": ["dreamlike", "tense"],
    "psychological": ["tense", "dark"],
    "supernatural": ["dark", "dreamlike"],
    "action": ["visceral", "tense"],
    "sports": ["hopeful"],
    "documentary": ["hopeful"],
    "western": ["visceral"],
}

QID_RE = re.compile(r"^Q\d+$")
WHITESPACE_RE = re.compile(r"\s+")


def qid_of(uri_or_val: str | None) -> str:
    if not uri_or_val:
        return ""
    part = str(uri_or_val).strip().rsplit("/", 1)[-1]
    return part if QID_RE.match(part) else ""


def http_json(url: str, *, method: str = "GET", data: bytes | None = None,
              headers: dict[str, str] | None = None, timeout: int = 35,
              retries: int = 3) -> Any:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None
        except Exception:
            if attempt < retries - 1:
                time.sleep(1.2 * (attempt + 1))
                continue
            return None
    return None


def sparql_query(query: str) -> list[dict]:
    encoded = urllib.parse.urlencode({"format": "json", "query": query}).encode("utf-8")
    payload = http_json(
        WIKIDATA_SPARQL,
        method="POST",
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=55,
        retries=3,
    )
    if not isinstance(payload, dict):
        return []
    return payload.get("results", {}).get("bindings") or []


def load_top_movielens(top_n: int) -> tuple[dict[str, dict], dict[str, str]]:
    """Return top `top_n` most-rated MovieLens movies keyed by IMDb ID (`tt...`)."""
    ratings_path = ROOT / "data" / "raw" / "ml-25m" / "ratings.csv"
    links_path = ROOT / "data" / "raw" / "ml-25m" / "links.csv"
    movies_path = ROOT / "data" / "raw" / "ml-25m" / "movies.csv"

    counts: Counter[str] = Counter()
    if ratings_path.is_file():
        with ratings_path.open(encoding="utf-8") as handle:
            reader = csv.reader(handle)
            next(reader, None)
            for row in reader:
                if len(row) >= 2:
                    counts[row[1]] += 1

    movie_meta: dict[str, dict] = {}
    if movies_path.is_file():
        with movies_path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                mid = str(row["movieId"])
                genres = [g.strip() for g in (row.get("genres") or "").split("|") if g and g != "(no genres listed)"]
                movie_meta[mid] = {"title": row.get("title") or "", "ml_genres": genres}

    imdb_to_ml: dict[str, str] = {}
    ml_to_info: dict[str, dict] = {}
    if links_path.is_file():
        with links_path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                mid = str(row.get("movieId") or "").strip()
                imdb_raw = re.sub(r"\D", "", str(row.get("imdbId") or ""))
                if not mid or not imdb_raw:
                    continue
                tt = f"tt{imdb_raw.zfill(7)}"
                imdb_to_ml[tt] = mid
                meta = movie_meta.get(mid, {})
                ml_to_info[mid] = {
                    "movieId": mid,
                    "imdb_id": tt,
                    "rating_count": counts.get(mid, 0),
                    "ml_title": meta.get("title") or "",
                    "ml_genres": meta.get("ml_genres") or [],
                }

    ranked = sorted(ml_to_info.values(), key=lambda x: (-x["rating_count"], int(x["movieId"])))
    selected = {item["imdb_id"]: item for item in ranked[:top_n]}
    return selected, imdb_to_ml


def discover_qids_for_imdb(imdb_ids: list[str], batch_size: int = 200) -> dict[str, str]:
    """Map IMDb ID (`tt...`) -> Wikidata QID via CC0 SPARQL `wdt:P345`."""
    cache_path = CACHE_DIR / "imdb_to_qid.json"
    if cache_path.is_file():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    else:
        cached = {}

    missing = [tt for tt in imdb_ids if tt not in cached]
    print(f"[phase1] IMDb->QID lookup: {len(cached)} cached, {len(missing)} to fetch", flush=True)
    for start in range(0, len(missing), batch_size):
        batch = missing[start : start + batch_size]
        vals = " ".join(f'"{tt}"' for tt in batch)
        query = f"""
        SELECT ?item ?imdb WHERE {{
          VALUES ?imdb {{ {vals} }}
          ?item wdt:P345 ?imdb .
        }}
        """
        for b in sparql_query(query):
            tt = (b.get("imdb") or {}).get("value", "").strip()
            q = qid_of((b.get("item") or {}).get("value"))
            if tt and q and tt not in cached:
                cached[tt] = q
        for tt in batch:
            cached.setdefault(tt, "")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cached), encoding="utf-8")
        print(f"[phase1]   resolved {min(start + batch_size, len(missing))}/{len(missing)}", flush=True)
        time.sleep(0.15)

    return {k: v for k, v in cached.items() if v}


def fetch_wikidata_details(qids: list[str], batch_size: int = 50) -> tuple[dict[str, dict], dict[str, dict]]:
    """Fetch complete Wikidata properties, sitelinks, images, age ratings, and fa+en labels via wbgetentities."""
    items_cache_path = CACHE_DIR / "wikidata_items.json"
    people_cache_path = CACHE_DIR / "wikidata_people.json"
    label_cache_path = CACHE_DIR / "wikidata_labels.json"
    items_cache: dict[str, dict] = json.loads(items_cache_path.read_text(encoding="utf-8")) if items_cache_path.is_file() else {}
    people_cache: dict[str, dict] = json.loads(people_cache_path.read_text(encoding="utf-8")) if people_cache_path.is_file() else {}
    label_cache: dict[str, dict] = json.loads(label_cache_path.read_text(encoding="utf-8")) if label_cache_path.is_file() else {}

    missing = [q for q in qids if q not in items_cache or items_cache[q].get("empty")]
    print(f"[phase1b] Wikidata wbgetentities: {len(items_cache) - len([q for q in missing if q in items_cache])} cached, {len(missing)} to fetch", flush=True)

    def _claim_ids(claims: dict, prop: str, limit: int | None = None) -> list[str]:
        out: list[str] = []
        for st in claims.get(prop) or []:
            val = (((st.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {})
            if isinstance(val, dict) and val.get("id"):
                q = val["id"]
                if q not in out:
                    out.append(q)
                    if limit and len(out) >= limit:
                        break
        return out

    def _claim_strs(claims: dict, prop: str) -> list[str]:
        out: list[str] = []
        for st in claims.get(prop) or []:
            val = ((st.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(val, str) and val.strip():
                if val.strip() not in out:
                    out.append(val.strip())
            elif isinstance(val, dict):
                if "time" in val:
                    out.append(str(val["time"]))
                elif "amount" in val:
                    num = str(val["amount"]).lstrip("+").split(".")[0]
                    if num.isdigit():
                        out.append(num)
        return out

    def fetch_batch(batch: list[str]) -> dict[str, dict]:
        url = (
            "https://www.wikidata.org/w/api.php?action=wbgetentities&format=json"
            f"&ids={'|'.join(batch)}&props=labels|descriptions|claims|sitelinks&languages=fa|en"
        )
        data = http_json(url, timeout=25, retries=3)
        entities = (data or {}).get("entities") or {}
        parsed: dict[str, dict] = {}
        age_prop_map = {
            "P1657": "MPA", "P2629": "BBFC", "P3156": "ACB",
            "P2756": "EIRIN", "P1981": "FSK", "P3650": "JMK",
        }
        for q in batch:
            ent = entities.get(q)
            if not isinstance(ent, dict) or "missing" in ent:
                parsed[q] = {"qid": q, "empty": True}
                continue
            labels = ent.get("labels") or {}
            descs = ent.get("descriptions") or {}
            sitelinks = ent.get("sitelinks") or {}
            claims = ent.get("claims") or {}
            ages_raw = []
            for prop, auth in age_prop_map.items():
                for aq in _claim_ids(claims, prop):
                    ages_raw.append({"authority": auth, "qid": aq})
            parsed[q] = {
                "qid": q,
                "title_en": (labels.get("en") or {}).get("value", "").strip(),
                "title_fa": (labels.get("fa") or {}).get("value", "").strip(),
                "desc_en": (descs.get("en") or {}).get("value", "").strip(),
                "desc_fa": (descs.get("fa") or {}).get("value", "").strip(),
                "wiki_fa": (sitelinks.get("fawiki") or {}).get("title", "").strip(),
                "wiki_en": (sitelinks.get("enwiki") or {}).get("title", "").strip(),
                "class_qids": _claim_ids(claims, "P31"),
                "dates": list(dict.fromkeys(_claim_strs(claims, "P577") + _claim_strs(claims, "P580"))),
                "durations": _claim_strs(claims, "P2047"),
                "images": _claim_strs(claims, "P18"),
                "imdb_ids": _claim_strs(claims, "P345"),
                "movielens_ids": _claim_strs(claims, "P14449"),
                "myanimelist_ids": _claim_strs(claims, "P4086"),
                "anilist_ids": _claim_strs(claims, "P8729"),
                "genre_qids_raw": _claim_ids(claims, "P136"),
                "directors": _claim_ids(claims, "P57", limit=6),
                "actors": _claim_ids(claims, "P161", limit=12),
                "voice_actors": _claim_ids(claims, "P725", limit=12),
                "ages_raw": ages_raw,
                "genres": [],
                "ages": [],
            }
        return parsed

    if missing:
        batches = [missing[i : i + batch_size] for i in range(0, len(missing), batch_size)]
        done_items = 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            for res in pool.map(fetch_batch, batches):
                items_cache.update(res)
                done_items += len(res)
                if done_items % 500 == 0 or done_items >= len(missing):
                    items_cache_path.parent.mkdir(parents=True, exist_ok=True)
                    items_cache_path.write_text(json.dumps(items_cache, ensure_ascii=False), encoding="utf-8")
                    print(f"[phase1b]   fetched {min(done_items, len(missing))}/{len(missing)}", flush=True)

    # Resolve labels for genre QIDs, age-rating QIDs, and people QIDs via wbgetentities
    linked_qids: set[str] = set()
    for it in items_cache.values():
        if it.get("empty"):
            continue
        linked_qids.update(it.get("genre_qids_raw") or [])
        linked_qids.update(a["qid"] for a in (it.get("ages_raw") or []) if a.get("qid"))
        for f in ("directors", "actors", "voice_actors"):
            linked_qids.update(it.get(f) or [])

    need_labels = sorted(q for q in linked_qids if q and q not in label_cache)
    if need_labels:
        print(f"[phase1c] Resolving {len(need_labels)} linked entity fa/en labels...", flush=True)
        l_batches = [need_labels[i : i + 50] for i in range(0, len(need_labels), 50)]
        def fetch_labels_batch(batch: list[str]) -> dict[str, dict]:
            url = (
                "https://www.wikidata.org/w/api.php?action=wbgetentities&format=json"
                f"&ids={'|'.join(batch)}&props=labels&languages=fa|en"
            )
            data = http_json(url, timeout=25, retries=3)
            ents = (data or {}).get("entities") or {}
            out: dict[str, dict] = {}
            for q in batch:
                lbls = (ents.get(q) or {}).get("labels") or {}
                out[q] = {
                    "en": (lbls.get("en") or {}).get("value", "").strip(),
                    "fa": (lbls.get("fa") or {}).get("value", "").strip(),
                }
            return out
        with ThreadPoolExecutor(max_workers=6) as pool:
            done_l = 0
            for res in pool.map(fetch_labels_batch, l_batches):
                label_cache.update(res)
                done_l += len(res)
                if done_l % 2000 == 0 or done_l >= len(need_labels):
                    label_cache_path.write_text(json.dumps(label_cache, ensure_ascii=False), encoding="utf-8")
                    print(f"[phase1c]   labels {min(done_l, len(need_labels))}/{len(need_labels)}", flush=True)

    # Hydrate resolved genres, ages, and people_cache from label_cache
    for it in items_cache.values():
        if it.get("empty"):
            continue
        if "genre_qids_raw" in it:
            it["genres"] = [{"qid": gq, "en": (label_cache.get(gq) or {}).get("en", "")} for gq in it["genre_qids_raw"]]
        if "ages_raw" in it:
            ages = []
            for a in it["ages_raw"]:
                lbl = (label_cache.get(a["qid"]) or {}).get("en", "")
                norm = re.sub(r"\s+rating$", "", lbl, flags=re.IGNORECASE).strip()
                norm = re.sub(r"^(MPA|MPAA|BBFC|ACB|EIRIN|FSK)\s+", "", norm, flags=re.IGNORECASE).strip()
                ages.append({"authority": a["authority"], "label": norm or lbl})
            it["ages"] = ages
        for f in ("directors", "actors", "voice_actors"):
            for pq in it.get(f) or []:
                if pq in label_cache:
                    people_cache[pq] = label_cache[pq]

    items_cache_path.write_text(json.dumps(items_cache, ensure_ascii=False), encoding="utf-8")
    people_cache_path.write_text(json.dumps(people_cache, ensure_ascii=False), encoding="utf-8")
    return items_cache, people_cache


def fetch_missing_persian_people(people_cache: dict[str, dict], qids: set[str], batch_size: int = 50) -> None:
    """Fill Persian/English names for any person QID lacking them via wbgetentities."""
    missing = sorted(q for q in qids if q and (q not in people_cache or not people_cache[q].get("en")))
    if not missing:
        return
    print(f"[phase1d] Fetching {len(missing)} extra seed person fa/en labels...", flush=True)
    batches = [missing[i : i + batch_size] for i in range(0, len(missing), batch_size)]
    def fetch_batch(batch: list[str]) -> dict[str, dict]:
        url = (
            "https://www.wikidata.org/w/api.php?action=wbgetentities&format=json"
            f"&ids={'|'.join(batch)}&props=labels&languages=fa|en"
        )
        data = http_json(url, timeout=25, retries=3)
        ents = (data or {}).get("entities") or {}
        out: dict[str, dict] = {}
        for q in batch:
            lbls = (ents.get(q) or {}).get("labels") or {}
            out[q] = {
                "en": (lbls.get("en") or {}).get("value", "").strip(),
                "fa": (lbls.get("fa") or {}).get("value", "").strip(),
            }
        return out
    with ThreadPoolExecutor(max_workers=6) as pool:
        for res in pool.map(fetch_batch, batches):
            people_cache.update(res)
    (CACHE_DIR / "wikidata_people.json").write_text(json.dumps(people_cache, ensure_ascii=False), encoding="utf-8")


def _clean_summary(text: str | None, max_len: int = 750) -> str | None:
    if not text:
        return None
    cleaned = re.sub(r"<[^>]+>", " ", text)
    cleaned = WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) <= max_len:
        return cleaned or None
    cut = cleaned[:max_len].rsplit(".", 1)[0].strip()
    if len(cut) > 120:
        return cut + "."
    return cleaned[:max_len].rsplit(" ", 1)[0].strip() + "…"


def enrich_wikipedia_one(item: dict) -> tuple[str, dict]:
    qid = item["qid"]
    out: dict[str, Any] = {}
    for lang, key in (("fa", "wiki_fa"), ("en", "wiki_en")):
        title = (item.get(key) or "").strip()
        if not title:
            continue
        encoded = urllib.parse.quote(title.replace(" ", "_"), safe="")
        data = http_json(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded}", timeout=12, retries=2)
        if not isinstance(data, dict):
            continue
        extract = _clean_summary(data.get("extract"))
        if extract and len(extract) > 40:
            out[f"synopsis_{lang}"] = extract
        thumb = (data.get("thumbnail") or {}).get("source")
        if thumb and not out.get("poster_url"):
            out["poster_url"] = thumb
        orig = (data.get("originalimage") or {}).get("source")
        if not out.get("poster_url") and orig:
            out["poster_url"] = orig
    return qid, out


def enrich_from_wikipedia(items: list[dict]) -> dict[str, dict]:
    cache_path = CACHE_DIR / "wikipedia_cache.json"
    cache: dict[str, dict] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    todo = [it for it in items if (it.get("wiki_fa") or it.get("wiki_en")) and it["qid"] not in cache]
    print(f"[phase2a] Wikipedia summaries: {len(cache)} cached, {len(todo)} to fetch", flush=True)
    if not todo:
        return cache
    done = 0
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(enrich_wikipedia_one, it) for it in todo]
        for fut in as_completed(futures):
            qid, res = fut.result()
            cache[qid] = res
            done += 1
            if done % 250 == 0 or done == len(todo):
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                print(f"[phase2a]   wikipedia {done}/{len(todo)}", flush=True)
    return cache


def enrich_from_tvmaze(items: list[dict]) -> dict[str, dict]:
    cache_path = CACHE_DIR / "tvmaze_cache.json"
    cache: dict[str, dict] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    todo = []
    for it in items:
        if it["qid"] in cache:
            continue
        classes = set(it.get("class_qids") or [])
        is_series = bool(classes & {"Q5398426", "Q581714", "Q1107", "Q1259759"})
        if is_series and it.get("imdb_ids"):
            todo.append((it["qid"], it["imdb_ids"][0]))
    print(f"[phase2b] TVmaze lookup: {len(cache)} cached, {len(todo)} series/animations to check", flush=True)
    for idx, (qid, imdb_id) in enumerate(todo, start=1):
        data = http_json(f"https://api.tvmaze.com/lookup/shows?imdb={imdb_id}", timeout=12, retries=2)
        if isinstance(data, dict):
            img = (data.get("image") or {}).get("medium") or (data.get("image") or {}).get("original")
            premiered = (data.get("premiered") or "")[:4]
            cache[qid] = {
                "tvmaze_id": str(data.get("id") or ""),
                "genres": data.get("genres") or [],
                "year": int(premiered) if premiered.isdigit() else None,
                "runtime": data.get("averageRuntime") or data.get("runtime"),
                "synopsis_en": _clean_summary(data.get("summary")),
                "poster_url": img,
            }
        else:
            cache[qid] = {}
        if idx % 50 == 0 or idx == len(todo):
            cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            print(f"[phase2b]   tvmaze {idx}/{len(todo)}", flush=True)
        time.sleep(0.25)
    return cache


def enrich_from_anilist(items: list[dict]) -> dict[str, dict]:
    cache_path = CACHE_DIR / "anilist_cache.json"
    cache: dict[str, dict] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    todo_ids: list[tuple[str, int]] = []
    for it in items:
        if it["qid"] in cache:
            continue
        anis = it.get("anilist_ids") or []
        if anis and str(anis[0]).isdigit():
            todo_ids.append((it["qid"], int(anis[0])))
    print(f"[phase2c] AniList lookup: {len(cache)} cached, {len(todo_ids)} anime to fetch", flush=True)
    query = """
    query ($ids: [Int]) {
      Page(perPage: 25) {
        media(id_in: $ids, type: ANIME) {
          id
          startDate { year }
          duration
          genres
          description(asHtml: false)
          coverImage { large medium }
        }
      }
    }
    """
    for start in range(0, len(todo_ids), 20):
        batch = todo_ids[start : start + 20]
        by_ani = {aid: qid for qid, aid in batch}
        payload = json.dumps({"query": query, "variables": {"ids": list(by_ani)}}).encode("utf-8")
        res = http_json("https://graphql.anilist.co", method="POST", data=payload,
                        headers={"Content-Type": "application/json"}, timeout=20, retries=2)
        media_list = (((res or {}).get("data") or {}).get("Page") or {}).get("media") or []
        seen = set()
        for m in media_list:
            qid = by_ani.get(m.get("id"))
            if not qid:
                continue
            seen.add(qid)
            cover = (m.get("coverImage") or {}).get("large") or (m.get("coverImage") or {}).get("medium")
            cache[qid] = {
                "year": (m.get("startDate") or {}).get("year"),
                "runtime": m.get("duration"),
                "genres": m.get("genres") or [],
                "synopsis_en": _clean_summary(m.get("description")),
                "poster_url": cover,
            }
        for qid, _ in batch:
            cache.setdefault(qid, {})
        cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        time.sleep(0.7)
    return cache


def resolve_age_from_wikidata(ages: list[dict]) -> tuple[str | None, int | None]:
    records = []
    for entry in ages:
        auth = str(entry.get("authority") or "").upper()
        lbl = str(entry.get("label") or "").strip()
        if not lbl:
            continue
        mapped = FULL_AGE_CROSSWALK.get((auth, lbl))
        if mapped is None:
            # Handle labels prefixed with authority name e.g. "FSK 12"
            mapped = FULL_AGE_CROSSWALK.get((auth, lbl.upper()))
        if mapped is None:
            continue
        num, band = mapped
        records.append({
            "authority": auth.lower(),
            "region": {"MPA": "US", "BBFC": "GB", "ACB": "AU", "EIRIN": "JP", "FSK": "DE", "JMK": "KR"}.get(auth, ""),
            "source_version": "2026-12-20",
            "age_band": band,
            "age_numeric": num,
        })
    chosen = age_taxonomy.choose_record(records, origin_country=None)
    if not chosen:
        return None, None
    return chosen["age_band"], chosen["age_numeric"]


def resolve_media_from_wikidata(class_qids: list[str], original_media: str = "",
                                ml_genres: list[str] | None = None,
                                from_movielens: bool = False) -> tuple[str, str | None] | None:
    if original_media:
        mapped = import_catalogue.resolve_media_type(original_media, import_catalogue.Review())
        if mapped is not None:
            return mapped
    cset = set(class_qids)
    # Precise anime / animation series / animated film / TV series / film classification
    if ("Q1107" in cset or "Q54663532" in cset) and ("Q202866" in cset or "Q17517379" in cset or "Q11424" in cset):
        return (media_taxonomy.CONTENT_TYPE_ANIMATION, media_taxonomy.ANIMATION_SUBTYPE_FEATURE)
    if "Q1107" in cset or "Q581714" in cset:
        return (media_taxonomy.CONTENT_TYPE_ANIMATION, media_taxonomy.ANIMATION_SUBTYPE_SERIES)
    if "Q202866" in cset or "Q20650540" in cset or "Q17517379" in cset or "Q54663532" in cset:
        return (media_taxonomy.CONTENT_TYPE_ANIMATION, media_taxonomy.ANIMATION_SUBTYPE_FEATURE)
    if ml_genres and "Animation" in ml_genres and "Q5398426" not in cset:
        return (media_taxonomy.CONTENT_TYPE_ANIMATION, media_taxonomy.ANIMATION_SUBTYPE_FEATURE)
    if "Q5398426" in cset or "Q1259759" in cset:
        return (media_taxonomy.CONTENT_TYPE_SERIES, None)
    if "Q11424" in cset or "Q506240" in cset or "Q24862" in cset or "Q226730" in cset or "Q622291" in cset or "Q24869" in cset:
        return (media_taxonomy.CONTENT_TYPE_FILM, None)
    if from_movielens and cset:
        return (media_taxonomy.CONTENT_TYPE_FILM, None)
    return None


def resolve_all_genres(wd_genres: list[dict], ml_genres: list[str], tv_genres: list[str],
                       ani_genres: list[str], content_type: str) -> list[dict]:
    found: list[dict] = []
    seen: set[str] = set()

    def add_key(key: str, source: str, label: str) -> None:
        layer = genre_taxonomy.layer_for(key)
        if not layer:
            return
        if content_type == media_taxonomy.CONTENT_TYPE_ANIMATION and key == "animation":
            return
        if key in seen:
            return
        seen.add(key)
        found.append({
            "key": key,
            "layer": layer,
            "intensity": None,
            "confidence": "medium" if source in ("wikidata", "movielens") else "low",
            "source": source,
            "method": "crosswalk",
            "source_label": label,
        })

    # 1. Wikidata P136
    for g in wd_genres:
        q = g.get("qid") or ""
        en = (g.get("en") or "").lower().strip()
        if q in EXTENDED_GENRE_QIDS:
            mapped = EXTENDED_GENRE_QIDS[q]
            if mapped:
                add_key(mapped, "wikidata", g.get("en") or q)
            continue
        matched_label = False
        for pattern, keys in EXTENDED_GENRE_LABELS.items():
            if pattern in en:
                for k in keys:
                    add_key(k, "wikidata", g.get("en") or pattern)
                matched_label = True
        if not matched_label and en in import_catalogue.WIKIDATA_GENRE_MAP:
            add_key(import_catalogue.WIKIDATA_GENRE_MAP[en], "wikidata", g.get("en") or en)

    # 2. Local MovieLens genres
    for mg in ml_genres:
        key = genre_taxonomy.MOVIELENS_GENRE_MAP.get(mg)
        if key:
            add_key(key, "movielens", mg)

    # 3. TVmaze & AniList genres
    for src, gl in (("tvmaze", tv_genres), ("anilist", ani_genres)):
        for raw in gl:
            low = raw.lower().strip()
            for pattern, keys in EXTENDED_GENRE_LABELS.items():
                if pattern == low or pattern in low:
                    for k in keys:
                        add_key(k, src, raw)
    return found


def derive_moods(genres: list[dict]) -> list[dict]:
    found: list[dict] = []
    seen: set[str] = set()
    for g in genres:
        for mk in GENRE_TO_MOODS.get(g["key"], []):
            if mk in mood_taxonomy_keys() and mk not in seen:
                seen.add(mk)
                found.append({
                    "key": mk,
                    "intensity": None,
                    "confidence": "low",
                    "source": "genre_crosswalk",
                    "method": "crosswalk",
                    "source_label": g["key"],
                })
                if len(found) >= 3:
                    return found
    return found


def mood_taxonomy_keys():
    from apps.api.catalog.taxonomy.moods import MOODS
    return MOODS


def download_posters(poster_tasks: list[tuple[str, list[str]]]) -> int:
    """Download poster thumbnails locally to `data/posters/<uuid>.jpg`."""
    POSTER_DIR.mkdir(parents=True, exist_ok=True)
    todo = []
    existing = 0
    for title_id, urls in poster_tasks:
        target = POSTER_DIR / f"{title_id}.jpg"
        if target.is_file() and target.stat().st_size > 1000:
            existing += 1
        elif urls:
            todo.append((title_id, urls, target))

    print(f"[phase3] Posters: {existing} cached on disk, {len(todo)} to download", flush=True)
    downloaded = 0

    def fetch_one(task: tuple[str, list[str], Path]) -> bool:
        _, urls, target = task
        for url in urls:
            for attempt in range(2):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"})
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        data = resp.read(2_500_000)
                        if len(data) < 1000:
                            break
                        if data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG") or (data.startswith(b"RIFF") and b"WEBP" in data[:16]):
                            tmp = target.with_suffix(".part")
                            tmp.write_bytes(data)
                            tmp.replace(target)
                            return True
                        break
                except urllib.error.HTTPError as exc:
                    if exc.code == 429:
                        time.sleep(1.5)
                        continue
                    break
                except Exception:
                    break
        return False

    if todo:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(fetch_one, t) for t in todo]
            for idx, fut in enumerate(as_completed(futs), start=1):
                if fut.result():
                    downloaded += 1
                if idx % 200 == 0 or idx == len(todo):
                    print(f"[phase3]   posters checked {idx}/{len(todo)} (saved +{downloaded})", flush=True)
    return existing + downloaded


def commons_url(filename: str) -> str:
    clean = urllib.parse.unquote(filename).strip().replace(" ", "_")
    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{urllib.parse.quote(clean)}?width=340"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ml-top", type=int, default=2400, help="Top N MovieLens 25M works to include")
    parser.add_argument("--skip-posters", action="store_true")
    args = parser.parse_args()

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    seed_path = ROOT / "datasets" / "raw" / "wikidata" / "catalog_seed.csv"
    labels_path = ROOT / "datasets" / "raw" / "wikidata" / "entity_labels.csv"

    with seed_path.open(encoding="utf-8-sig", newline="") as handle:
        seed_rows = {row["qid"].strip(): row for row in csv.DictReader(handle) if QID_RE.match((row.get("qid") or "").strip())}
    old_labels: dict[str, dict] = {}
    if labels_path.is_file():
        with labels_path.open(encoding="utf-8-sig", newline="") as handle:
            for r in csv.DictReader(handle):
                q = (r.get("qid") or "").strip()
                if q:
                    old_labels[q] = r

    ml_selected, imdb_to_ml = load_top_movielens(args.ml_top)
    imdb_to_qid = discover_qids_for_imdb(list(ml_selected.keys()))

    # Keep all original valid seed rows + add top MovieLens QIDs
    all_qids: dict[str, dict] = {}
    for qid, row in seed_rows.items():
        all_qids[qid] = {"seed": row, "ml": None}
    for imdb_id, qid in imdb_to_qid.items():
        ml_info = ml_selected[imdb_id]
        if qid in all_qids:
            all_qids[qid]["ml"] = ml_info
        else:
            all_qids[qid] = {"seed": None, "ml": ml_info}
    # Link remaining original seed rows that already have IMDb IDs to ml-25m
    for qid, info in all_qids.items():
        if info["ml"] is None and info["seed"]:
            for tt in import_catalogue.split_labels(info["seed"].get("imdb_ids")):
                if tt in imdb_to_ml:
                    info["ml"] = {"movieId": imdb_to_ml[tt], "imdb_id": tt, "ml_genres": []}
                    break

    print(f"[summary] Total target QIDs: {len(all_qids)} (original seed {len(seed_rows)})", flush=True)
    wd_items, people_cache = fetch_wikidata_details(sorted(all_qids))

    # Ensure every person QID referenced by either original seed or fresh Wikidata has fa/en names
    person_qids: set[str] = set()
    for qid, bundle in all_qids.items():
        wd = wd_items.get(qid, {})
        for f in ("directors", "actors", "voice_actors"):
            person_qids.update(wd.get(f) or [])
        if bundle["seed"]:
            for f in ("director_qids", "cast_member_qids", "voice_actor_qids"):
                person_qids.update(import_catalogue.split_values(bundle["seed"].get(f)))
    fetch_missing_persian_people(people_cache, person_qids)

    enriched_list = [wd_items[q] for q in sorted(all_qids) if q in wd_items and not wd_items[q].get("empty")]
    wiki_cache = enrich_from_wikipedia(enriched_list)
    tvmaze_cache = enrich_from_tvmaze(enriched_list)
    anilist_cache = enrich_from_anilist(enriched_list)

    # Assemble canonical catalogue records using deterministic UUIDv5 (C-512)
    records: list[dict] = []
    id_map: dict[str, str] = {}
    poster_tasks: list[tuple[str, list[str]]] = []

    for qid in sorted(all_qids):
        seed_row = all_qids[qid]["seed"] or {}
        ml_info = all_qids[qid]["ml"] or {}
        wd = wd_items.get(qid) or {}
        wiki = wiki_cache.get(qid) or {}
        tvm = tvmaze_cache.get(qid) or {}
        ani = anilist_cache.get(qid) or {}

        media = resolve_media_from_wikidata(
            wd.get("class_qids") or [],
            seed_row.get("media_types") or "",
            ml_info.get("ml_genres") or [],
            from_movielens=bool(ml_info),
        )
        if media is None:
            continue
        content_type, animation_subtype = media

        title_en = (seed_row.get("title_en") or wd.get("title_en") or old_labels.get(qid, {}).get("label_en") or "").strip()
        title_fa = (wd.get("title_fa") or old_labels.get(qid, {}).get("label_fa") or "").strip()
        # Fallback: clean ML title ("Toy Story (1995)" -> "Toy Story") if Wikidata lacks en label
        if not title_en and ml_info.get("ml_title"):
            title_en = re.sub(r"\s*\(\d{4}\)$", "", ml_info["ml_title"]).strip()
        if not title_en and not title_fa:
            continue

        title_id = import_catalogue.canonical_id(qid)
        id_map[qid] = title_id

        # People resolution (normalize "" -> None!)
        dir_qids = list(dict.fromkeys(
            import_catalogue.split_values(seed_row.get("director_qids")) + (wd.get("directors") or [])
        ))[:8]
        act_qids = list(dict.fromkeys(
            import_catalogue.split_values(seed_row.get("cast_member_qids")) + (wd.get("actors") or [])
        ))[:12]
        vac_qids = list(dict.fromkeys(
            import_catalogue.split_values(seed_row.get("voice_actor_qids")) + (wd.get("voice_actors") or [])
        ))[:12]

        def pid(pq: str) -> str:
            val = import_catalogue.canonical_id(pq)
            id_map[pq] = val
            return val

        person_aliases = []
        seen_p = set()
        for pq in dir_qids + act_qids + vac_qids:
            if pq in seen_p:
                continue
            seen_p.add(pq)
            p_info = people_cache.get(pq) or {}
            old_p = old_labels.get(pq) or {}
            name_en = (p_info.get("en") or old_p.get("label_en") or "").strip() or None
            name_fa = (p_info.get("fa") or old_p.get("label_fa") or "").strip() or None
            person_aliases.append({
                "id": pid(pq),
                "source": "wikidata",
                "source_id": pq,
                "name_en": name_en,
                "name_fa": name_fa,
                "match_method": "exact_id",
            })

        genres = resolve_all_genres(
            wd.get("genres") or [],
            ml_info.get("ml_genres") or [],
            tvm.get("genres") or [],
            ani.get("genres") or [],
            content_type,
        )
        # Ensure original seed genres aren't dropped if mapped
        if not genres and seed_row.get("genre_qids"):
            genres = import_catalogue.resolve_genres(
                import_catalogue.split_values(seed_row.get("genre_qids")),
                import_catalogue.split_labels(seed_row.get("genres_en")),
                import_catalogue.Review(),
            )
            if content_type == media_taxonomy.CONTENT_TYPE_ANIMATION:
                genres = [g for g in genres if g.get("key") != "animation"]

        moods = derive_moods(genres)
        age_band, age_numeric = resolve_age_from_wikidata(wd.get("ages") or [])

        dates = "|".join(filter(None, [seed_row.get("release_dates") or "", "|".join(wd.get("dates") or [])]))
        year = import_catalogue.first_year(dates) or tvm.get("year") or ani.get("year")
        runtime = (
            import_catalogue.first_runtime(seed_row.get("runtime_minutes"))
            or import_catalogue.first_runtime("|".join(wd.get("durations") or []))
            or tvm.get("runtime")
            or ani.get("runtime")
        )
        if isinstance(runtime, int) and not (1 <= runtime <= 1000):
            runtime = None

        imdb_ids = list(dict.fromkeys(import_catalogue.split_labels(seed_row.get("imdb_ids")) + (wd.get("imdb_ids") or []) + ([ml_info["imdb_id"]] if ml_info.get("imdb_id") else [])))
        ml_ids = list(dict.fromkeys(import_catalogue.split_labels(seed_row.get("movielens_ids")) + (wd.get("movielens_ids") or []) + ([ml_info["movieId"]] if ml_info.get("movieId") else [])))
        mal_ids = list(dict.fromkeys(import_catalogue.split_labels(seed_row.get("myanimelist_ids")) + (wd.get("myanimelist_ids") or [])))
        ani_ids = list(dict.fromkeys(import_catalogue.split_labels(seed_row.get("anilist_ids")) + (wd.get("anilist_ids") or [])))
        tvm_ids = [tvm["tvmaze_id"]] if tvm.get("tvmaze_id") else []

        aliases = [{"source": "wikidata", "source_id": qid, "match_method": "exact_id"}]
        for src, vals in (("imdb", imdb_ids), ("movielens", ml_ids), ("myanimelist", mal_ids), ("anilist", ani_ids), ("tvmaze", tvm_ids)):
            aliases.extend({"source": src, "source_id": v, "match_method": "exact_id"} for v in vals)

        synopsis_fa = wiki.get("synopsis_fa") or (wd.get("desc_fa") if len(wd.get("desc_fa") or "") > 25 else None) or None
        synopsis_en = wiki.get("synopsis_en") or tvm.get("synopsis_en") or ani.get("synopsis_en") or (wd.get("desc_en") or None)

        # Collect poster URL candidates (Commons P18 -> AniList -> TVmaze -> Wikipedia thumbnail)
        poster_urls: list[str] = []
        for fname in (wd.get("images") or []):
            poster_urls.append(commons_url(fname))
        if ani.get("poster_url"):
            poster_urls.append(ani["poster_url"])
        if tvm.get("poster_url"):
            poster_urls.append(tvm["poster_url"])
        if wiki.get("poster_url"):
            poster_urls.append(wiki["poster_url"])
        poster_tasks.append((title_id, poster_urls))

        series_qids = import_catalogue.split_values(seed_row.get("series_qids"))
        series_refs = [
            {"id": import_catalogue.canonical_id(sq), "source": "wikidata", "source_id": sq, "title_en": old_labels.get(sq, {}).get("label_en")}
            for sq in series_qids
        ]

        record = {
            "id": title_id,
            "source_id": qid,
            "aliases": aliases,
            "title_en": title_en or None,
            "title_original": (title_en or title_fa).strip(),
            "title_fa": title_fa or None,
            "synopsis_fa": synopsis_fa,
            "synopsis_en": synopsis_en,
            "imdb_ids": imdb_ids,
            "tmdb_ids": [],
            "movielens_ids": ml_ids,
            "myanimelist_ids": mal_ids,
            "anilist_ids": ani_ids,
            "tvmaze_ids": tvm_ids,
            "content_type": content_type,
            "animation_subtype": animation_subtype,
            "release_year": year,
            "runtime_minutes": runtime,
            "genres": genres,
            "moods": moods,
            "age_band": age_band,
            "age_numeric": age_numeric,
            "age_is_fallback": age_band is None,
            "languages": import_catalogue.split_values(seed_row.get("language_qids")),
            "countries": import_catalogue.split_values(seed_row.get("country_qids")),
            "source_primary": "wikidata",
            "source_version": "2026-12-20",
            "directors": [pid(q) for q in dir_qids],
            "cast": [pid(q) for q in act_qids + vac_qids],
            "director_ids": [pid(q) for q in dir_qids],
            "actor_ids": [pid(q) for q in act_qids],
            "voice_actor_ids": [pid(q) for q in vac_qids],
            "person_aliases": person_aliases,
            "series": series_refs,
            "based_on": [],
        }
        records.append(record)

    records.sort(key=lambda r: r["source_id"])
    out_cat = ROOT / "data" / "derived" / "catalogue.json"
    out_map = ROOT / "data" / "derived" / "id_map.json"
    out_cat.parent.mkdir(parents=True, exist_ok=True)
    out_cat.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    out_map.write_text(json.dumps(id_map, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    posters_saved = len(list(POSTER_DIR.glob("*.jpg"))) if POSTER_DIR.is_dir() else 0
    if not args.skip_posters:
        posters_saved = download_posters(poster_tasks)

    print("\n=== ENRICHED CATALOGUE SUMMARY ===", flush=True)
    print(f"Total titles:        {len(records)}", flush=True)
    print(f"  title_fa:          {sum(bool(r['title_fa']) for r in records)}", flush=True)
    print(f"  synopsis_fa:       {sum(bool(r['synopsis_fa']) for r in records)}", flush=True)
    print(f"  synopsis_en:       {sum(bool(r['synopsis_en']) for r in records)}", flush=True)
    print(f"  age_band:          {sum(bool(r['age_band']) for r in records)}", flush=True)
    print(f"  genres:            {sum(bool(r['genres']) for r in records)}", flush=True)
    print(f"  moods:             {sum(bool(r['moods']) for r in records)}", flush=True)
    print(f"  directors:         {sum(bool(r['director_ids']) for r in records)}", flush=True)
    print(f"  cast/voice:        {sum(bool(r['actor_ids'] or r['voice_actor_ids']) for r in records)}", flush=True)
    print(f"  release_year:      {sum(bool(r['release_year']) for r in records)}", flush=True)
    print(f"  movielens_matched: {sum(bool(r['movielens_ids']) for r in records)}", flush=True)
    print(f"  posters_cached:    {posters_saved}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
