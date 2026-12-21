"""Draft reviewed notices for runtime packages that stopped a native build.

This never accepts anything on its own. It gathers verifiable evidence, writes
candidate notices for a person to review, and lists what it could not resolve.
It downloads data only and never runs package code.
"""
import argparse
import base64
import hashlib
import io
import json
import os
import re
import tarfile
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from common import SHA, UPSTREAM, api, github_output, read_json, summary, validate_manifest, write_json
from license_notices import pnpm_integrity

REGISTRY = 'https://registry.npmjs.org'
RAW = 'https://raw.githubusercontent.com'
POLICY = Path(__file__).resolve().parents[1] / 'notices'
MAX_DOWNLOAD = 128 * 1024 * 1024
NAME = re.compile(r'(?:@[a-z0-9._~-]+/)?[a-z0-9._~-]+\Z')
VERSION = re.compile(r'\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?\Z')
LICENSE_FILE = re.compile(r'(?:licen[cs]e|copying)(?:[._-].*)?\Z', re.I)
GITHUB = re.compile(r'(?:git\+)?(?:https?|git|ssh)://(?:git@)?github\.com[/:]'
                    r'([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?\Z')
SHORTHAND = re.compile(r'(?:github:)?([A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+)\Z')
# A phrase every copy of the license text contains. Unknown identifiers stay manual.
MARKERS = {
    'MIT': 'Permission is hereby granted, free of charge',
    'ISC': 'Permission to use, copy, modify, and',
    '0BSD': 'Permission to use, copy, modify, and',
    'Apache-2.0': 'Apache License',
    'BSD-2-Clause': 'Redistribution and use in source and binary forms',
    'BSD-3-Clause': 'Redistribution and use in source and binary forms',
    'MPL-2.0': 'Mozilla Public License',
    'BlueOak-1.0.0': 'Blue Oak Model License',
}
SOURCE_REASON = ('The npm archive omits the standalone license. '
                 'Preserve the license text from the official source repository.')
BUNDLED_REASON = ('Bundled in the locked parent archive without a standalone license. '
                  'Preserve the license text from the official source repository.')


class Unresolved(Exception):
    """Evidence that must be gathered by a person instead."""


def fetch(url):
    request = Request(url, headers={'User-Agent': 'hermes-light-mac-builds'})
    with urlopen(request, timeout=120) as response:
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise Unresolved(f'download is larger than {MAX_DOWNLOAD} bytes: {url}')
    return data


def split_spec(spec):
    name, _, version = spec.rpartition('@')
    if not NAME.fullmatch(name or '') or not VERSION.fullmatch(version):
        raise Unresolved(f'unexpected package identity {spec!r}')
    return name, version


def archive_url(name, version):
    return f'{REGISTRY}/{name}/-/{name.rsplit("/", 1)[-1]}-{version}.tgz'


def verify_integrity(data, integrity):
    match = re.fullmatch(r'(sha256|sha384|sha512)-([A-Za-z0-9+/]+={0,2})', integrity or '')
    if not match:
        raise Unresolved('the upstream lockfile has no supported integrity for this archive')
    if base64.b64encode(hashlib.new(match[1], data).digest()).decode() != match[2]:
        raise Unresolved('the registry archive does not match the upstream lockfile integrity')


def archive_json(data, inner=''):
    """Read package.json at `inner` (relative to the archive root) without extracting."""
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        members = {member.name: member for member in archive.getmembers() if member.isfile()}
        roots = {name.split('/', 1)[0] for name in members if re.fullmatch(r'[^/]+/package\.json', name)}
        if len(roots) != 1:
            raise Unresolved('the registry archive has no single package root')
        member = members.get(f'{roots.pop()}/{inner}package.json')
        if member is None:
            raise Unresolved(f'the registry archive lacks {inner}package.json')
        return json.loads(archive.extractfile(member).read())


