"""Collect a small CC0 Wikidata metadata seed for the media recommender.
This is a capped, direct-instance pilot sample, not a complete catalogue and
contains no user ratings or viewing histories.
"""
from __future__ import annotations

import csv
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests

OUT = Path(__file__).resolve().parents[1] / 'datasets' / 'raw' / 'wikidata' / 'catalog_seed.csv'
ENTITY_LABELS_OUT = OUT.parent / 'entity_labels.csv'
ENDPOINT = 'https://query.wikidata.org/sparql'
USER_AGENT = 'StudentMediaRecommender/0.2 (academic project; Wikidata structured data only)'
LIMIT_PER_TYPE = 200
BATCH_SIZE = 100

# Use exact instance-of classes for a transparent, reproducible starter sample.
CLASSES = [
    ('film', 'Q11424'),
    ('short_film', 'Q24862'),
    ('television_film', 'Q506240'),
    ('animated_film', 'Q202866'),
    ('television_series', 'Q5398426'),
    ('animated_series', 'Q117467246'),
    ('miniseries', 'Q1259759'),
    ('anime_film', 'Q20650540'),
    ('anime_television_series', 'Q63952888'),
]

# Wikidata property -> normalized field name. Keep voice actors distinct from on-screen cast.
RELATION_PROPERTIES = {
    'P57': 'director_qids',       # director
    'P161': 'cast_member_qids',   # cast member
    'P725': 'voice_actor_qids',  # voice actor (especially useful for animation)
    'P144': 'based_on_qids',     # based on
    'P179': 'series_qids',       # part of the series
}

session = requests.Session()
session.headers.update({
    'User-Agent': USER_AGENT,
    'Accept': 'application/sparql-results+json',
})


def run_query(query: str, attempts: int = 4):
    last_error = None
    for attempt in range(attempts):
        try:
            response = session.get(
                ENDPOINT,
                params={'query': query, 'format': 'json'},
                timeout=(15, 90),
            )
            if response.status_code in (429, 500, 502, 503, 504):
                last_error = RuntimeError(f'Wikidata returned HTTP {response.status_code}')
                time.sleep(2 * (attempt + 1))
                continue
            response.raise_for_status()
            return response.json()['results']['bindings']
        except Exception as error:
            last_error = error
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f'Wikidata query failed after retries: {last_error}')


def qid(uri_or_value: str) -> str:
    return uri_or_value.rsplit('/', 1)[-1]


def is_qid(value: str) -> bool:
    return value.startswith('Q') and value[1:].isdigit()


skipped_non_qid_values = defaultdict(int)


def values_block(ids):
    return ' '.join(f'wd:{value}' for value in sorted(set(ids)))


def add_entity_set(row, key, value):
    value = qid(value)
    # Wikidata SomeValue statements can appear as .well-known/genid URIs;
    # they are not QIDs and must not be treated as people or linked works.
    if is_qid(value):
        row[key].add(value)
    else:
        skipped_non_qid_values[key] += 1


items = {}

# First, fetch a bounded list of titled items from each exact media class.
for media_type, class_qid in CLASSES:
    query = f'''SELECT DISTINCT ?item ?itemLabel WHERE {{
      ?item wdt:P31 wd:{class_qid} .
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }} LIMIT {LIMIT_PER_TYPE}'''
    bindings = run_query(query)
    fetched = 0
    for binding in bindings:
        item_id = qid(binding['item']['value'])
        title = binding.get('itemLabel', {}).get('value', '')
        row = items.setdefault(item_id, {
            'qid': item_id,
            'title_en': title,
            'media_types': set(),
            'release_dates': set(),
            'genre_qids': set(),
            'language_qids': set(),
            'country_qids': set(),
            'runtime_minutes': set(),
            'imdb_ids': set(),
            'tmdb_ids': set(),
            'director_qids': set(),
            'cast_member_qids': set(),
            'voice_actor_qids': set(),
            'based_on_qids': set(),
            'series_qids': set(),
        })
        if not row['title_en'] and title:
            row['title_en'] = title
        row['media_types'].add(media_type)
        fetched += 1
    print(f'{media_type}: fetched {fetched} items')
    time.sleep(0.3)

