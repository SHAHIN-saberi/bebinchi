"""Normalize the pipe-separated Wikidata seed into relational CSV exports.
No genre intensity is invented: Wikidata genre statements are exported as
presence-only annotations with blank intensity values.
"""
from __future__ import annotations
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'datasets' / 'raw' / 'wikidata'
CATALOG = ROOT / 'catalog_seed.csv'
LABELS = ROOT / 'entity_labels.csv'
CREDITS_OUT = ROOT / 'item_credits.csv'
RELATIONS_OUT = ROOT / 'item_relations.csv'
GENRES_OUT = ROOT / 'item_genre_presence.csv'


def split_values(value: str):
    # Defensive validation: only real Wikidata entity IDs, never SomeValue genids.
    return [
        part for part in (value or '').split('|')
        if part.startswith('Q') and part[1:].isdigit()
    ]

with LABELS.open(encoding='utf-8-sig', newline='') as file:
    entity_labels = {row['qid']: row['label_en'] for row in csv.DictReader(file)}

with CATALOG.open(encoding='utf-8-sig', newline='') as file:
    catalog_rows = list(csv.DictReader(file))

CREDIT_FIELDS = [
    ('director_qids', 'director'),
    ('cast_member_qids', 'cast_member'),
    ('voice_actor_qids', 'voice_actor'),
]
RELATION_FIELDS = [
    ('based_on_qids', 'based_on'),
    ('series_qids', 'part_of_series'),
]

credits = set()
relations = set()
genres = set()
for row in catalog_rows:
    item_qid = row['qid']
    for field, role in CREDIT_FIELDS:
        for person_qid in split_values(row[field]):
            credits.add((item_qid, role, person_qid, entity_labels.get(person_qid, ''), 'Wikidata', row['snapshot_date']))
    for field, relation_type in RELATION_FIELDS:
        for target_qid in split_values(row[field]):
            relations.add((item_qid, relation_type, target_qid, entity_labels.get(target_qid, ''), 'Wikidata', row['snapshot_date']))
    for genre_qid in split_values(row['genre_qids']):
        genres.add((
            item_qid, genre_qid, entity_labels.get(genre_qid, ''), 'genre',
            'present', '', '', 'Wikidata', 'P136', 'Presence only; intensity not assessed', row['snapshot_date']
        ))

for path, fields, rows in [
    (CREDITS_OUT,
     ['item_qid','role','person_qid','person_label_en','source','snapshot_date'],
     sorted(credits)),
    (RELATIONS_OUT,
     ['item_qid','relation_type','target_qid','target_label_en','source','snapshot_date'],
     sorted(relations)),
    (GENRES_OUT,
     ['item_qid','tag_qid','tag_label_en','dimension','presence_status','intensity_0_10','confidence','source','source_property','note','snapshot_date'],
     sorted(genres)),
]:
    with path.open('w', newline='', encoding='utf-8-sig') as file:
        writer = csv.writer(file)
        writer.writerow(fields)
        writer.writerows(rows)
    print(f'{path.name}: {len(rows)} rows')

print(f'catalog: {len(catalog_rows)} items')
print(f'credits: {len(credits)} item-person-role links')
print(f'relations: {len(relations)} cross-work links')
print(f'genre presence: {len(genres)} rows; intensity deliberately left blank')
