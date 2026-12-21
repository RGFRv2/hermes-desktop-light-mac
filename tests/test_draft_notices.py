import base64
import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import draft_notices
from draft_notices import draft, issue_body, open_issue
from license_notices import review_report
import test_public_distribution

SHA_A, SHA_B = 'a' * 40, 'b' * 40
MIT = 'MIT License\n\nCopyright (c) Example\n\nPermission is hereby granted, free of charge, to any person\n'
MANIFEST = {'schema': 1, 'upstream_repository': 'NousResearch/hermes-agent', 'tag': 'v9.9.9',
            'sha': SHA_A, 'tag_object': SHA_B, 'claim': None}
LOCK_URL = f'{draft_notices.RAW}/NousResearch/hermes-agent/{SHA_A}/pnpm-lock.yaml'


def tarball(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w:gz') as archive:
        for name, value in files.items():
            data = json.dumps(value).encode() if isinstance(value, dict) else value.encode()
            info = tarfile.TarInfo('package/' + name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def integrity(data):
    return 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()


def lockfile(entries):
    return ("lockfileVersion: '9.0'\n\npackages:\n\n" + ''.join(
        f"  '{spec}':\n    resolution: {{integrity: {value}}}\n\n" for spec, value in entries.items())
        + 'snapshots:\n')


class DraftNoticeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.policy = Path(temporary.name)
        (self.policy / 'npm').mkdir()
        (self.policy / 'reviewed-packages.json').write_text(json.dumps({'schema': 1, 'packages': {}}))
        repository = {'type': 'git', 'url': 'git+https://github.com/example/tool.git', 'directory': 'packages/tool'}
        self.direct = tarball({'package.json': {'name': '@example/tool', 'version': '1.2.3',
                                                'license': 'MIT', 'repository': repository}})
        self.parent = tarball({
            'package.json': {'name': 'wrapper', 'version': '2.0.0', 'license': 'MIT',
                             'repository': 'github:example/wrapper', 'bundledDependencies': ['inner']},
            'node_modules/inner/package.json': {'name': 'inner', 'version': '0.1.0', 'license': 'MIT',
                                                'repository': 'https://github.com/example/inner'}})
        self.downloads = {
            LOCK_URL: lockfile({'@example/tool@1.2.3': integrity(self.direct),
                                'wrapper@2.0.0': integrity(self.parent)}).encode(),
            f'{draft_notices.REGISTRY}/@example/tool/-/tool-1.2.3.tgz': self.direct,
            f'{draft_notices.REGISTRY}/wrapper/-/wrapper-2.0.0.tgz': self.parent,
            f'{draft_notices.RAW}/example/tool/{SHA_B}/LICENSE': MIT.encode(),
            f'{draft_notices.RAW}/example/inner/{SHA_B}/LICENSE.md': MIT.encode(),
        }
        self.api = {
            '/repos/example/tool/git/ref/tags/v1.2.3': {'object': {'type': 'tag', 'sha': 'c' * 40}},
            '/repos/example/tool/git/tags/' + 'c' * 40: {'object': {'type': 'commit', 'sha': SHA_B}},
            f'/repos/example/tool/contents/packages/tool?ref={SHA_B}': [{'type': 'file', 'name': 'index.js'}],
            f'/repos/example/tool/contents/?ref={SHA_B}': [{'type': 'file', 'name': 'LICENSE'},
                                                           {'type': 'dir', 'name': 'license-docs'}],
            '/repos/example/inner/git/ref/tags/inner@0.1.0': {'object': {'type': 'commit', 'sha': SHA_B}},
            f'/repos/example/inner/contents/?ref={SHA_B}': [{'type': 'file', 'name': 'LICENSE.md'}],
        }

    def get(self, path, missing_ok=False, **_):
        if path in self.api:
            return self.api[path]
        if missing_ok:
            return None
        raise RuntimeError('unexpected API call ' + path)

    def download(self, url):
        return self.downloads[url]

    def run_draft(self, *entries):
        review = {'schema': 1, 'packages': [
            {'name': name, 'version': version, 'path': 'node_modules/' + name,
             'declared_license': 'MIT', 'bundled_in': parent} for name, version, parent in entries]}
        return draft(MANIFEST, review, policy=self.policy, get=self.get, download=self.download)

    def test_direct_and_bundled_packages_are_drafted_with_verifiable_records(self):
        result = self.run_draft(('inner', '0.1.0', 'wrapper@2.0.0'), ('@example/tool', '1.2.3', None))
        self.assertEqual(result['unresolved'], [])
        records = json.loads((self.policy / 'reviewed-packages.json').read_text())['packages']
        self.assertEqual(list(records), ['@example/tool@1.2.3', 'inner@0.1.0'])
        tool, inner = records['@example/tool@1.2.3'], records['inner@0.1.0']
        self.assertEqual(tool['package_integrity'], integrity(self.direct))
        self.assertNotIn('bundled_in', tool)
        self.assertEqual(inner['bundled_in'], 'wrapper@2.0.0')
        self.assertEqual(inner['package_integrity'], integrity(self.parent))
        for record in records.values():
            notice = self.policy / record['file']
            self.assertEqual(hashlib.sha256(notice.read_bytes()).hexdigest(), record['sha256'])
            self.assertTrue(notice.read_text().endswith(MIT + '\n'))
        self.assertIn(f'Source notice: {draft_notices.RAW}/example/tool/{SHA_B}/LICENSE\n',
                      (self.policy / tool['file']).read_text())
        self.assertEqual(tool['file'], 'npm/@example__tool-1.2.3.txt')
        self.assertTrue(result['branch'].startswith('automation/notices-v9.9.9-'))

    def test_unverifiable_evidence_is_left_for_manual_review(self):
        cases = {
            'archive integrity': lambda: self.downloads.__setitem__(
                f'{draft_notices.REGISTRY}/@example/tool/-/tool-1.2.3.tgz', self.parent),
            'license text': lambda: self.downloads.__setitem__(
                f'{draft_notices.RAW}/example/tool/{SHA_B}/LICENSE', b'Apache License\nVersion 2.0\n'),
            'release tag': lambda: self.api.pop('/repos/example/tool/git/ref/tags/v1.2.3'),
            'license file': lambda: self.api.__setitem__(f'/repos/example/tool/contents/?ref={SHA_B}', []),
            'lockfile': lambda: self.downloads.__setitem__(LOCK_URL, lockfile({}).encode()),
            'existing record': lambda: (self.policy / 'reviewed-packages.json').write_text(json.dumps(
                {'schema': 1, 'packages': {'@example/tool@1.2.3': {}}})),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                self.setUp()
                change()
                before = (self.policy / 'reviewed-packages.json').read_text()
                result = self.run_draft(('@example/tool', '1.2.3', None))
                self.assertEqual([item['spec'] for item in result['unresolved']], ['@example/tool@1.2.3'])
                self.assertEqual((self.policy / 'reviewed-packages.json').read_text(), before)
                self.assertEqual(list((self.policy / 'npm').iterdir()), [])

    def test_bundled_package_must_be_declared_by_the_verified_parent(self):
        self.parent = tarball({
            'package.json': {'name': 'wrapper', 'version': '2.0.0', 'bundledDependencies': []},
            'node_modules/inner/package.json': {'name': 'inner', 'version': '0.1.0', 'license': 'MIT',
                                                'repository': 'https://github.com/example/inner'}})
        self.downloads[f'{draft_notices.REGISTRY}/wrapper/-/wrapper-2.0.0.tgz'] = self.parent
        self.downloads[LOCK_URL] = lockfile({'wrapper@2.0.0': integrity(self.parent)}).encode()
        result = self.run_draft(('inner', '0.1.0', 'wrapper@2.0.0'))
        self.assertIn('does not declare inner as bundled', result['unresolved'][0]['reason'])

    def test_non_github_sources_and_unknown_licenses_stay_manual(self):
        self.assertRaises(draft_notices.Unresolved, draft_notices.github_repository,
                          {'repository': 'https://gitlab.com/example/tool'})
        self.assertRaises(draft_notices.Unresolved, draft_notices.license_markers, 'SEE LICENSE IN file')
        self.assertEqual(draft_notices.license_markers('(MIT OR Apache-2.0)')[1], False)
        self.assertEqual(draft_notices.license_markers('MIT AND ISC')[1], True)

    def test_issue_links_the_pull_request_only_after_numbering_and_is_not_duplicated(self):
        result = {**self.run_draft(('@example/tool', '1.2.3', None)), 'unresolved': [
            {'spec': 'other@1.0.0', 'reason': 'no published gitHead or release tag was found'}]}
        self.assertNotIn('compare/main...', issue_body(result, 'owner/repo'))
        body = issue_body(result, 'owner/repo', 42)
        self.assertIn('compare/main...automation/notices-v9.9.9-', body)
        self.assertIn('Fixes%20%2342', body)
        self.assertIn('`other@1.0.0`: no published gitHead', body)
        calls = []

        def github(path, method='GET', payload=None, **_):
            calls.append((method, path, payload))
            if method == 'GET':
                return [{'title': result['title']}] if len(calls) > 2 else []
            return {'number': 42, 'html_url': 'https://example.invalid/42'}
        self.assertEqual(open_issue(result, 'owner/repo', get=github), 'https://example.invalid/42')
        self.assertEqual([call[0] for call in calls], ['GET', 'POST', 'PATCH'])
        self.assertIn('Fixes%20%2342', calls[-1][2]['body'])
        self.assertIsNone(open_issue(result, 'owner/repo', get=github))

    def test_failed_staging_writes_a_structured_review_report(self):
        with tempfile.TemporaryDirectory() as root:
            source, _ = test_public_distribution.PublicDistributionTests().make_source(Path(root))
            library = source / 'node_modules/@example/library'
            (library / 'LICENSE-MIT').unlink()
            (library / 'package.json').write_text(json.dumps({
                'name': '@example/library', 'version': '1.0.0', 'license': 'MIT',
                'dependencies': {'inner': '1.0.0'}, 'bundledDependencies': ['inner']}))
            (library / 'node_modules/inner').mkdir(parents=True)
            (library / 'node_modules/inner/package.json').write_text(json.dumps(
                {'name': 'inner', 'version': '1.0.0', 'license': 'ISC'}))
            report = Path(root) / 'notice-review.json'
            self.assertTrue(review_report(source, report))
            packages = {p['name']: p for p in json.loads(report.read_text())['packages']}
            self.assertIsNone(packages['@example/library']['bundled_in'])
            self.assertEqual(packages['inner']['bundled_in'], '@example/library@1.0.0')
            self.assertEqual(packages['inner']['declared_license'], 'ISC')
            (library / 'LICENSE').write_text('license')
            (library / 'node_modules/inner/LICENSE').write_text('license')
            report.unlink()
            self.assertFalse(review_report(source, report))
            self.assertFalse(report.exists())


if __name__ == '__main__':
    unittest.main()
