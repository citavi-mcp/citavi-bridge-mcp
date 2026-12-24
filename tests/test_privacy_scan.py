"""Synthetic privacy scanner regressions; never inspect user documents."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('privacy_scan', Path(__file__).resolve().parents[1]/'tools/pruefe_privatdaten.py')
privacy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(privacy)


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base/'repo'
        self.root.mkdir()

    def test_modified_screenshot_is_rejected(self):
        (self.root / 'docs').mkdir()
        (self.root / 'docs' / 'brueckenfenster.png').write_bytes(b'unreviewed')
        self.assertEqual(privacy.scan(self.root)['details'][0]['reason'], 'unreviewed-ui-image')

    def test_clean_tree_and_generated_cache_exclusion(self):
        (self.root/'source.py').write_text('value = "Synthetic"\n', encoding='utf-8')
        (self.root/'__pycache__').mkdir()
        (self.root/'__pycache__'/'module.pyc').write_bytes(b'\x00\xff')
        result = privacy.scan(self.root)
        self.assertEqual(result['findings'], 0)
        self.assertEqual(result['files_scanned'], 1)

    def test_user_paths_are_detected_without_literal_personal_fixture(self):
        values = ['C:'+chr(92)+'Use'+'rs'+chr(92)+'Example'+chr(92)+'file.txt', '/ho'+'me/example/file.txt']
        for value in values:
            (self.root/'source.txt').write_text(value, encoding='utf-8')
            self.assertEqual(privacy.scan(self.root)['details'][0]['reason'], 'user-home-path')

    def test_email_addresses_are_detected_without_echo(self):
        address = 'first.last'+'@'+'mail.synthetic-domain.org'
        (self.root/'source.txt').write_text('ok\n"email": "'+address+'"\n', encoding='utf-8')
        result = privacy.scan(self.root)
        self.assertEqual(result['details'], [{'path': 'source.txt', 'reason': 'email-address', 'line': 2}])
        self.assertNotIn(address, json.dumps(result))

    def test_addresses_without_a_person_are_allowed(self):
        lines = ['test@example.invalid', 'a@example.com', '1+name@users.noreply.github.com', 'package@2.1.2',
                 'https://user@account.blob.core.windows.net/x', 'git@v1', '@scope/package']
        (self.root/'source.txt').write_text('\n'.join(lines), encoding='utf-8')
        self.assertEqual(privacy.scan(self.root)['findings'], 0)

    def test_forbidden_files(self):
        for name in ('example.ctv6', 'example.docx', 'example.pdf', 'machine.json',
                     'activation.json', 'binding.json', 'test.snapshot.xml'):
            with self.subTest(name=name):
                path = self.root/name
                path.write_text('synthetic', encoding='utf-8')
                self.assertIn(name, {r['path'] for r in privacy.scan(self.root)['details']})
                path.unlink()

    def test_external_terms_do_not_echo_sensitive_value(self):
        secret = 'synthetic-'+ 'external-marker'
        terms = self.base/'terms.json'
        terms.write_text(json.dumps([secret]), encoding='utf-8')
        (self.root/'source.txt').write_text(secret.upper(), encoding='utf-8')
        result = privacy.scan(self.root, privacy.load_terms(terms, self.root))
        self.assertEqual(result['findings'], 1)
        self.assertNotIn(secret, json.dumps(result))

    def test_terms_inside_repository_rejected(self):
        terms = self.root/'terms.json'
        terms.write_text('[]', encoding='utf-8')
        with self.assertRaises(ValueError):
            privacy.load_terms(terms, self.root)

    def test_invalid_term_types_rejected(self):
        terms = self.base/'terms.json'
        for value in ({}, [None], [1], ['']):
            terms.write_text(json.dumps(value), encoding='utf-8')
            with self.assertRaises(ValueError):
                privacy.load_terms(terms, self.root)

    def test_invalid_source_encoding_reported(self):
        (self.root/'source.py').write_bytes(b'\xff')
        self.assertEqual(privacy.scan(self.root)['details'][0]['reason'], 'unreadable-or-non-utf8-source')


if __name__ == '__main__':
    unittest.main()
