"""Read-only Citavi/Word chapter planner. No Word automation or project mutation."""
import argparse
import base64
import collections
import hashlib
import io
import json
from pathlib import Path, PureWindowsPath
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from .analyze_duplicates import isbn_values, normalize_doi

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
PLACEHOLDER = re.compile(r'CitaviPlaceholder\{([A-Za-z0-9+/=]+)\}')


def norm(value):
    return ' '.join(unicodedata.normalize('NFKC', value or '').casefold().split())


def doi(value):
    return normalize_doi(value)


def edition(value):
    value = norm(value)
    match = re.fullmatch(r'(\d+)\.?\s*(?:auflage|aufl\.?|ed\.?|edition)?', value)
    return match[1] if match else value


def safe_xml(data):
    # ElementTree never loads external entities, but reject DTD/entity input explicitly.
    declaration_bytes = data.replace(b'\x00', b'').upper()
    if b'<!DOCTYPE' in declaration_bytes or b'<!ENTITY' in declaration_bytes:
        raise ValueError('DTD/entity declarations are not supported')
    return ET.fromstring(data)


def own_nodes(node):
    yield node
    for child in node:
        if child.tag not in (W+'p', W+'del', W+'moveFrom'):
            yield from own_nodes(child)


def paragraphs(node):
    for child in node:
        if child.tag in (W+'del', W+'moveFrom'):
            continue
        if child.tag == W+'p':
            yield child
        else:
            yield from paragraphs(child)


def plain_text(value):
    """One spelling for text that looks alike: no soft hyphens, ordinary hyphens and single spaces."""
    return ' '.join(value.replace('\u00ad', '').replace('\u2011', '-').split())


def visible_text(paragraph):
    """Breaks and tabs separate words. A tab with a position is only a tab stop of the paragraph."""
    text = ''
    for n in own_nodes(paragraph):
        if n.tag == W+'t':
            text += n.text or ''
        elif n.tag == W+'noBreakHyphen':
            text += '-'
        elif n.tag in (W+'br', W+'cr') or n.tag == W+'tab' and n.get(W+'pos') is None:
            text += ' '
    return plain_text(text)


def visible_paragraphs_deep(node):
    """Numbering exposure scan also sees table/text-box paragraphs, excluding deleted blocks."""
    if node.tag in (W+'del', W+'moveFrom'):
        return
    if node.tag == W+'p':
        yield node
    for child in node:
        yield from visible_paragraphs_deep(child)


def paragraph_sources(paragraph, styles, sid):
    sources, seen = [paragraph], set()
    while sid:
        if sid in seen:
            raise ValueError('Cyclic paragraph style chain at style='+sid)
        if sid not in styles:
            raise ValueError('Missing paragraph style in chain: style='+sid)
        seen.add(sid)
        style = styles[sid]
        sources.append(style)
        parent = style.find(W+'basedOn')
        sid = parent.get(W+'val') if parent is not None else ''
    return sources


def numbering_properties(paragraph, styles, sid):
    sources = paragraph_sources(paragraph, styles, sid)
    values = {}
    for source in reversed(sources):
        for node in source.findall(W+'pPr/'+W+'numPr/*'):
            values[node.tag.removeprefix(W)] = node.get(W+'val')
    return values


def outline_level(paragraph, styles, sid):
    for source in paragraph_sources(paragraph, styles, sid):
        node = source.find(W+'pPr/'+W+'outlineLvl')
        if node is not None:
            try:
                value = int(node.get(W+'val'))
            except (ValueError, TypeError) as ex:
                raise ValueError('Invalid paragraph outline level') from ex
            if not 0 <= value <= 9:
                raise ValueError('Paragraph outline level outside range 0..9')
            return value
    return None


def person_identity(person):
    return tuple(norm(person.get(key)) for key in ('FirstName','LastName','MiddleName','Prefix','Suffix'))


