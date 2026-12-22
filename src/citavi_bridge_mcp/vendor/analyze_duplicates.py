#!/usr/bin/env python3
"""Read-only candidate analysis of a Citavi XML snapshot; never merge records."""
import argparse
import collections
import csv
import hashlib
import itertools
import json
import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC', value or '').casefold().split())


def normalize_doi(value):
    value = normalize(urllib.parse.unquote(value or ''))
    value = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)', '', value)
    return value if re.fullmatch(r'10\.\d{4,9}/\S+', value) else ''


def edition_number(value):
    value = normalize(value)
    match = re.fullmatch(r'(\d+)(?:\.|st|nd|rd|th)?\s*(?:aufl(?:age)?\.?|ed(?:ition)?\.?|édition)?', value)
    return int(match.group(1)) if match else None


def normalize_isbn(value):
    """Validate check digits; return canonical ISBN-13, not a punctuation guess."""
    value = re.sub(r'[\s\-]', '', str(value or '')).upper()
    value = re.sub(r'^ISBN(?:10|13)?:?', '', value)
    if re.fullmatch(r'\d{9}[\dX]', value):
        digits = [int(x) if x != 'X' else 10 for x in value]
        if sum((10-i)*n for i, n in enumerate(digits)) % 11:
            return ''
        value = '978' + value[:9]
        value += str((-sum(int(n)*(1 if i % 2 == 0 else 3) for i, n in enumerate(value))) % 10)
    if not re.fullmatch(r'97[89]\d{10}', value):
        return ''
    return value if sum(int(n)*(1 if i % 2 == 0 else 3) for i, n in enumerate(value)) % 10 == 0 else ''


def isbn_values(raw):
    if not raw:
        return set(), []
    values = re.split(r'[;,\r\n]+', raw)
    valid, invalid = set(), []
    for value in values:
        canonical = normalize_isbn(value.strip())
        if canonical:
            valid.add(canonical)
        elif value.strip():
            invalid.append(value.strip())
    return valid, invalid


def load_snapshot(path):
    raw = Path(path).read_bytes()
    # XML declaration syntax is ASCII; removing NULs also detects UTF-16/32 forms.
    declaration_bytes = raw.replace(b'\x00', b'').upper()
    if b'<!DOCTYPE' in declaration_bytes or b'<!ENTITY' in declaration_bytes:
        raise ValueError('DTD/entity declarations are not accepted.')
    root = ET.fromstring(raw)
    if root.tag != 'CitaviExchangeData' or root.find('References') is None:
        raise ValueError('Expected CitaviExchangeData with References.')
    persons = {}
    for person in root.findall('./Persons/*'):
        # Keep first names: collapsing to surnames would create false identities.
        persons[person.get('id')] = normalize(' '.join(person.findtext(k) or '' for k in ('FirstName', 'LastName', 'MiddleName', 'Prefix', 'Suffix')))
    relationships = {}
    for group in ('ReferenceAuthors', 'ReferenceEditors', 'ReferenceOrganizations'):
        links = {}
        for row in root.findall('./' + group + '/*'):
            ids = (row.text or '').split(';')
            links[ids[0]] = tuple(persons.get(i) or ('unresolved-person:' + i) for i in ids[1:] if i)
        relationships[group] = links
    parents = collections.defaultdict(set)
    for row in root.findall('./ReferenceReferences/*'):
        ids = (row.text or '').split(';')
        for child in ids[1:]:
            if child:
                parents[child].add(ids[0])
    records, warnings = [], []
    seen = set()
    for ref in root.find('References'):
        rid = ref.get('id')
        if not rid or rid in seen:
            raise ValueError('Missing or duplicate reference ID.')
        seen.add(rid)
        fields = {x.tag: x.text or '' for x in ref}
        isbns, invalid = isbn_values(fields.get('ISBN', ''))
        doi_raw = fields.get('DOI', '')
        doi = normalize_doi(doi_raw)
        if invalid:
            warnings.append({'id': rid, 'field': 'ISBN', 'reason': 'invalid-or-unparsed', 'values': invalid})
        if doi_raw and not doi:
            warnings.append({'id': rid, 'field': 'DOI', 'reason': 'invalid-or-unparsed', 'value': doi_raw})
        records.append({'id': rid, 'title': fields.get('Title', ''), 'fields': fields,
                        'title_key': normalize(fields.get('Title', '')),
                        'doi': doi, 'isbns': isbns,
                        'parents': tuple(sorted(parents[rid])),
                        'authors': relationships['ReferenceAuthors'].get(rid, ()),
                        'editors': relationships['ReferenceEditors'].get(rid, ()),
                        'organizations': relationships['ReferenceOrganizations'].get(rid, ())})
    return records, warnings, hashlib.sha256(raw).hexdigest()