all_item_ids = sorted(items)

# Fetch scalar/genre fields separately from credits to avoid a cast x genre cross-product.
for start in range(0, len(all_item_ids), BATCH_SIZE):
    batch = all_item_ids[start:start + BATCH_SIZE]
    query = f'''SELECT ?item ?date ?genre ?language ?country ?runtime WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      OPTIONAL {{ ?item wdt:P577 ?date. }}
      OPTIONAL {{ ?item wdt:P136 ?genre. }}
      OPTIONAL {{ ?item wdt:P364 ?language. }}
      OPTIONAL {{ ?item wdt:P495 ?country. }}
      OPTIONAL {{ ?item wdt:P2047 ?runtime. }}
    }}'''
    for binding in run_query(query):
        item_id = qid(binding['item']['value'])
        row = items[item_id]
        for source_key, dest_key in [
            ('date', 'release_dates'),
            ('genre', 'genre_qids'),
            ('language', 'language_qids'),
            ('country', 'country_qids'),
        ]:
            if source_key in binding:
                raw_value = binding[source_key]['value']
                if source_key == 'date':
                    # Dates are literals, not Wikidata entity QIDs.
                    row[dest_key].add(raw_value)
                else:
                    value = qid(raw_value)
                    if is_qid(value):
                        row[dest_key].add(value)
                    else:
                        skipped_non_qid_values[dest_key] += 1
        if 'runtime' in binding:
            row['runtime_minutes'].add(binding['runtime']['value'])
    time.sleep(0.25)
    print(f'core details: {min(start + BATCH_SIZE, len(all_item_ids))}/{len(all_item_ids)}')

# External identifiers are fetched separately to avoid multiplying the core
# detail rows by every genre, country, release date, and runtime statement.
for start in range(0, len(all_item_ids), BATCH_SIZE):
    batch = all_item_ids[start:start + BATCH_SIZE]
    query = f'''SELECT ?item ?imdb ?tmdb WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      OPTIONAL {{ ?item wdt:P345 ?imdb. }}
      OPTIONAL {{ ?item wdt:P4947 ?tmdb. }}
    }}'''
    for binding in run_query(query):
        row = items[qid(binding['item']['value'])]
        if 'imdb' in binding:
            row['imdb_ids'].add(binding['imdb']['value'])
        if 'tmdb' in binding:
            row['tmdb_ids'].add(binding['tmdb']['value'])
    time.sleep(0.25)
    print(f'external IDs: {min(start + BATCH_SIZE, len(all_item_ids))}/{len(all_item_ids)}')

# Fetch people and cross-media links as relation rows, not optional-property cross-products.
relation_pattern = '\nUNION\n'.join(
    f'{{ ?item wdt:{prop} ?value . BIND("{field}" AS ?relation) }}'
    for prop, field in RELATION_PROPERTIES.items()
)
for start in range(0, len(all_item_ids), BATCH_SIZE):
    batch = all_item_ids[start:start + BATCH_SIZE]
    query = f'''SELECT DISTINCT ?item ?relation ?value WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      {{ {relation_pattern} }}
    }}'''
    for binding in run_query(query):
        item_id = qid(binding['item']['value'])
        field = binding['relation']['value']
        if field in RELATION_PROPERTIES.values():
            add_entity_set(items[item_id], field, binding['value']['value'])
    time.sleep(0.25)
    print(f'credits/relations: {min(start + BATCH_SIZE, len(all_item_ids))}/{len(all_item_ids)}')

# Resolve labels for genres, languages, countries, people, and linked works.
entity_ids = set()
for row in items.values():
    for field in [
        'genre_qids', 'language_qids', 'country_qids',
        'director_qids', 'cast_member_qids', 'voice_actor_qids',
        'based_on_qids', 'series_qids',
    ]:
        entity_ids.update(value for value in row[field] if is_qid(value))

