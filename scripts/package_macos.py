"""Validate final Mac packages and produce the downloadable release set."""
import argparse
import os
import plistlib
import shutil
import subprocess
from pathlib import Path
from common import digest, read_json, run, summary, validate_manifest, write_json
from sign_macos import sign_app
from repack_macos import create_dmg, mounted_app, smoke_launch, verify_signature
from license_notices import stage_notices, verify_notices
from release_notes import render_notes
from app_identity import verify_identity


def validate_stamp(stamp, manifest):
    if (stamp.get('payload') != 'light' or stamp.get('commit') != manifest['sha']
            or stamp.get('tag') != manifest['tag'] or stamp.get('dirty') is not False):
        raise ValueError('Packaged stamp is not the selected clean Light release')
    if 'runtime' in stamp:
        raise ValueError('Light package unexpectedly declares a local Python runtime')


def check_light_app(app, manifest):
    resources = Path(app) / 'Contents/Resources'
    validate_stamp(read_json(resources / 'install-stamp.json'), manifest)
    if (resources / 'agent-payload').exists():
        raise ValueError('Light app includes a local agent payload')


def package(manifest, source, output):
    validate_manifest(manifest)
    release = Path(source).resolve() / 'apps/desktop/release'
    apps = list((release / 'mac-arm64').glob('*.app'))
    if len(apps) != 1:
        raise ValueError(f'Expected exactly one top-level ARM64 app, found {apps}')
    app = apps[0]
    resources = app / 'Contents/Resources'
    check_light_app(app, manifest)
    with (app / 'Contents/Info.plist').open('rb') as stream:
        plist = plistlib.load(stream)
    identity = verify_identity(app, plist)
    profile_env = {key: value for key, value in os.environ.items() if not key.startswith('HERMES_')}
    profile_env.update(HERMES_DESKTOP_VARIANT='light', HERMES_PAYLOAD_TAG=manifest['tag'])
    subprocess.run(['node', str(Path(__file__).with_name('check_profile.mjs')), str(Path(source).resolve())],
                   env=profile_env, check=True)
    executable = plist['CFBundleExecutable']
    if Path(executable).name != executable:
        raise ValueError('Invalid bundle executable name')
    arch = run(['lipo', '-archs', str(app / 'Contents/MacOS' / executable)])
    if arch != 'arm64':
        raise ValueError(f'Expected native arm64 app, found {arch!r}')
    if plist.get('CFBundleShortVersionString') != manifest['tag'][1:]:
        raise ValueError('Application version differs from the release tag')
    policy = Path(source).resolve() / 'apps/desktop/electron'
    stage_notices(source, resources)
    license_inventory = read_json(resources / 'licenses/npm-inventory.json')
    sign_app(app, policy / 'entitlements.mac.plist', policy / 'entitlements.mac.inherit.plist')
    smoke_launch(app)
    version = manifest['tag'][1:]
    dmg_path = create_dmg(app, release, version)
    subprocess.run(['hdiutil', 'verify', str(dmg_path)], check=True)
    with mounted_app(dmg_path, app.name) as installed:
        verify_signature(installed)
        verify_notices(installed / 'Contents/Resources')
        check_light_app(installed, manifest)
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Use a fresh release output directory')
    output.mkdir()
    shutil.copy2(dmg_path, output / dmg_path.name)
    verify_signature(app)
    write_json(output / 'validation.json', {
        'architecture': arch, 'application': app.name, 'version': version,
        'runner_macos_version': run(['sw_vers', '-productVersion']),
        'light_stamp_and_no_agent_payload': True, 'dmg_integrity': True,
        'codesign_exit_code': 0,
        'signature_type': 'ad-hoc', 'archives_signature_verified': True,
        'native_process_smoke_test': True,
        'license_notices_included': True,
        'license_review_publisher_declarations': license_inventory['publisher_declaration_only'],
        'stable_application_identity': identity,
        'developer_id': False, 'notarized': False,
        'interactive_install_and_launch_test': 'not performed by CI',
    })
    provenance = {**manifest, 'workflow_repository': os.environ.get('GITHUB_REPOSITORY'),
                  'workflow_sha': os.environ.get('GITHUB_SHA'),
                  'workflow_run_url': f'https://github.com/{os.environ.get("GITHUB_REPOSITORY")}/actions/runs/{os.environ.get("GITHUB_RUN_ID")}',
                  'source_modifications': [],
                  'artifact_processing': ['stage redistribution notices', 'inside-out ad-hoc signing',
                                          'repack signed app', 'verify installer contents'],
                  'app_bundle_id': plist.get('CFBundleIdentifier'),
                  'runner_macos_version': run(['sw_vers', '-productVersion']),
                  'minimum_macos': plist.get('LSMinimumSystemVersion')}
    write_json(output / 'build-manifest.json', provenance)
    french_url = (f'https://github.com/{os.environ.get("GITHUB_REPOSITORY")}/releases/download/'
                  f'{manifest["release_tag"]}/RELEASE_NOTES.fr.md')
    english, french = render_notes(manifest, app.name, provenance['workflow_run_url'], french_url)
    (output / 'RELEASE_NOTES.md').write_text(english)
    (output / 'RELEASE_NOTES.fr.md').write_text(french)
    checksums = ''.join(f'{digest(path)}  {path.name}\n' for path in sorted(output.iterdir()))
    (output / 'SHA256SUMS').write_text(checksums)
    summary(f'Validated **{manifest["tag"]}** for Mac ARM64. DMG and SHA-256 checksums are ready.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    package(read_json(args.manifest), args.source, args.output)
