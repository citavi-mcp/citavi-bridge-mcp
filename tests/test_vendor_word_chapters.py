import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as E
import zipfile


from citavi_bridge_mcp.vendor.plan_word_chapters import ReferenceMatcher, GermanLegalNumbering, W, payload_entries, plan_chapters, numbering_properties, safe_xml


def snapshot(records):
    root = E.Element('CitaviExchangeData', ConnectionIdentifier='C:\\Synthetic\\Test.ctv6')
    refs = E.SubElement(root, 'References')
    for rid, fields in records:
        ref = E.SubElement(refs, 'Reference', id=rid)
        for key, value in fields.items():
            E.SubElement(ref, key).text = value
    return root


def p(text='', style=None):
    node = E.Element(W+'p')
    if style:
        E.SubElement(E.SubElement(node, W+'pPr'), W+'pStyle').set(W+'val', style)
    E.SubElement(E.SubElement(node, W+'r'), W+'t').text = text
    return node


def citation(rid='r1', simple=False):
    payload = {'Entries': [{'ReferenceId': rid, 'Reference': {'Title': 'Work', 'Year': '2020'}}]}
    code = ' ADDIN CitaviPlaceholder{'+base64.b64encode(json.dumps(payload).encode()).decode()+'} '
    node = p()
    if simple:
        E.SubElement(node, W+'fldSimple').set(W+'instr', code)
    else:
        E.SubElement(E.SubElement(node, W+'r'), W+'instrText').text = code
    return node


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.root = snapshot([('r1', {'Title':'Work','Year':'2020','Edition':'2. Auflage','DOI':'10.1234/abc','StaticIDs':'["old"]'})])
        self.matcher = ReferenceMatcher(self.root)

    def test_static_id(self):
        self.assertEqual(self.matcher.match({'ReferenceId':'old'}, {})[:2], ('r1','ID/StaticID'))

    def test_doi_url(self):
        self.assertEqual(self.matcher.match({}, {'Doi':'https://doi.org/10.1234/ABC'})[:2], ('r1','DOI'))

    def test_wrong_edition_even_with_exact_id(self):
        self.assertIsNone(self.matcher.match({'ReferenceId':'r1'}, {'Edition':'3'})[0])

    def test_wrong_year_even_with_exact_id(self):
        self.assertIsNone(self.matcher.match({'ReferenceId':'r1'}, {'Year':'2025'})[0])

    def test_conflicting_direct_and_static_identity(self):
        extra = E.SubElement(self.root.find('References'), 'Reference', id='r2')
        E.SubElement(extra, 'StaticIDs').text = '["alias"]'
        matcher = ReferenceMatcher(self.root)
        self.assertEqual(matcher.match({'ReferenceId':'r1'}, {'StaticIds':['alias']})[1], 'ambiguous')

    def test_no_title_only_match(self):
        self.assertIsNone(self.matcher.match({}, {'Title':'Work'})[0])

    def test_author_year_fallback(self):
        people = E.SubElement(self.root, 'Persons')
        E.SubElement(E.SubElement(people, 'Person', id='p1'), 'LastName').text = 'Example'
        E.SubElement(E.SubElement(self.root, 'ReferenceAuthors'), 'OnetoN').text = 'r1;p1'
        matcher = ReferenceMatcher(self.root)
        cached = {'Title':'Work','Authors':[{'LastName':'Example'}],'Year':'2020','Edition':'2'}
        self.assertEqual(matcher.match({}, cached)[0], 'r1')
        cached['Edition'] = ''
        self.assertIsNone(matcher.match({}, cached)[0])

    def test_simple_fields(self):
        self.assertEqual(len(list(payload_entries(citation(simple=True)))), 1)

    def test_same_surname_different_given_name_not_matched(self):
        people=E.SubElement(self.root,'Persons');person=E.SubElement(people,'Person',id='p1')
        E.SubElement(person,'FirstName').text='John';E.SubElement(person,'LastName').text='Smith'
        E.SubElement(E.SubElement(self.root,'ReferenceAuthors'),'OnetoN').text='r1;p1'
        matcher=ReferenceMatcher(self.root)
        self.assertIsNone(matcher.match({}, {'Title':'Work','Year':'2020','Edition':'2','Authors':[{'FirstName':'Jane','LastName':'Smith'}]})[0])

    def test_conflicting_isbn_even_with_exact_id(self):
        E.SubElement(self.root.find('References/Reference'),'ISBN').text='9780306406157'
        self.assertIsNone(self.matcher.match({'ReferenceId':'r1'}, {'Isbn':'9783161484100'})[0])

    def test_equivalent_isbn10_and_13(self):
        E.SubElement(self.root.find('References/Reference'),'ISBN').text='9780306406157'
        self.assertEqual(self.matcher.match({'ReferenceId':'r1'}, {'Isbn':'0-306-40615-2'})[0],'r1')

    def test_utf16_dtd_rejected(self):
        with self.assertRaises(ValueError):safe_xml('<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'.encode('utf-16'))

    def test_malformed_instruction_rejected(self):
        node = p()
        E.SubElement(node, W+'instrText').text = 'CitaviPlaceholder{broken-}'
        with self.assertRaises(ValueError):
            list(payload_entries(node))


class ChapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='citavi-word-')
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.snapshot = self.folder/'snapshot.xml'
        self.snapshot.write_bytes(E.tostring(snapshot([('r1', {'Title':'Work','Year':'2020'})])))
        self.profile = {'heading_styles':['H1','H2'], 'numbering':'none'}

    def run_doc(self, content, footnotes=None, header=None, binding='C:\\Synthetic\\Test.ctv6'):
        doc = E.Element(W+'document'); body = E.SubElement(doc, W+'body')
        body.extend(content)
        file = self.folder/'word.docx'
        with zipfile.ZipFile(file, 'w') as archive:
            archive.writestr('word/document.xml', E.tostring(doc))
            styles=E.Element(W+'styles')
            for sid in ('H1','H2'):
                E.SubElement(styles,W+'style').set(W+'styleId',sid)
            archive.writestr('word/styles.xml', E.tostring(styles))
            if binding is not None:
                props=E.Element('Properties');prop=E.SubElement(props,'property',name='CitaviDocumentProperty_8')
                E.SubElement(prop,'value').text=binding
                archive.writestr('docProps/custom.xml',E.tostring(props))
            if footnotes is not None:
                archive.writestr('word/footnotes.xml', E.tostring(footnotes))
            if header is not None:
                archive.writestr('word/header1.xml', E.tostring(header))
        return plan_chapters(file, self.snapshot, self.profile)

    def test_main_citation_path(self):
        plan = self.run_doc([p('Chapter','H1'),p('Part','H2'),citation()])
        self.assertEqual(plan['assignments'][0]['paths'], [['Chapter','Part']])
        self.assertTrue(plan['ready_for_review'])

    def test_footnote_uses_anchor_location(self):
        first = p('Anchor');E.SubElement(first, W+'footnoteReference').set(W+'id','1')
        notes = E.Element(W+'footnotes');note = E.SubElement(notes, W+'footnote');note.set(W+'id','1');note.append(citation())
        plan = self.run_doc([p('First','H1'),first,p('Second','H1')], notes)
        self.assertEqual(plan['assignments'][0]['paths'], [['First']])

    def test_unanchored_note_is_unresolved(self):
        notes = E.Element(W+'footnotes');note=E.SubElement(notes,W+'footnote');note.set(W+'id','2');note.append(citation())
        plan = self.run_doc([p('Chapter','H1')], notes)
        self.assertFalse(plan['ready_for_review'])
        self.assertEqual(plan['matched_sources'],0)

    def test_deleted_citation_ignored(self):
        deleted = E.Element(W+'del');deleted.append(citation())
        plan = self.run_doc([p('Chapter','H1'),deleted,citation()])
        self.assertEqual(plan['citations'],1)

    def test_before_first_heading_unresolved(self):
        self.assertFalse(self.run_doc([citation(),p('Chapter','H1')])['ready_for_review'])

    def test_unsupported_header_blocks_ready(self):
        plan = self.run_doc([p('Chapter','H1'),citation()], header=citation())
        self.assertFalse(plan['ready_for_review'])
        self.assertIn('header1',plan['issues'][0])

    def test_repeated_path_rejected(self):
        with self.assertRaises(ValueError):
            self.run_doc([p('Chapter','H1'),citation(),p('Chapter','H1')])

    def test_numbering_not_silently_dropped(self):
        heading=p('Chapter','H1');E.SubElement(E.SubElement(heading.find(W+'pPr'),W+'numPr'),W+'numId').set(W+'val','1')
        with self.assertRaises(ValueError):
            self.run_doc([heading,citation()])

    def test_textbox_blocks_ready(self):
        outer=p();box=E.SubElement(outer,W+'txbxContent');box.append(citation())
        plan=self.run_doc([p('Chapter','H1'),citation(),outer])
        self.assertFalse(plan['ready_for_review'])
        self.assertIn('text box',plan['issues'][0])

    def test_no_citations_not_ready(self):
        self.assertFalse(self.run_doc([p('Chapter','H1')])['ready_for_review'])

    def test_wrong_project_binding_blocks_ready(self):
        plan=self.run_doc([p('Chapter','H1'),citation()],binding='C:\\Other\\Original.ctv6')
        self.assertFalse(plan['ready_for_review'])
        self.assertIn('different project',plan['issues'][0])

    def test_missing_project_binding_blocks_ready(self):
        self.assertFalse(self.run_doc([p('Chapter','H1'),citation()],binding=None)['ready_for_review'])


