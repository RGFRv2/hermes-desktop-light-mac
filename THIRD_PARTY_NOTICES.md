# Third-party notices

English · [Français](THIRD_PARTY_NOTICES.fr.md)

The root MIT license applies to this repository's automation and documentation. It does not replace licenses of the application or bundled dependencies.

## Hermes

[NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent) at `v0.23.0` uses the MIT License with `Copyright (c) 2025 Nous Research`. New packages copy the target checkout's actual license into `Hermes Light.app/Contents/Resources/licenses/HERMES-LICENSE.txt`.

## Electron, Chromium and npm dependencies

Packages retain Electron's license and Chromium's third-party notices from the locked archive. The inventory covers the installed production and peer dependency closure of the desktop workspace, including nested packages and workspace links confined to the source tree. This is a conservative list of potentially bundled components, not a runtime-only SBOM. Each listed package must have nonempty associated notices or an explicit version-bound supplement, plus a declared license; otherwise the build stops for review. First-party workspaces use the upstream repository license. Build-only dependencies are excluded. Automated collection does not resolve every possible obligation for artwork, fonts or other assets.

Generated notices live in `Hermes Light.app/Contents/Resources/licenses/`. Required notices are checked before signing and publication. Additional terms for fonts, artwork, native libraries and other upstream assets continue to apply.

Hermes and Nous Research names identify the upstream software. No affiliation, endorsement or ownership of those names is claimed.

## Version-bound notice supplements

Some published packages omit a standalone license. `notices/reviewed-packages.json` binds supplemental evidence to the exact package version, lockfile integrity and notice SHA-256. Source-license text is retained where found. Twelve current exceptions retain only the publisher's license declaration and available README; these do **not** establish complete license compliance. Their names are recorded in the app's npm inventory and `validation.json`. A dependency shipped inside another package archive (`bundledDependencies`) has no lockfile entry of its own: its supplement is bound to the parent archive integrity and is accepted only at the parent-declared bundled location. A new package version without notice coverage fails until reviewed. No blanket exception applies to future releases.

When a build on `main` stops for this reason, the workflow drafts the review evidence:
- It verifies each registry archive against the upstream lockfile.
- It fetches the license text at the package's source commit (published `gitHead` or release tag) and checks that it matches the declared license.
- It pushes the candidate notices to an `automation/notices-<tag>-<key>` branch.
- It opens an issue with the evidence and a link to open the pull request.

Packages it cannot resolve safely are listed in the issue for manual review. Nothing is merged or accepted without a person reviewing the pull request.