def payload_entries(paragraph):
    nodes = list(own_nodes(paragraph))
    code = ''.join(n.text or '' for n in nodes if n.tag == W+'instrText')
    code += ' '.join(n.get(W+'instr', '') for n in nodes if n.tag == W+'fldSimple')
    if code.count('CitaviPlaceholder{') != len(PLACEHOLDER.findall(code)):
        raise ValueError('Incomplete or malformed Citavi field instruction')
    for match in PLACEHOLDER.finditer(code):
        payload = json.loads(base64.b64decode(match[1], validate=True).decode('utf-8'))
        registry = {}

        def register(obj):
            if isinstance(obj, dict):
                if '$id' in obj:
                    if obj['$id'] in registry:
                        raise ValueError('Duplicate JSON object ID in Citavi placeholder')
                    registry[obj['$id']] = obj
                for value in obj.values():
                    register(value)
            elif isinstance(obj, list):
                for value in obj:
                    register(value)
        register(payload)

        def resolve(obj):
            if isinstance(obj, dict) and '$ref' in obj:
                if obj['$ref'] not in registry:
                    raise ValueError('Unresolved JSON object reference')
                return registry[obj['$ref']]
            return obj
        for item in payload.get('Entries', []):
            item = resolve(item)
            cached = dict(resolve(item.get('Reference', {})))
            cached['Authors'] = [resolve(a) for a in resolve(cached.get('Authors', []))]
            yield item, cached


class ReferenceMatcher:
    def __init__(self, project):
        self.refs = {r.get('id'): r for r in project.find('References')}
        self.aliases = collections.defaultdict(set)
        self.dois = collections.defaultdict(set)
        self.titles = collections.defaultdict(set)
        self.authors = collections.defaultdict(tuple)
        persons = {p.get('id'): person_identity({c.tag:c.text for c in p}) for p in project.findall('./Persons/Person')}
        for link in project.findall('./ReferenceAuthors/OnetoN'):
            ids = (link.text or '').split(';')
            self.authors[ids[0]] = tuple(persons.get(i, ('unresolved-person:'+i,)) for i in ids[1:])
        for rid, ref in self.refs.items():
            for alias in [rid] + json.loads(ref.findtext('StaticIDs') or '[]'):
                self.aliases[alias].add(rid)
            if doi(ref.findtext('DOI')):
                self.dois[doi(ref.findtext('DOI'))].add(rid)
            self.titles[norm(ref.findtext('Title'))].add(rid)

    def conflicts(self, rid, cached):
        ref = self.refs[rid]
        conflicts = []
        for key, xmlkey, normalize in [('Doi', 'DOI', doi), ('Year', 'Year', norm), ('Edition', 'Edition', edition)]:
            a, b = normalize(cached.get(key)), normalize(ref.findtext(xmlkey))
            if a and b and a != b:
                conflicts.append(key)
        a, b = cached.get('ReferenceType'), ref.findtext('ReferenceType')
        if a and b and a != b:
            conflicts.append('ReferenceType')
        a, b = cached.get('Isbn', ''), ref.findtext('ISBN') or ''
        ai, ae = isbn_values(a)
        bi, be = isbn_values(b)
        if a and b and norm(a) != norm(b) and (ae or be or not ai.intersection(bi)):
            conflicts.append('ISBN')
        return conflicts

    def match(self, item, cached):
        ids = [item.get('ReferenceId', ''), cached.get('Id', '')] + cached.get('StaticIds', [])
        direct = {i for i in ids[:2] if i in self.refs}
        aliases = set().union(*(self.aliases.get(i, set()) for i in ids))
        candidates = direct | aliases
        if candidates:
            method = 'ID/StaticID'
        elif doi(cached.get('Doi')):
            candidates = self.dois.get(doi(cached.get('Doi')), set())
            method = 'DOI'
        else:
            candidates = set()
            method = 'title+authors+year+edition'
        if not candidates:
            # No title-only fallback. Missing edition on either side is not proof.
            people = tuple(person_identity(a) for a in cached.get('Authors', []))
            cached_isbns, invalid_isbns = isbn_values(cached.get('Isbn', ''))
            if people and cached.get('Year') and (cached.get('Edition') or cached_isbns):
                candidates = {rid for rid in self.titles[norm(cached.get('Title'))]
                              if self.authors[rid] == people
                              and norm(self.refs[rid].findtext('Year')) == norm(cached['Year'])
                              and edition(self.refs[rid].findtext('Edition')) == edition(cached.get('Edition'))
                              and (not cached_isbns or bool(cached_isbns.intersection(isbn_values(self.refs[rid].findtext('ISBN'))[0])))}
                method = 'title+authors+year+edition'
        if len(candidates) != 1:
            return None, 'ambiguous' if candidates else 'unresolved', sorted(candidates)
        rid = next(iter(candidates))
        conflicts = self.conflicts(rid, cached)
        if conflicts:
            return None, 'metadata-conflict:'+','.join(conflicts), [rid]
        return rid, method, []