class NumberingTests(unittest.TestCase):
    def setUp(self):
        self.styles=E.Element(W+'styles');self.numbering=E.Element(W+'numbering')
        abstract=E.SubElement(self.numbering,W+'abstractNum');abstract.set(W+'abstractNumId','40')
        for level,fmt,text in [(1,'ordinalText','%2r Abschnitt'),(2,'decimal','§ %3'),(3,'upperLetter','%4.')]:
            style=E.SubElement(self.styles,W+'style');style.set(W+'styleId','H'+str(level))
            num=E.SubElement(E.SubElement(style,W+'pPr'),W+'numPr')
            E.SubElement(style.find(W+'pPr'),W+'outlineLvl').set(W+'val',str(level))
            for key,value in [('numId','1'),('ilvl',str(level))]:E.SubElement(num,W+key).set(W+'val',value)
            lvl=E.SubElement(abstract,W+'lvl');lvl.set(W+'ilvl',str(level))
            for key,value in [('start','1'),('numFmt',fmt),('lvlText',text)]:E.SubElement(lvl,W+key).set(W+'val',value)
            if level in (1,2):E.SubElement(lvl,W+'lvlRestart').set(W+'val','0')
        num=E.SubElement(self.numbering,W+'num');num.set(W+'numId','1');E.SubElement(num,W+'abstractNumId').set(W+'val','40')
        self.resolver=GermanLegalNumbering(self.styles,self.numbering,['H1','H2','H3'])

    def test_section_paragraph_letter_restarts(self):
        self.assertEqual(self.resolver.label(p(),'H1'),'Erster Abschnitt')
        self.assertEqual(self.resolver.label(p(),'H2'),'§ 1')
        self.assertEqual(self.resolver.label(p(),'H3'),'A.')
        self.assertEqual(self.resolver.label(p(),'H3'),'B.')
        self.assertEqual(self.resolver.label(p(),'H2'),'§ 2')
        self.assertEqual(self.resolver.label(p(),'H3'),'A.')
        self.assertEqual(self.resolver.label(p(),'H1'),'Zweiter Abschnitt')
        self.assertEqual(self.resolver.label(p(),'H2'),'§ 3')

    def test_changed_definition_rejected(self):
        self.numbering.find('.//'+W+'numFmt').set(W+'val','decimal')
        with self.assertRaises(ValueError):self.resolver.label(p(),'H1')

    def test_direct_start_override(self):
        num=E.SubElement(self.numbering,W+'num');num.set(W+'numId','22');E.SubElement(num,W+'abstractNumId').set(W+'val','40')
        override=E.SubElement(num,W+'lvlOverride');override.set(W+'ilvl','3');E.SubElement(override,W+'startOverride').set(W+'val','5')
        self.resolver=GermanLegalNumbering(self.styles,self.numbering,['H1','H2','H3'])
        paragraph=p();numpr=E.SubElement(E.SubElement(paragraph,W+'pPr'),W+'numPr');E.SubElement(numpr,W+'numId').set(W+'val','22')
        self.assertEqual(self.resolver.label(paragraph,'H3'),'E.')
        self.assertEqual(self.resolver.label(paragraph,'H3'),'F.')

    def test_continuous_letter_restart_rejected(self):
        lvl=self.numbering.find(W+'abstractNum').findall(W+'lvl')[2]
        E.SubElement(lvl,W+'lvlRestart').set(W+'val','0')
        with self.assertRaises(ValueError):self.resolver.label(p(),'H3')

    def test_independent_num_instance_rejected(self):
        self.resolver.label(p(),'H1')
        num=E.SubElement(self.numbering,W+'num');num.set(W+'numId','22');E.SubElement(num,W+'abstractNumId').set(W+'val','40')
        self.resolver.nums['22']=num
        paragraph=p();pr=E.SubElement(E.SubElement(paragraph,W+'pPr'),W+'numPr');E.SubElement(pr,W+'numId').set(W+'val','22')
        with self.assertRaises(ValueError):self.resolver.label(paragraph,'H2')

    def test_inherited_numbering_detected(self):
        child=E.SubElement(self.styles,W+'style');child.set(W+'styleId','Child')
        E.SubElement(child,W+'basedOn').set(W+'val','H2')
        styles={s.get(W+'styleId'):s for s in self.styles}
        self.assertEqual(numbering_properties(p(),styles,'Child')['numId'],'1')