def classify_pair(a, b):
    same_doi = bool(a['doi'] and a['doi'] == b['doi'])
    same_isbn = bool(a['isbns'] & b['isbns'])
    same_title = bool(a['title_key'] and a['title_key'] == b['title_key'])
    if not (same_doi or same_isbn or same_title):
        return None
    evidence, conflicts = [], []
    if same_doi:
        evidence.append('same-valid-doi')
    if same_isbn:
        evidence.append('same-valid-isbn13')
    if same_title:
        evidence.append('same-normalized-title')
    fields_a, fields_b = a['fields'], b['fields']
    for field in ('Subtitle', 'ReferenceType', 'Edition', 'Year', 'Volume', 'Number', 'PageRange', 'PeriodicalID'):
        x, y = normalize(fields_a.get(field, '')), normalize(fields_b.get(field, ''))
        if x and y and x != y:
            conflicts.append(field)
    for role in ('authors', 'editors', 'organizations'):
        if a[role] and b[role] and a[role] != b[role]:
            conflicts.append(role)
    if a['parents'] != b['parents'] and (a['parents'] or b['parents']):
        conflicts.append('parent')
    creator_match = any(a[role] and a[role] == b[role] for role in ('authors', 'editors', 'organizations'))
    if creator_match:
        evidence.append('same-ordered-creators-in-same-role')
    if not same_title:
        # An ISBN identifies a publication, and can occur on many chapters.
        if same_doi:
            label = 'metadata-conflict'
            conflicts.append('Title')
        else:
            label = 'shared-isbn-only'
    elif ('Edition' in conflicts and edition_number(fields_a.get('Edition')) is not None
          and edition_number(fields_b.get('Edition')) is not None
          and edition_number(fields_a.get('Edition')) != edition_number(fields_b.get('Edition'))
          and creator_match and not same_doi and not same_isbn
          and fields_a.get('ReferenceType') in ('Book','BookEdited','LegalCommentary','CollectedWorks','ConferenceProceedings')
          and not any(x in conflicts for x in ('ReferenceType','Subtitle','Volume','Number','parent','authors','editors','organizations'))):
        label = 'different-editions'
    elif same_doi or same_isbn:
        if a['doi'] and b['doi'] and a['doi'] != b['doi']:
            conflicts.append('DOI')
        if conflicts:
            label = 'metadata-conflict'
        elif not creator_match:
            label = 'possible-duplicate-missing-creators'
        elif fields_a.get('ReferenceType', '').startswith('Contribution') and not same_doi:
            label = 'possible-duplicate-contribution'
        else:
            label = 'probable-duplicate'
    elif creator_match:
        if a['doi'] and b['doi'] and a['doi'] != b['doi']:
            conflicts.append('DOI')
        if conflicts:
            label = 'related-records-review'
        elif a['isbns'] and b['isbns'] and not same_isbn:
            label = 'possible-format-variant'
        else:
            label = 'possible-duplicate'
    else:
        label = 'same-title-review'
    return {'left_id': a['id'], 'right_id': b['id'], 'left_title': a['title'], 'right_title': b['title'],
            'classification': label, 'evidence': evidence, 'conflicts': sorted(set(conflicts)),
            'missing_metadata': {side: [field for field in ('ReferenceType','Title','Year','Edition') if not record['fields'].get(field)]
                                 for side, record in (('left', a), ('right', b))},
            'left': public_record(a), 'right': public_record(b)}


def public_record(record):
    public = {k: sorted(record[k]) if isinstance(record[k], set) else record[k]
              for k in ('doi', 'isbns', 'parents', 'authors', 'editors', 'organizations')}
    public['fields'] = {k: record['fields'].get(k, '') for k in
                        ('Title','Subtitle','ReferenceType','Edition','Year','Volume','Number','PageRange','PeriodicalID','ISBN','DOI','PlaceOfPublication')}
    return public


def analyze(path):
    records, warnings, digest = load_snapshot(path)
    pairs = [candidate for a, b in itertools.combinations(records, 2) if (candidate := classify_pair(a, b))]
    return {'schema_version': 1, 'input_sha256': digest, 'reference_count': len(records),
            'candidate_pairs': len(pairs), 'classification_counts': dict(collections.Counter(p['classification'] for p in pairs)),
            'warnings': warnings, 'pairs': pairs,
            'limitations': ['Candidates require manual review; no merge, deletion or project writes.',
                            'Exact normalized titles only; fuzzy and translated title matching are not implemented.',
                            'Different ISBNs alone do not prove different editions.',
                            'Person names are evidence, not proof of identity; missing metadata reduces confidence.',
                            'PDF bytes and contents are not read; this is a metadata report.']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path, help='New report directory; will not overwrite an existing directory.')
    args = parser.parse_args()
    report = analyze(args.snapshot)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'duplicates.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    with (args.output / 'candidates.tsv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, delimiter='\t')
        writer.writerow(['classification', 'left_id', 'right_id', 'left_title', 'right_title', 'evidence', 'conflicts'])
        for row in report['pairs']:
            # Prevent spreadsheet formula interpretation in exported text cells.
            safe = lambda x: "'"+x if str(x).lstrip().startswith(('=', '+', '-', '@')) else x
            writer.writerow([safe(row[k]) for k in ('classification','left_id','right_id','left_title','right_title')] + [', '.join(row['evidence']), ', '.join(row['conflicts'])])
    summary = {'reference_count': report['reference_count'], 'candidate_pairs': report['candidate_pairs'], 'classification_counts': report['classification_counts'], 'warnings': len(report['warnings'])}
    (args.output / 'README.md').write_text('# Dubletten- und Ausgabenprüfung\n\nNur Lesebefund, keine Zusammenführung. `duplicates.json` enthält Metadaten, Belege und Konflikte; `candidates.tsv` die Übersicht. Unterschiedliche ISBNs beweisen keine unterschiedlichen Auflagen. `shared-isbn-only` bezeichnet gemeinsame Publikationskennungen, keine Dublettenbehauptung.\n\n```json\n'+json.dumps(summary,ensure_ascii=False,indent=2)+'\n```\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