class GermanLegalNumbering:
    """Explicitly scoped profile, checked against numbering.xml; not a general Word renderer."""
    def __init__(self, styles, numbering, selected):
        self.styles = {s.get(W+'styleId'): s for s in styles}
        self.nums = {n.get(W+'numId'): n for n in numbering.findall(W+'num')}
        self.abstracts = {a.get(W+'abstractNumId'): a for a in numbering.findall(W+'abstractNum')}
        self.selected = selected
        self.counter = {1: 0, 2: 0, 3: 0}
        self.abstract = None
        self.base_num_id = None
        self.used_overrides = set()

    def exposure_issues(self, body):
        targets = set()
        for sid in self.selected:
            props = numbering_properties(ET.Element(W+'p'), self.styles, sid)
            num = self.nums.get(props.get('numId'))
            if num is not None and num.find(W+'abstractNumId') is not None:
                targets.add(num.find(W+'abstractNumId').get(W+'val'))
        default_style = next((s.get(W+'styleId') for s in self.styles.values()
                              if s.get(W+'default') == '1' and s.get(W+'type') == 'paragraph'), '')
        found = []
        main_paragraphs = {id(p) for p in paragraphs(body)}
        for index, paragraph in enumerate(visible_paragraphs_deep(body)):
            node = paragraph.find(W+'pPr/'+W+'pStyle')
            sid = node.get(W+'val') if node is not None else default_style
            if sid in self.selected and id(paragraph) in main_paragraphs:
                continue
            try:
                props = numbering_properties(paragraph, self.styles, sid)
            except ValueError as ex:
                found.append('Unresolved paragraph style: paragraph='+str(index)+', style='+sid+': '+str(ex))
                continue
            num_id = props.get('numId')
            if not num_id or num_id == '0':
                continue
            num = self.nums.get(num_id)
            if num is None:
                found.append('Unknown numbering instance in document paragraph '+str(index)+': '+num_id)
                continue
            abstract = num.find(W+'abstractNumId')
            if abstract is None:
                found.append('Missing abstract numbering definition in paragraph '+str(index))
                continue
            try:
                level = int(props.get('ilvl', '0'))
            except ValueError as ex:
                raise ValueError('Invalid numbering level in document paragraph '+str(index)) from ex
            if abstract.get(W+'val') in targets and 0 <= level <= 3:
                found.append('Unselected paragraph participates in heading numbering: paragraph='+str(index)+
                             ', style='+sid+', numId='+num_id+', ilvl='+str(level))
        return found

    def label(self, paragraph, sid):
        try:
            return self._label(paragraph, sid)
        except (KeyError, AttributeError, IndexError, TypeError) as ex:
            raise ValueError('Missing or unsupported numbering definition for heading style '+sid+': '+str(ex)) from ex

    def _label(self, paragraph, sid):
        props = numbering_properties(paragraph, self.styles, sid)
        if props.get('numId') == '0':
            raise ValueError('Heading numbering is explicitly disabled (numId=0) for style '+sid)
        num_id, level = props['numId'], int(props['ilvl'])
        if level != self.selected.index(sid)+1:
            raise ValueError('Unsupported heading numbering level')
        num = self.nums[num_id]
        aid = num.find(W+'abstractNumId').get(W+'val')
        if self.abstract is None:
            self.abstract = aid
            self.base_num_id = num_id
        if aid != self.abstract:
            raise ValueError('Different numbering definitions in selected headings')
        abstract = self.abstracts[aid]
        definitions = {int(l.get(W+'ilvl')): l for l in abstract.findall(W+'lvl')}
        for ilvl, fmt, text in [(1, 'ordinalText', '%2r Abschnitt'), (2, 'decimal', '§ %3'), (3, 'upperLetter', '%4.')]:
            definition = definitions[ilvl]
            if definition.find(W+'numFmt').get(W+'val') != fmt or definition.find(W+'lvlText').get(W+'val') != text:
                raise ValueError('Unsupported German legal numbering definition')
            if ilvl in (1, 2) and definition.find(W+'lvlRestart').get(W+'val') != '0':
                raise ValueError('Unsupported numbering restart')
            restart = definition.find(W+'lvlRestart')
            if ilvl == 3 and restart is not None and restart.get(W+'val') != '3':
                raise ValueError('Unsupported letter numbering restart')
            if definition.find(W+'start').get(W+'val') != '1':
                raise ValueError('Unsupported numbering start')
        override = num.find(W+f'lvlOverride[@{W}ilvl="{level}"]')
        if num_id != self.base_num_id and override is None:
            raise ValueError('Independent numbering instance without supported override')
        if override is not None:
            if override.find(W+'lvl') is not None:
                raise ValueError('Overridden numbering format unsupported')
            start = override.find(W+'startOverride')
            if start is None:
                raise ValueError('Unsupported numbering override')
            key = (num_id, level)
            if key not in self.used_overrides:
                self.counter[level] = int(start.get(W+'val'))-1
                self.used_overrides.add(key)
        self.counter[level] += 1
        if level in (1, 2):
            self.counter[3] = 0
        n = self.counter[level]
        if level == 1:
            ordinals = ['Erster','Zweiter','Dritter','Vierter','Fünfter','Sechster','Siebenter','Achter','Neunter','Zehnter']
            if n > len(ordinals):
                raise ValueError('Ordinal outside supported range')
            return ordinals[n-1]+' Abschnitt'
        if level == 2:
            return '§ '+str(n)
        if n > 26:
            raise ValueError('Letter numbering outside supported range')
        return chr(64+n)+'.'