def declared_license(metadata):
    value = metadata.get('license', 'not declared')
    return value.get('type', 'not declared') if isinstance(value, dict) else value


def license_markers(declared):
    expression = (declared or '').replace('(', ' ').replace(')', ' ')
    identifiers = [part for part in expression.split() if part not in ('OR', 'AND')]
    if not identifiers or any(identifier not in MARKERS for identifier in identifiers):
        raise Unresolved(f'license {declared!r} needs a manual review')
    return [MARKERS[identifier] for identifier in identifiers], ' AND ' in f' {expression} '


def github_repository(metadata):
    value = metadata.get('repository')
    url = value.get('url', '') if isinstance(value, dict) else value or ''
    directory = value.get('directory', '') if isinstance(value, dict) else ''
    match = GITHUB.fullmatch(url) or SHORTHAND.fullmatch(url)
    if not match:
        raise Unresolved('the published source repository is not on GitHub')
    if directory and not re.fullmatch(r'[A-Za-z0-9_.@/-]+', directory) or '..' in directory.split('/'):
        raise Unresolved('the published repository directory is invalid')
    return match[1].removesuffix('.git'), directory.strip('/')


def source_commit(repository, name, version, metadata, get):
    """Find the source commit: published gitHead first, then common release tags."""
    head = metadata.get('gitHead')
    if isinstance(head, str) and SHA.fullmatch(head):
        if get(f'/repos/{repository}/commits/{head}', missing_ok=True):
            return f'gitHead {head}', head
    base = name.rsplit('/', 1)[-1]
    for tag in dict.fromkeys([f'v{version}', version, f'{name}@{version}', f'{base}@{version}',
                              f'{base}-v{version}', f'{base}@v{version}']):
        reference = get(f'/repos/{repository}/git/ref/tags/{quote(tag, safe="@/")}', missing_ok=True)
        if not reference or isinstance(reference, list):
            continue
        target = reference['object']
        for _ in range(3):
            if target['type'] != 'tag':
                break
            target = get(f'/repos/{repository}/git/tags/{target["sha"]}')['object']
        if target['type'] == 'commit' and SHA.fullmatch(target['sha']):
            return f'tag {tag}', target['sha']
    raise Unresolved('no published gitHead or release tag was found in the source repository')


def source_licenses(repository, directory, commit, get, download):
    """License files of the package directory, else of the repository root."""
    for folder in dict.fromkeys([directory, '']):
        listing = get(f'/repos/{repository}/contents/{quote(folder)}?ref={commit}', missing_ok=True)
        if not isinstance(listing, list):
            continue
        names = sorted(item['name'] for item in listing
                       if item.get('type') == 'file' and LICENSE_FILE.fullmatch(item.get('name', '')))
        if names:
            found = []
            for name in names:
                path = f'{folder}/{name}' if folder else name
                url = f'{RAW}/{repository}/{commit}/{quote(path)}'
                found.append((url, download(url).decode('utf-8')))
            return found
    raise Unresolved('the source commit has no license file')


