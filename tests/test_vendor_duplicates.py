import importlib.util
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from citavi_bridge_mcp.vendor import analyze_duplicates as d


def record(id, **changes):
    fields = {'Title':'Example work','ReferenceType':'Book','Year':'2024','Edition':'2','ISBN':'9780306406157','DOI':''}
    fields.update(changes.pop('fields', {}))
    value = {'id':id,'title':fields['Title'],'fields':fields,'title_key':d.normalize(fields['Title']),
             'doi':d.normalize_doi(fields['DOI']),'isbns':d.isbn_values(fields['ISBN'])[0],
             'parents':(),'authors':('ada example',),'editors':(),'organizations':()}
    value.update(changes)
    return value


class DuplicateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory(prefix='citavi-duplicates-')
        cls.addClassCleanup(cls._temporary.cleanup)
        cls.temp_root = Path(cls._temporary.name)

    def pair(self, **kwargs):
        return d.classify_pair(record('a'), record('b', **kwargs))

    def test_isbn10_equivalence(self):
        self.assertEqual(d.normalize_isbn('0-306-40615-2'), '9780306406157')

    def test_isbn_check_digit(self):
        self.assertEqual(d.normalize_isbn('9780306406158'), '')
        self.assertEqual(d.normalize_isbn('0306406153'), '')

    def test_isbn_prefix(self):
        self.assertEqual(d.normalize_isbn('ISBN-13: 978-0-306-40615-7'), '9780306406157')

    def test_doi_url(self):
        self.assertEqual(d.normalize_doi('HTTPS://DX.DOI.ORG/10.1234/ABC'), '10.1234/abc')

    def test_bad_doi(self):
        self.assertEqual(d.normalize_doi('not-a-doi'), '')

    def test_probable_duplicate(self):
        self.assertEqual(self.pair()['classification'],'probable-duplicate')

    def test_subtitle_conflict(self):
        a=record('a',fields={'Subtitle':'One'});b=record('b',fields={'Subtitle':'Two'})
        self.assertEqual(d.classify_pair(a,b)['classification'],'metadata-conflict')

    def test_author_conflict(self):
        self.assertIn('authors',self.pair(authors=('other person',))['conflicts'])
        self.assertEqual(self.pair(authors=('other person',))['classification'],'metadata-conflict')

    def test_missing_authors(self):
        self.assertEqual(self.pair(authors=())['classification'],'possible-duplicate-missing-creators')

    def test_parent_conflict(self):
        self.assertEqual(self.pair(parents=('another-parent',))['classification'],'metadata-conflict')

    def test_type_conflict(self):
        self.assertIn('ReferenceType',self.pair(fields={'ReferenceType':'Contribution'})['conflicts'])

    def test_different_explicit_editions(self):
        self.assertEqual(self.pair(fields={'ISBN':'9781861972712','Edition':'3. Auflage'})['classification'],'different-editions')

    def test_same_edition_spelling_not_different_editions(self):
        self.assertNotEqual(self.pair(fields={'ISBN':'9781861972712','Edition':'2. Auflage'})['classification'],'different-editions')

    def test_different_subtitle_prevents_edition_label(self):
        a=record('a',fields={'Subtitle':'Civil law'});b=record('b',fields={'Subtitle':'Criminal law','ISBN':'9781861972712','Edition':'3'})
        self.assertNotEqual(d.classify_pair(a,b)['classification'],'different-editions')

    def test_contribution_edition_alone_not_book_edition(self):
        a=record('a',fields={'ReferenceType':'Contribution'});b=record('b',fields={'ReferenceType':'Contribution','ISBN':'9781861972712','Edition':'3'})
        self.assertNotEqual(d.classify_pair(a,b)['classification'],'different-editions')

    def test_missing_metadata_visible(self):
        self.assertEqual(self.pair(fields={'Year':''})['missing_metadata']['right'],['Year'])

    def test_isbn_only_not_edition_evidence(self):
        self.assertEqual(self.pair(fields={'ISBN':'9781861972712'})['classification'],'possible-format-variant')

    def test_year_only_not_edition_evidence(self):
        self.assertEqual(self.pair(fields={'ISBN':'','Year':'2025'})['classification'],'related-records-review')

    def test_shared_isbn_chapters_not_duplicate(self):
        self.assertEqual(self.pair(fields={'Title':'Other chapter','ReferenceType':'Contribution'})['classification'],'shared-isbn-only')

    def test_same_doi_conflicting_titles(self):
        a=record('a',fields={'DOI':'10.1234/abc'});b=record('b',fields={'DOI':'doi:10.1234/ABC','Title':'Other'})
        self.assertEqual(d.classify_pair(a,b)['classification'],'metadata-conflict')

    def test_author_order_preserved(self):
        a=record('a',authors=('a','b'));b=record('b',authors=('b','a'))
        self.assertIn('authors',d.classify_pair(a,b)['conflicts'])

    def test_no_candidate_when_no_evidence(self):
        self.assertIsNone(self.pair(fields={'Title':'Other','ISBN':''}))

    def test_same_title_different_creators_review(self):
        self.assertEqual(self.pair(fields={'ISBN':''},authors=('other',))['classification'],'same-title-review')

    def test_same_doi_different_edition_conflict(self):
        a=record('a',fields={'DOI':'10.1234/a'});b=record('b',fields={'DOI':'10.1234/a','Edition':'3','ISBN':''})
        self.assertEqual(d.classify_pair(a,b)['classification'],'metadata-conflict')

    def test_duplicate_doi_title_type_year_creators(self):
        a=record('a',fields={'DOI':'10.1234/a','ISBN':''});b=record('b',fields={'DOI':'https://doi.org/10.1234/a','ISBN':''})
        self.assertEqual(d.classify_pair(a,b)['classification'],'probable-duplicate')

    def test_private_notes_not_exported(self):
        result=d.public_record(record('a',fields={'Notes':'PRIVATE'}))
        self.assertNotIn('Notes',result['fields'])

    def test_snapshot_relationships_and_invalid_identifier_warning(self):
        xml='''<CitaviExchangeData><Persons><Person id="p"><FirstName>Ada</FirstName><LastName>Example</LastName></Person></Persons><References><Reference id="parent"><Title>Book</Title><ReferenceType>BookEdited</ReferenceType></Reference><Reference id="child"><Title>Chapter</Title><ReferenceType>Contribution</ReferenceType><ISBN>broken</ISBN></Reference></References><ReferenceAuthors><OnetoN>child;p</OnetoN></ReferenceAuthors><ReferenceReferences><OnetoN>parent;child</OnetoN></ReferenceReferences></CitaviExchangeData>'''
        with tempfile.TemporaryDirectory(dir=self.temp_root) as tmp:
            path=Path(tmp)/'snapshot.xml';path.write_text(xml,encoding='utf-8')
            refs,warnings,_=d.load_snapshot(path)
        self.assertEqual(refs[1]['parents'],('parent',))
        self.assertEqual(refs[1]['authors'],('ada example',))
        self.assertEqual(len(warnings),1)

    def test_duplicate_reference_id_rejected(self):
        with tempfile.TemporaryDirectory(dir=self.temp_root) as tmp:
            path=Path(tmp)/'snapshot.xml';path.write_text('<CitaviExchangeData><References><Reference id="x"/><Reference id="x"/></References></CitaviExchangeData>')
            with self.assertRaises(ValueError):d.load_snapshot(path)

    def test_entity_declaration_rejected(self):
        with tempfile.TemporaryDirectory(dir=self.temp_root) as tmp:
            path=Path(tmp)/'snapshot.xml';path.write_text('<!DOCTYPE x [<!ENTITY y "z">]><CitaviExchangeData><References/></CitaviExchangeData>')
            with self.assertRaises(ValueError):d.load_snapshot(path)

    def test_utf16_entity_declaration_rejected(self):
        with tempfile.TemporaryDirectory(dir=self.temp_root) as tmp:
            path=Path(tmp)/'snapshot.xml';path.write_bytes('<!DOCTYPE x [<!ENTITY y "z">]><CitaviExchangeData><References/></CitaviExchangeData>'.encode('utf-16'))
            with self.assertRaises(ValueError):d.load_snapshot(path)


if __name__ == '__main__':
    unittest.main()