def plan_chapters(word, snapshot, profile):
    word, snapshot = Path(word), Path(snapshot)
    word_bytes, snapshot_bytes = word.read_bytes(), snapshot.read_bytes()
    return plan_chapters_bytes(word_bytes, snapshot_bytes, profile)


def binding_issue(bindings, connection_id):
    """Why the Word file does not clearly belong to the project of the snapshot, or ""."""
    if len(bindings) > 1:
        return 'Word names more than one project'
    value = bindings[0] if bindings else ''
    if not value or not connection_id:
        return 'Word/project binding could not be verified'
    if value.startswith('CloudProjectKey='):  # "CloudProjectKey=...; ProjectName=..."
        keys = [part.strip().removeprefix('CloudProjectKey=').strip() for part in value.split(';')
                if part.strip().startswith('CloudProjectKey=')]
        same = keys == [connection_id]  # A cloud key is compared exactly.
    else:
        same = PureWindowsPath(value) == PureWindowsPath(connection_id)
    return '' if same else 'Word is linked to a different project than the snapshot'


def plan_chapters_bytes(word_bytes, snapshot_bytes, profile):
    project = safe_xml(snapshot_bytes)
    if project.tag != 'CitaviExchangeData' or project.find('References') is None:
        raise ValueError('Expected a Citavi XML snapshot')
    matcher = ReferenceMatcher(project)
    selected = profile['heading_styles']
    if (not isinstance(selected, list) or not 1 <= len(selected) <= 3
            or any(not isinstance(style, str) or not style for style in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError('Choose 1–3 distinct heading styles')
    numbering_mode = profile.get('numbering', 'none')
    if numbering_mode not in ('none', 'german-law-v1'):
        raise ValueError('Unknown numbering profile')
    allowed_direct = profile.get('allowed_direct_children', {})
    if not isinstance(allowed_direct, dict):
        raise ValueError('allowed_direct_children must map selected parent styles to child style lists')
    for parent, children in allowed_direct.items():
        if (parent not in selected or not isinstance(children, list) or not children
                or any(not isinstance(child, str) or not child for child in children)
                or len(children) != len(set(children))):
            raise ValueError('Invalid allowed_direct_children parent or child list')
        for child in children:
            if child not in selected or selected.index(child) <= selected.index(parent)+1:
                raise ValueError('allowed_direct_children only permits explicit skipped selected levels')
    if allowed_direct and numbering_mode != 'german-law-v1':
        raise ValueError('Direct-child exceptions require validated german-law-v1 numbering')
    rows, headings, issues = [], [], []
    anchors = {'footnote': collections.defaultdict(set), 'endnote': collections.defaultdict(set)}
    with zipfile.ZipFile(io.BytesIO(word_bytes)) as z:
        bindings = []
        if 'docProps/custom.xml' in z.namelist():
            bindings = [''.join(n.itertext()) for n in safe_xml(z.read('docProps/custom.xml'))
                        if n.get('name') == 'CitaviDocumentProperty_8']
        word_project_path = bindings[0] if bindings else ''
        if word_project_path.startswith('CloudProjectKey='):
            word_project_path = word_project_path.removeprefix('CloudProjectKey=').split(';', 1)[0].strip()
        issue = binding_issue(bindings, project.get('ConnectionIdentifier', ''))
        if issue:
            issues.append(issue)
        doc = safe_xml(z.read('word/document.xml'))
        styles = safe_xml(z.read('word/styles.xml'))
        styles_by_id = {s.get(W+'styleId'):s for s in styles}
        default_style = next((s.get(W+'styleId') for s in styles
                              if s.get(W+'default') == '1' and s.get(W+'type') == 'paragraph'), '')
        numbered = GermanLegalNumbering(styles, safe_xml(z.read('word/numbering.xml')), selected) if numbering_mode == 'german-law-v1' else None
        if numbered:
            issues.extend(numbered.exposure_issues(doc.find(W+'body')))
        stack = {}
        stack_outlines = {}
        invalid_context = False

        def citations(p, paths, story, location):
            for item, cached in payload_entries(p):
                rid, method, candidates = matcher.match(item, cached)
                for path in paths or {()}:
                    row = {'referenceId': rid, 'resolvedReferenceId': rid, 'referenceMatch': method, 'wordReferenceId': item.get('ReferenceId', ''), 'title': cached.get('Title', ''),
                           'path': list(path), 'story': story, 'location': location, 'match': method, 'candidates': candidates}
                    if not path:
                        row['referenceId'] = None
                        row['match'] = 'unanchored-or-before-first-heading'
                    rows.append(row)
        for index, p in enumerate(paragraphs(doc.find(W+'body'))):
            for box in p.iter(W+'txbxContent'):
                if 'CitaviPlaceholder' in ''.join(n.text or '' for n in box.iter(W+'instrText')) or any('CitaviPlaceholder' in n.get(W+'instr','') for n in box.iter(W+'fldSimple')):
                    issues.append('Citavi field inside unsupported text box')
            style = p.find(W+'pPr/'+W+'pStyle')
            sid = style.get(W+'val') if style is not None else default_style
            try:
                current_outline = outline_level(p, styles_by_id, sid)
            except ValueError as ex:
                if sid in selected:
                    raise ValueError('Unsafe selected heading style: paragraph='+str(index)+', style='+sid+': '+str(ex)) from ex
                issue = 'Unresolved paragraph style: paragraph='+str(index)+', style='+sid+': '+str(ex)
                if issue not in issues:
                    issues.append(issue)
                stack = {}
                stack_outlines = {}
                invalid_context = True
                citations(p, {()}, 'document', index)
                for node in own_nodes(p):
                    for kind in anchors:
                        if node.tag == W+kind+'Reference':
                            anchors[kind][node.get(W+'id')].add(())
                continue
            affected = [level for level in stack if stack_outlines.get(level) is None
                        or (current_outline is not None and current_outline <= stack_outlines[level])]
            if (sid not in selected and current_outline is not None and current_outline < 9
                    and affected):
                issues.append('Unselected heading boundary: paragraph='+str(index)+', style='+sid+
                              ', outlineLvl='+str(current_outline))
                boundary = min(affected)
                stack = {k:v for k,v in stack.items() if k < boundary}
                stack_outlines = {k:v for k,v in stack_outlines.items() if k in stack}
                invalid_context = True
            if sid in selected:
                level = selected.index(sid)
                text = visible_text(p)
                deleted_mark = p.find(W+'pPr/'+W+'rPr/'+W+'del') is not None
                deleted_text = not text and any(n.tag in (W+'del', W+'moveFrom') for n in p.iter())
                if deleted_mark or deleted_text:
                    issues.append('Tracked-deleted heading requires review: paragraph='+str(index)+', style='+sid)
                    stack = {k:v for k,v in stack.items() if k < level}
                    invalid_context = True
                    citations(p, {()}, 'document', index)
                    continue
                if not text:
                    raise ValueError('Empty selected heading')
                missing_parent = any(parent not in stack for parent in range(level))
                nearest = max((parent for parent in stack if parent < level), default=-1)
                direct_allowed = (missing_parent and nearest >= 0 and nearest < level
                                  and sid in allowed_direct.get(selected[nearest], []))
                if missing_parent and not direct_allowed:
                    issues.append('Skipped heading level: paragraph='+str(index)+', style='+sid)
                    stack = {k:v for k,v in stack.items() if k < level}
                    invalid_context = True
                    citations(p, {()}, 'document', index)
                    continue
                if numbered:
                    text = numbered.label(p, sid)+' '+text
                elif numbering_properties(p, styles_by_id, sid).get('numId', '0') != '0':
                    raise ValueError('Numbered heading requires a supported numbering profile')
                stack = {k: v for k, v in stack.items() if k < level}
                stack[level] = text
                stack_outlines = {k:v for k,v in stack_outlines.items() if k in stack}
                stack_outlines[level] = current_outline
                invalid_context = False
                path = tuple(stack[k] for k in sorted(stack))
                if path in headings:
                    raise ValueError('Repeated chapter path; cannot safely create separate categories')
                headings.append(path)
            path = () if invalid_context else tuple(stack[k] for k in sorted(stack))
            for node in own_nodes(p):
                for kind in anchors:
                    if node.tag == W+kind+'Reference':
                        anchors[kind][node.get(W+'id')].add(path)
            citations(p, {path}, 'document', index)
        for kind in anchors:
            part = 'word/'+kind+'s.xml'
            if part in z.namelist():
                for note in safe_xml(z.read(part)).findall(W+kind):
                    if note.get(W+'type') in ('separator', 'continuationSeparator'):
                        continue
                    nid = note.get(W+'id')
                    for p in paragraphs(note):
                        citations(p, anchors[kind].get(nid, set()), kind, nid)
        supported = {'word/document.xml', 'word/footnotes.xml', 'word/endnotes.xml'}
        for name in z.namelist():
            if name.startswith('word/') and name.endswith('.xml') and name not in supported:
                other=safe_xml(z.read(name))
                codes=''.join(n.text or '' for n in other.iter(W+'instrText'))
                codes+=''.join(n.get(W+'instr','') for n in other.iter(W+'fldSimple'))
                if 'CitaviPlaceholder' in codes:
                    issues.append('Citavi field in unsupported document part: '+name)
    if not rows:
        issues.append('No supported Citavi citations found')
    unresolved = [r for r in rows if not r['referenceId']]
    assignments = collections.defaultdict(set)
    for row in rows:
        if row['referenceId']:
            assignments[row['referenceId']].add(tuple(row['path']))
    categories = set()
    for paths in assignments.values():
        for path in paths:
            categories.update(path[:n] for n in range(1, len(path)+1))
    categories.update(h for h in headings if len(h) == 1)
    return {'schema': 1, 'word_sha256': hashlib.sha256(word_bytes).hexdigest(),
            'snapshot_sha256': hashlib.sha256(snapshot_bytes).hexdigest(),
            'project_connection': project.get('ConnectionIdentifier', ''), 'profile': profile,
            'word_project_path': word_project_path,
            'citations': len(rows), 'matched_sources': len(assignments), 'links': sum(map(len, assignments.values())),
            'identified_sources': len({r['resolvedReferenceId'] for r in rows if r['resolvedReferenceId']}),
            'ready_for_review': not unresolved and not issues, 'unresolved': unresolved, 'issues': issues,
            'categories': [list(p) for p in headings if p in categories],
            'assignments': [{'id': rid, 'title': matcher.refs[rid].findtext('Title') or '', 'paths': [list(p) for p in sorted(paths)]}
                            for rid, paths in sorted(assignments.items())], 'evidence': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--word', required=True, type=Path)
    parser.add_argument('--snapshot', required=True, type=Path)
    parser.add_argument('--profile', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output already exists; choose a new filename')
    plan = plan_chapters(args.word, args.snapshot, json.loads(args.profile.read_text(encoding='utf-8-sig')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: plan[k] for k in ('citations', 'matched_sources', 'links', 'ready_for_review', 'issues')}))


if __name__ == '__main__':
    main()