def draft_package(entry, lock, get, download):
    spec = entry['name'] + '@' + entry['version']
    name, version = split_spec(spec)
    parent = entry.get('bundled_in')
    if parent:
        parent_name, parent_version = split_spec(parent)
        integrity = pnpm_integrity(lock, parent)
        url = archive_url(parent_name, parent_version)
        data = download(url)
        verify_integrity(data, integrity)
        container = archive_json(data)
        bundled = container.get('bundledDependencies', container.get('bundleDependencies', []))
        if (container.get('name'), container.get('version')) != (parent_name, parent_version) \
                or not isinstance(bundled, list) or name not in bundled:
            raise Unresolved(f'{parent} does not declare {name} as bundled')
        metadata = archive_json(data, f'node_modules/{name}/')
    else:
        integrity = pnpm_integrity(lock, spec)
        if integrity is None:
            raise Unresolved('the package is not in the upstream lockfile and is not bundled')
        url = archive_url(name, version)
        data = download(url)
        verify_integrity(data, integrity)
        metadata = archive_json(data)
    if (metadata.get('name'), metadata.get('version')) != (name, version):
        raise Unresolved('the archive metadata does not match the installed package')
    declared = declared_license(metadata)
    if declared != entry['declared_license'] or declared in ('not declared', None, ''):
        raise Unresolved(f'declared license {declared!r} differs from the build or is missing')
    markers, every = license_markers(declared)
    repository, directory = github_repository(metadata)
    how, commit = source_commit(repository, name, version, metadata, get)
    licenses = source_licenses(repository, directory, commit, get, download)
    text = '\n'.join(body for _, body in licenses)
    present = [marker in text for marker in markers]
    if not (all(present) if every else any(present)):
        raise Unresolved(f'the source license text does not match the declared {declared}')

    lines = [f'Package: {spec}', f'Published license declaration: {declared}']
    if parent:
        lines.append(f'Bundled in: {parent} (bundledDependencies)')
    lines += [f'Locked archive: {url}', f'Locked integrity: {integrity}']
    lines += [f'Source notice: {source}' for source, _ in licenses]
    notice = '\n'.join(lines) + '\n\n' + ''.join(
        body if body.endswith('\n') else body + '\n' for _, body in licenses) + '\n'
    file = 'npm/' + name.replace('/', '__') + f'-{version}.txt'
    record = {**({'bundled_in': parent} if parent else {}), 'package_integrity': integrity,
              'declared_license': declared, 'file': file,
              'sha256': hashlib.sha256(notice.encode('utf-8')).hexdigest(),
              'evidence': 'source-license-text', 'reason': BUNDLED_REASON if parent else SOURCE_REASON}
    return {'spec': spec, 'file': file, 'notice': notice, 'record': record, 'archive': url,
            'source': f'https://github.com/{repository}/tree/{commit}', 'source_ref': how,
            'license_files': [source for source, _ in licenses]}


def review_identity(manifest, review):
    """Stable branch and issue names for one release and set of uncovered packages."""
    validate_manifest(manifest)
    if review.get('schema') != 1 or not review.get('packages'):
        raise ValueError('Expected a notice review report')
    specs = sorted(f'{entry.get("name")}@{entry.get("version")}' for entry in review['packages'])
    key = hashlib.sha256('\n'.join(specs).encode()).hexdigest()[:8]
    return {'tag': manifest['tag'], 'sha': manifest['sha'], 'key': key,
            'branch': f'automation/notices-{manifest["tag"]}-{key}',
            'title': f'Notice review required for Hermes {manifest["tag"]} ({key})'}


def draft(manifest, review, policy=POLICY, get=api, download=fetch):
    identity = review_identity(manifest, review)
    lock = download(f'{RAW}/{UPSTREAM}/{manifest["sha"]}/pnpm-lock.yaml').decode('utf-8')
    path = policy / 'reviewed-packages.json'
    original = path.read_text()
    policy_data = json.loads(original)
    drafted, unresolved = [], []
    for entry in review['packages']:
        spec = f'{entry.get("name")}@{entry.get("version")}'
        try:
            if spec in policy_data['packages']:
                raise Unresolved('a reviewed record already exists and no longer matches; inspect it')
            result = draft_package(entry, lock, get, download)
            if (policy / result['file']).exists():
                raise Unresolved(f'{result["file"]} already exists')
        except (Unresolved, UnicodeDecodeError, tarfile.TarError, json.JSONDecodeError, KeyError) as error:
            unresolved.append({'spec': spec, 'reason': str(error) or type(error).__name__})
            continue
        drafted.append(result)
    for result in drafted:
        (policy / result['file']).write_text(result['notice'])
        policy_data['packages'][result['spec']] = result['record']
    if drafted:
        policy_data['packages'] = dict(sorted(policy_data['packages'].items()))
        path.write_text(json.dumps(policy_data, indent=2, ensure_ascii=False) + '\n')
    return {**identity, 'drafted': [{k: v for k, v in item.items() if k != 'notice'} for item in drafted],
            'unresolved': unresolved}


