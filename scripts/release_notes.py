"""Render public release notes: English by default with a French companion."""


def render_notes(manifest, app_name, run_url, french_url):
    tag, revision = manifest['tag'], manifest['packaging_revision']
    source, sha = manifest['upstream_release_url'], manifest['sha']
    english = f'''# Hermes Desktop Light {tag} — Mac Apple Silicon (packaging {revision})

[Français]({french_url})

Unofficial remote-only Light client, without a bundled Hermes agent or Python runtime.

- Upstream release: {source}
- Upstream commit: `{sha}`
- Architecture: ARM64, for Apple Silicon Macs.
- Build and validation: {run_url}
- Upstream source files are unchanged. Signing and notice staging are recorded separately.
- Complete ad-hoc signature; no Apple Developer ID certificate or notarization.
- Redistribution notices are included in `Contents/Resources/licenses/`.

Download the DMG and copy **{app_name}** into Applications. macOS may require explicit
approval in System Settings → Privacy & Security. Quit the application before replacing it.
Updates are installed manually; no automatic application update feed is configured here.
Updating from v1.0.8 or earlier: Light now uses its own `HermesLight` settings folder. Saved Gateways
stay in the shared Hermes home; window and theme preferences start fresh, and you may need to select
your Gateway or sign in again.
The ZIP is an alternative archive of the same application. Check downloads against `SHA256SUMS`.

'''
    french = f'''# Hermes Desktop Light {tag} — Mac Apple Silicon (packaging {revision})

Client Light distant non officiel, sans agent Hermes ni runtime Python embarqués.

- Release upstream : {source}
- Commit upstream : `{sha}`
- Architecture : ARM64, pour Mac Apple Silicon.
- Build et validation : {run_url}
- Sources upstream inchangées ; signature et ajout des notices documentés séparément.
- Signature ad hoc complète ; aucun certificat Developer ID ni notarisation Apple.
- Notices de redistribution dans `Contents/Resources/licenses/`.

Télécharger le DMG et copier **{app_name}** dans Applications. macOS peut demander une
autorisation dans Réglages Système → Confidentialité et sécurité. Quitter l’application avant remplacement.
Les mises à jour sont manuelles ; aucun flux de mise à jour intégré n’est configuré ici.
Depuis la v1.0.8 ou une version antérieure : Light utilise désormais son propre dossier `HermesLight`.
Les Gateways enregistrées restent dans le dossier Hermes commun ; les préférences de fenêtre et de thème
repartent de zéro, et il peut être nécessaire de resélectionner la Gateway ou de se reconnecter.
Le ZIP est une archive alternative de la même application. Vérifier les fichiers avec `SHA256SUMS`.

'''
    return english, french