class ExternalWordRegressionTests(unittest.TestCase):
    def setUp(self):
        NumberingTests.setUp(self)
        self.tmp=tempfile.TemporaryDirectory(prefix='citavi-word-numbering-');self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.snap=self.folder/'snapshot.xml'
        self.snap.write_bytes(E.tostring(snapshot([('r1',{'Title':'Work','Year':'2020'})])))

    def plan(self, content, profile=None, footnotes=None):
        doc=E.Element(W+'document');E.SubElement(doc,W+'body').extend(content)
        props=E.Element('Properties');prop=E.SubElement(props,'property',name='CitaviDocumentProperty_8')
        E.SubElement(prop,'value').text='C:\\Synthetic\\Test.ctv6'
        path=self.folder/'word.docx'
        with zipfile.ZipFile(path,'w') as z:
            for name,root in [('word/document.xml',doc),('word/styles.xml',self.styles),
                              ('word/numbering.xml',self.numbering),('docProps/custom.xml',props)]:
                z.writestr(name,E.tostring(root))
            if footnotes is not None:z.writestr('word/footnotes.xml',E.tostring(footnotes))
        return plan_chapters(path,self.snap,profile or {'heading_styles':['H1','H2','H3'],'numbering':'german-law-v1'})

    def direct_profile(self):
        return {'heading_styles':['H1','H2','H3'],'numbering':'german-law-v1',
                'allowed_direct_children':{'H1':['H3']}}

    def test_V9101_intermediate_outline_boundary(self):
        self.add_style('Exkurs',outline=2)
        plan=self.plan([p('Section','H1'),p('Prior','H2'),citation(),p('Exkurs','Exkurs'),citation()])
        self.assertFalse(plan['ready_for_review'])
        self.assertEqual(plan['evidence'][-1]['path'],[])
        self.assertTrue(any('Unselected heading boundary' in issue for issue in plan['issues']))

    def test_V9101_inherited_intermediate_boundary(self):
        self.add_style('BaseExkurs',outline=2);self.add_style('Exkurs',based='BaseExkurs')
        plan=self.plan([p('Section','H1'),p('Prior','H2'),p('Exkurs','Exkurs'),citation()])
        self.assertFalse(plan['ready_for_review']);self.assertEqual(plan['evidence'][-1]['path'],[])

    def test_V9101_direct_paragraph_outline_boundary(self):
        ex=p('Exkurs');E.SubElement(E.SubElement(ex,W+'pPr'),W+'outlineLvl').set(W+'val','2')
        plan=self.plan([p('Section','H1'),p('Prior','H2'),ex,citation()])
        self.assertFalse(plan['ready_for_review']);self.assertEqual(plan['evidence'][-1]['path'],[])

    def test_V9101_deeper_unselected_heading_keeps_context(self):
        self.add_style('Deep',outline=4)
        plan=self.plan([p('Section','H1'),p('Prior','H2'),p('Letter','H3'),p('Details','Deep'),citation()])
        self.assertTrue(plan['ready_for_review']);self.assertEqual(len(plan['evidence'][-1]['path']),3)

    def add_style(self, sid, based=None, outline=None):
        style=E.SubElement(self.styles,W+'style');style.set(W+'styleId',sid)
        if based is not None:E.SubElement(style,W+'basedOn').set(W+'val',based)
        if outline is not None:E.SubElement(E.SubElement(style,W+'pPr'),W+'outlineLvl').set(W+'val',str(outline))
        return style

    def test_N801_explicit_direct_letters_and_restart(self):
        plan=self.plan([p('Introduction','H1'),p('First','H3'),citation(),p('Second','H3'),citation(),
                       p('Main','H1'),p('Again','H3'),citation(),p('Term','H2'),citation()],self.direct_profile())
        self.assertTrue(plan['ready_for_review'])
        self.assertEqual(plan['assignments'][0]['paths'],[
            ['Erster Abschnitt Introduction','A. First'],['Erster Abschnitt Introduction','B. Second'],
            ['Zweiter Abschnitt Main','A. Again'],['Zweiter Abschnitt Main','§ 1 Term']])

    def test_N801_unknown_jump_remains_blocked(self):
        plan=self.plan([p('Introduction','H1'),p('First','H3'),citation()])
        self.assertFalse(plan['ready_for_review'])
        self.assertEqual(plan['assignments'],[])

    def test_N801_allowed_jump_still_validates_numbering(self):
        self.numbering.find(W+'abstractNum').findall(W+'lvl')[2].find(W+'numFmt').set(W+'val','decimal')
        with self.assertRaisesRegex(ValueError,'Unsupported German legal numbering'):
            self.plan([p('Introduction','H1'),p('First','H3'),citation()],self.direct_profile())

    def test_N801_profile_does_not_allow_top_level_omission(self):
        plan=self.plan([p('First','H3'),citation()],self.direct_profile())
        self.assertFalse(plan['ready_for_review'])
        self.assertEqual(plan['assignments'],[])

    def test_N801_bad_profile_rejected(self):
        profile=self.direct_profile();profile['allowed_direct_children']={'H1':['Unknown']}
        with self.assertRaisesRegex(ValueError,'explicit skipped selected levels'):
            self.plan([p('Introduction','H1'),citation()],profile)

    def test_N801_no_numbering_validation_no_exception(self):
        profile=self.direct_profile();profile['numbering']='none'
        with self.assertRaisesRegex(ValueError,'require validated'):
            self.plan([p('Introduction','H1'),citation()],profile)

    def test_N802_actual_higher_heading_clears_context(self):
        self.add_style('T1',outline=0)
        plan=self.plan([p('Main','H1'),p('Term','H2'),citation(),p('Appendix','T1'),citation()])
        self.assertFalse(plan['ready_for_review'])
        self.assertEqual(plan['evidence'][-1]['path'],[])
        self.assertEqual(len(plan['unresolved']),1)
        self.assertTrue(any('Unselected heading boundary: paragraph=3, style=T1, outlineLvl=0' in i for i in plan['issues']))

    def test_N802_inherited_equal_outline_clears_context(self):
        self.add_style('Base',outline=1);self.add_style('T1',based='Base')
        plan=self.plan([p('Main','H1'),citation(),p('Boundary','T1'),citation()])
        self.assertEqual(plan['evidence'][-1]['path'],[])
        self.assertTrue(any('Unselected heading boundary' in i for i in plan['issues']))

    def test_N802_direct_outline_overrides_inherited_body_level(self):
        self.add_style('T1',outline=9)
        heading=p('Appendix','T1');E.SubElement(heading.find(W+'pPr'),W+'outlineLvl').set(W+'val','0')
        plan=self.plan([p('Main','H1'),citation(),heading,citation()])
        self.assertEqual(plan['evidence'][-1]['path'],[])

    def test_N802_no_heading_from_text_alone(self):
        # Original external W5 fixture had neither outlineLvl nor heading inheritance.
        self.add_style('T1',based='')
        plan=self.plan([p('Main','H1'),citation(),p('Appendix','T1'),citation()])
        self.assertTrue(plan['ready_for_review'])
        self.assertEqual(plan['evidence'][-1]['path'],['Erster Abschnitt Main'])

    def test_N802_lower_unselected_heading_keeps_selected_chapter(self):
        self.add_style('T1',outline=4)
        plan=self.plan([p('Main','H1'),citation(),p('Detail','T1'),citation()])
        self.assertTrue(plan['ready_for_review'])
        self.assertEqual(plan['evidence'][-1]['path'],['Erster Abschnitt Main'])

    def test_N802_front_matter_without_context_does_not_raise_boundary(self):
        self.add_style('T1',outline=0)
        plan=self.plan([p('Front matter','T1'),p('Main','H1'),citation()])
        self.assertTrue(plan['ready_for_review'])

    def test_N802_footnote_after_boundary_is_unanchored(self):
        self.add_style('T1',outline=0)
        anchor=p('Anchor');E.SubElement(anchor,W+'footnoteReference').set(W+'id','1')
        notes=E.Element(W+'footnotes');note=E.SubElement(notes,W+'footnote');note.set(W+'id','1');note.append(citation())
        plan=self.plan([p('Main','H1'),citation(),p('Appendix','T1'),anchor],footnotes=notes)
        self.assertEqual(plan['evidence'][-1]['path'],[])
        self.assertEqual(plan['evidence'][-1]['story'],'footnote')

    def test_N803_missing_body_chain_is_diagnostic_issue(self):
        self.add_style('BodyBroken',based='MissingBase')
        plan=self.plan([p('Main','H1'),citation(),p('Body','BodyBroken')])
        self.assertFalse(plan['ready_for_review'])
        self.assertTrue(any('paragraph=2, style=BodyBroken' in i and 'MissingBase' in i for i in plan['issues']))
        self.assertFalse(any('heading style' in i for i in plan['issues']))

    def test_N803_missing_chain_prevents_stale_assignment(self):
        self.add_style('BodyBroken',based='MissingBase')
        plan=self.plan([p('Main','H1'),citation(),p('Body','BodyBroken'),citation()])
        self.assertEqual(plan['evidence'][-1]['path'],[])
        self.assertEqual(len(plan['unresolved']),1)

    def test_N803_selected_missing_chain_stays_fail_closed(self):
        E.SubElement(self.styles.findall(W+'style')[1],W+'basedOn').set(W+'val','MissingBase')
        with self.assertRaisesRegex(ValueError,'Missing paragraph style'):
            self.plan([p('Main','H1'),p('Term','H2'),citation()])

    def base(self, middle):
        return [p('Grundlagen','H1'),p('Begriff','H2'),citation(),middle,p('Anwendung','H2'),citation()]

    def assert_exposure(self, plan):
        self.assertFalse(plan['ready_for_review'])
        self.assertTrue(any('participates in heading numbering' in issue for issue in plan['issues']))

    def test_CR06_inherited_unselected_numbered_paragraph(self):
        style=E.SubElement(self.styles,W+'style');style.set(W+'styleId','Variant')
        E.SubElement(style,W+'basedOn').set(W+'val','H2')
        self.assert_exposure(self.plan(self.base(p('Zwischenparagraf','Variant'))))

    def test_CR06_direct_unselected_numbered_paragraph(self):
        paragraph=p('Direct');num=E.SubElement(E.SubElement(paragraph,W+'pPr'),W+'numPr')
        E.SubElement(num,W+'numId').set(W+'val','1');E.SubElement(num,W+'ilvl').set(W+'val','2')
        self.assert_exposure(self.plan(self.base(paragraph)))

    def test_CR06_textbox_heading_list_exposure(self):
        outer=p();box=E.SubElement(outer,W+'txbxContent');paragraph=p('Nested')
        num=E.SubElement(E.SubElement(paragraph,W+'pPr'),W+'numPr')
        E.SubElement(num,W+'numId').set(W+'val','1');E.SubElement(num,W+'ilvl').set(W+'val','2')
        box.append(paragraph);self.assert_exposure(self.plan(self.base(outer)))

    def test_CR06_selected_heading_inside_textbox_blocks_review(self):
        outer=p();box=E.SubElement(outer,W+'txbxContent');box.append(p('Nested selected heading','H2'))
        self.assert_exposure(self.plan(self.base(outer)))

    def test_CR06_other_list_not_falsely_blocked(self):
        num=E.SubElement(self.numbering,W+'num');num.set(W+'numId','100')
        E.SubElement(num,W+'abstractNumId').set(W+'val','other')
        paragraph=p('Other list');num=E.SubElement(E.SubElement(paragraph,W+'pPr'),W+'numPr')
        E.SubElement(num,W+'numId').set(W+'val','100')
        self.assertTrue(self.plan(self.base(paragraph))['ready_for_review'])

    def test_CR14_skipped_heading_blocks_review(self):
        plan=self.plan([p('Grundlagen','H1'),p('Unterpunkt','H3'),citation()])
        self.assertFalse(plan['ready_for_review'])
        self.assertEqual(plan['assignments'],[])
        self.assertEqual(plan['unresolved'][0]['resolvedReferenceId'],'r1')
        self.assertTrue(any('Skipped heading level' in issue for issue in plan['issues']))

    def test_CR14_deleted_heading_reported(self):
        deleted=p('', 'H2');E.SubElement(E.SubElement(deleted,W+'del'),W+'delText').text='Alt'
        plan=self.plan([p('Grundlagen','H1'),deleted,p('Neu','H2'),citation()])
        self.assertFalse(plan['ready_for_review'])
        self.assertTrue(any('Tracked-deleted heading' in issue for issue in plan['issues']))

    def test_CR14_valid_sibling_recovers_without_cascading_gaps(self):
        plan=self.plan([p('Grundlagen','H1'),p('Skip','H3'),citation(),p('Valid','H2'),citation()])
        self.assertFalse(plan['ready_for_review'])
        self.assertEqual(len([i for i in plan['issues'] if 'Skipped heading level' in i]),1)
        self.assertEqual(plan['assignments'][0]['paths'],[['Erster Abschnitt Grundlagen','§ 1 Valid']])
        self.assertEqual(len(plan['unresolved']),1)

    def test_CR14_numbering_disabled_diagnostic(self):
        paragraph=p('Ohne Nummer','H2');num=E.SubElement(paragraph.find(W+'pPr'),W+'numPr')
        E.SubElement(num,W+'numId').set(W+'val','0')
        with self.assertRaisesRegex(ValueError,'explicitly disabled'):
            self.plan([p('Grundlagen','H1'),paragraph,citation()])

    def test_CR14_unknown_numbering_diagnostic(self):
        paragraph=p('Unbekannt','H2');num=E.SubElement(paragraph.find(W+'pPr'),W+'numPr')
        E.SubElement(num,W+'numId').set(W+'val','999')
        with self.assertRaisesRegex(ValueError,'unsupported numbering definition'):
            self.plan([p('Grundlagen','H1'),paragraph,citation()])


if __name__=='__main__':unittest.main()