entity_labels = {}
all_entity_ids = sorted(entity_ids)
for start in range(0, len(all_entity_ids), BATCH_SIZE):
    batch = all_entity_ids[start:start + BATCH_SIZE]
    query = f'''SELECT ?entity ?entityLabel WHERE {{
      VALUES ?entity {{ {values_block(batch)} }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }}'''
    for binding in run_query(query):
        entity_id = qid(binding['entity']['value'])
        label = binding.get('entityLabel', {}).get('value', '')
        if label:
            entity_labels[entity_id] = label
    time.sleep(0.25)
    print(f'entity labels: {min(start + BATCH_SIZE, len(all_entity_ids))}/{len(all_entity_ids)}')

LABEL_FIELDS = {
    'genre_qids': 'genres_en',
    'language_qids': 'languages_en',
    'country_qids': 'countries_en',
    'director_qids': 'directors_en',
    'cast_member_qids': 'cast_members_en',
    'voice_actor_qids': 'voice_actors_en',
    'based_on_qids': 'based_on_titles_en',
    'series_qids': 'series_titles_en',
}
fields = [
    'qid', 'title_en', 'media_types', 'release_dates',
    'genre_qids', 'genres_en',
    'language_qids', 'languages_en',
    'country_qids', 'countries_en', 'runtime_minutes',
    'imdb_ids', 'tmdb_ids',
    'director_qids', 'directors_en',
    'cast_member_qids', 'cast_members_en',
    'voice_actor_qids', 'voice_actors_en',
    'based_on_qids', 'based_on_titles_en',
    'series_qids', 'series_titles_en',
    'source', 'license', 'snapshot_date',
]

OUT.parent.mkdir(parents=True, exist_ok=True)
snapshot = datetime.now(timezone.utc).date().isoformat()
with OUT.open('w', newline='', encoding='utf-8-sig') as file:
    writer = csv.DictWriter(file, fieldnames=fields)
    writer.writeheader()
    for item_id in sorted(items):
        row = items[item_id]
        output = {
            'qid': item_id,
            'title_en': row['title_en'],
            'media_types': '|'.join(sorted(row['media_types'])),
            'release_dates': '|'.join(sorted(row['release_dates'])),
            'runtime_minutes': '|'.join(sorted(row['runtime_minutes'])),
            'imdb_ids': '|'.join(sorted(row['imdb_ids'])),
            'tmdb_ids': '|'.join(sorted(row['tmdb_ids'])),
            'source': 'Wikidata',
            'license': 'CC0 structured data; verify media assets separately',
            'snapshot_date': snapshot,
        }
        for qid_field, label_field in LABEL_FIELDS.items():
            ids = sorted(row[qid_field])
            output[qid_field] = '|'.join(ids)
            output[label_field] = '|'.join(entity_labels.get(value, '') for value in ids if entity_labels.get(value, ''))
        writer.writerow(output)

with ENTITY_LABELS_OUT.open('w', newline='', encoding='utf-8-sig') as file:
    writer = csv.DictWriter(file, fieldnames=['qid', 'label_en', 'source', 'license', 'snapshot_date'])
    writer.writeheader()
    for entity_id in all_entity_ids:
        writer.writerow({
            'qid': entity_id,
            'label_en': entity_labels.get(entity_id, ''),
            'source': 'Wikidata',
            'license': 'CC0 structured data; verify media assets separately',
            'snapshot_date': snapshot,
        })

print(f'Wrote {len(items)} unique entities to {OUT}')
print(f'Wrote {len(all_entity_ids)} linked entity labels to {ENTITY_LABELS_OUT}')
print(f'Resolved English labels for {len(entity_labels)} linked entities')
print(f'Skipped non-QID SomeValue/placeholder links: {sum(skipped_non_qid_values.values())} ' +
      str(dict(sorted(skipped_non_qid_values.items()))))