def issue_body(result, repository, number=None):
    lines = [f'The native build for upstream Hermes `{result["tag"]}` (`{result["sha"]}`) stopped because '
             'runtime packages lack notice coverage. This issue was opened automatically.', '']
    if result['drafted']:
        lines += [f'## Drafted on branch `{result["branch"]}`', '',
                  'Each archive matched the upstream lockfile integrity. Each license text comes from '
                  'the source commit below and contains the expected wording for its declared license. '
                  '**Check every item before merging**:', '']
        for item in result['drafted']:
            files = ', '.join(f'[{url.rsplit("/", 1)[-1]}]({url})' for url in item['license_files'])
            bundled = f' — bundled in `{item["record"]["bundled_in"]}`' if 'bundled_in' in item['record'] else ''
            lines.append(f'- [ ] `{item["spec"]}` ({item["record"]["declared_license"]}){bundled}: '
                         f'[source]({item["source"]}) via {item["source_ref"]}, license {files}')
        lines += ['', 'Review that each source is the official repository of the package, that its release '
                  'matches the version, and that the notice keeps the complete license text.', '']
        if number is not None:
            body = quote(f'Fixes #{number}.\n\nDrafted notices for Hermes {result["tag"]}, '
                         'reviewed by hand against the evidence in the issue.')
            title = quote(f'Review notices for Hermes {result["tag"]} runtime dependencies')
            lines += [f'**[Open the pull request](https://github.com/{repository}/compare/main...'
                      f'{quote(result["branch"], safe="/")}?expand=1&title={title}&body={body})**. '
                      'Opened by you, it runs the required native build.', '']
    if result['unresolved']:
        lines += ['## Needs manual review', '',
                  'These could not be resolved safely. Add their notice and record by hand, as in #16:', '']
        lines += [f'- [ ] `{item["spec"]}`: {item["reason"]}' for item in result['unresolved']]
        lines.append('')
    return '\n'.join(lines)


def open_issue(result, repository, get=api):
    page = 1
    while True:
        issues = get(f'/repos/{repository}/issues?state=open&per_page=100&page={page}')
        if any(issue.get('title') == result['title'] for issue in issues):
            return None
        if len(issues) < 100:
            break
        page += 1
    issue = get(f'/repos/{repository}/issues', method='POST',
                payload={'title': result['title'], 'body': issue_body(result, repository)})
    if result['drafted']:
        get(f'/repos/{repository}/issues/{issue["number"]}', method='PATCH',
            payload={'body': issue_body(result, repository, issue['number'])})
    return issue['html_url']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    drafting = commands.add_parser('draft')
    drafting.add_argument('--manifest', required=True)
    drafting.add_argument('--review', required=True)
    drafting.add_argument('--result', required=True)
    opening = commands.add_parser('issue')
    opening.add_argument('--result', required=True)
    args = parser.parse_args()
    repository = os.environ['GITHUB_REPOSITORY']
    if args.command == 'draft':
        manifest, review = read_json(args.manifest), read_json(args.review)
        branch = review_identity(manifest, review)['branch']
        if api(f'/repos/{repository}/branches/{quote(branch, safe="")}', missing_ok=True):
            github_output(review='false', drafted='false', branch=branch)
            summary(f'Branch `{branch}` already awaits review; nothing new drafted.')
            return
        result = draft(manifest, review)
        write_json(args.result, result)
        github_output(review='true', drafted=str(bool(result['drafted'])).lower(), branch=branch)
        summary(f'Drafted {len(result["drafted"])} notice(s); {len(result["unresolved"])} need manual review.')
    else:
        url = open_issue(read_json(args.result), repository)
        summary(f'Opened notice review issue: {url}' if url else 'A matching review issue is already open.')


if __name__ == '__main__':
    main()
