"""Check a source tree before committing; private terms stay outside the repo."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys

SKIP = {'.git', '.venv', '__pycache__', 'node_modules', 'build', 'dist'}
FORBIDDEN = {'.ctv6', '.ctv6bak', '.ctv6archive', '.docx', '.pdf', '.ccs',
             '.exe', '.dll', '.pdb', '.zip', '.mcpb'}
PRIVATE_NAMES = {'machine.json', 'activation.json', 'binding.json'}
USER_PATH = re.compile(r'(?i)(?:[a-z]:[\\/]|/)(?:users|home)[\\/][^\s\\/"\'<>]+')
EMAIL = re.compile(r'(?i)(?<![\w.%+/-])[\w.%+-]+@((?:[a-z0-9-]+\.)+[a-z]{2,})')
# Reserved example domains and GitHub's noreply addresses belong to no person.
PUBLIC_EMAIL_DOMAIN = re.compile(r'(?i)(?:^|\.)(?:example\.(?:com|net|org)|example|invalid|test|noreply\.github\.com)$')
PROTOCOL_SUFFIXES = ('.snapshot.xml', '.snapshot.json', '.request.xml',
                     '.response.xml', '.claimed.xml', '.journal.xml')


def load_terms(path: Path | None, root: Path) -> tuple[str, ...]:
    if path is None:
        return ()
    path = path.resolve(strict=True)
    if path.is_relative_to(root.resolve()):
        raise ValueError('Private search terms must be outside the source tree')
    values = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(values, list) or any(not isinstance(s, str) or not s.strip() for s in values):
        raise ValueError('Expected a JSON array of nonempty private search strings')
    return tuple(s.casefold() for s in values)


def scan(root: Path, terms: tuple[str, ...] = ()) -> dict:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Expected a source directory')
    findings = []
    scanned = 0

    def report(path, reason, line=None):
        row = {'path': path.relative_to(root).as_posix(), 'reason': reason}
        if line is not None:
            row['line'] = line
        findings.append(row)

    def reparse(path):
        return path.is_symlink() or bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) if os.name == 'nt' else path.is_symlink()

    def walk_error(error):
        report(Path(error.filename) if error.filename else root, 'unreadable-directory')

    for directory, folders, files in os.walk(root, followlinks=False, onerror=walk_error):
        parent = Path(directory)
        for name in list(folders):
            child = parent / name
            if name in SKIP:
                folders.remove(name)
            elif reparse(child):
                report(child, 'reparse-point-not-scanned')
                folders.remove(name)
        for name in sorted(files):
            path = parent / name
            scanned += 1
            if reparse(path):
                report(path, 'reparse-point-not-scanned')
                continue
            lower = name.casefold()
            if path.suffix.casefold() in FORBIDDEN or lower in PRIVATE_NAMES or lower.endswith(PROTOCOL_SUFFIXES) or lower == 'snapshot.json':
                report(path, 'private-runtime-or-document-file')
                continue
            try:
                # Only this reviewed, synthetic UI render may be binary. New or
                # modified screenshots must be reviewed before distribution.
                if path.relative_to(root).as_posix() == 'docs/brueckenfenster.png':
                    import hashlib
                    if hashlib.sha256(path.read_bytes()).hexdigest() != '74a22340d514ca2fbd963577ea36b1a5c7fe60e612a65bfd5da866645b783203':
                        report(path, 'unreviewed-ui-image')
                    continue
                text = path.read_text(encoding='utf-8-sig')
            except (OSError, UnicodeError):
                report(path, 'unreadable-or-non-utf8-source')
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if USER_PATH.search(line):
                    report(path, 'user-home-path', number)
                if any(not PUBLIC_EMAIL_DOMAIN.search(domain) for domain in EMAIL.findall(line)):
                    report(path, 'email-address', number)
                if any(term in line.casefold() for term in terms):
                    report(path, 'private-search-term', number)
    return {'files_scanned': scanned, 'findings': len(findings), 'details': findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--private-terms-file', type=Path)
    args = parser.parse_args()
    try:
        root = args.root.resolve(strict=True)
        result = scan(root, load_terms(args.private_terms_file, root))
    except (OSError, ValueError) as exc:
        print('Privatdatenpruefung abgebrochen: '+str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 1 if result['findings'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
