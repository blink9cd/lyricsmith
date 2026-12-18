"""The Dock app's names, Info.plist keys and baked settings, each derived from a manifest.

Pure: this module decides what the installed app is called and what its bundle declares,
and `dk_app_install` builds, signs and places it. Every name comes from the manifest:
the bundle id is ``local.dockkit.<name>``, the URL scheme ``<name>-dock``, and the bundle
``<app.display_name>.app``. The Info.plist's extra keys name the icon, the one URL scheme
the runner hands results back through, and one document type, role ``Viewer`` with
``LSHandlerRank`` ``None``: a folder or file dropped on the Dock icon reaches the app, but
the app is never made the opener of anything. The settings document, ``dock-app.json``
in the bundle's resources, holds the `AppSettings` fields the Swift app decodes.

Entry point assumptions: imported with this folder on ``sys.path``; reads no file and no
environment (the installing shell's ``PATH`` is handed in), except that
`settings_document` makes the entry path absolute.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dk_manifest import Manifest
from dk_quick_action import send_file_types
from dk_settings_spec import declaration_document

#: The Dock app's version: the kit's, since the one app serves every tool.
KIT_VERSION: Final = "2.0.0"
#: The Swift package's executable product, and the bundle's executable.
EXECUTABLE: Final = "dock-kit-app"
#: Every Dock app's bundle id starts with this, then the manifest's name.
BUNDLE_ID_PREFIX: Final = "local.dockkit."
#: The URL scheme is the manifest's name and this.
SCHEME_SUFFIX: Final = "-dock"
#: The settings file's name in the bundle's resources, where the app looks for it.
SETTINGS_RESOURCE: Final = "dock-app.json"
#: ``CFBundleIconFile``'s value: the icon resource's name without its extension.
ICON_FILE_KEY: Final = "AppIcon"
#: The document type's role: the app reads what is dropped, and edits nothing.
DOCUMENT_ROLE: Final = "Viewer"
#: The rank that takes a drop yet claims no file type, so the app opens nothing by default.
HANDLER_RANK: Final = "None"
#: The document type's name, shown nowhere a person reads.
DOCUMENT_TYPE_NAME: Final = "Dropped item"


class NoAppSection(ValueError):
    """A manifest with no `app` section, which names no app to install."""


@dataclass(frozen=True)
class AppLayout:
    """The installed bundle's names; it satisfies signed_app's `BundleSpec`."""

    bundle_id: str
    display_name: str
    executable: str
    version: str
    app_name: str


def layout_for(manifest: Manifest) -> AppLayout:
    """The bundle's names for *manifest*; NoAppSection when it has no `app`."""
    if manifest.app is None:
        raise NoAppSection("the manifest has no app section, so there is no app")
    display_name = manifest.app.display_name
    return AppLayout(
        bundle_id=BUNDLE_ID_PREFIX + manifest.name,
        display_name=display_name,
        executable=EXECUTABLE,
        version=KIT_VERSION,
        app_name=f"{display_name}.app",
    )


def scheme_for(manifest: Manifest) -> str:
    """The URL scheme the runner hands *manifest*'s results to the app through.

    With an `app` section, dk_manifest's name rule (a letter, then up to 63 letters,
    digits and hyphens) makes this one `dk_handoff.SCHEME_PATTERN` takes.
    """
    return manifest.name + SCHEME_SUFFIX


def plist_extra(manifest: Manifest) -> dict[str, object]:
    """The Info.plist keys beyond signed_app's: the icon, the scheme, the drop types.

    Plain lists and dicts only, since plistlib refuses a tuple or mapping proxy nested
    as a value.
    """
    layout = layout_for(manifest)
    return {
        "CFBundleIconFile": ICON_FILE_KEY,
        "CFBundleURLTypes": [
            {
                "CFBundleURLName": layout.bundle_id,
                "CFBundleURLSchemes": [scheme_for(manifest)],
            }
        ],
        "CFBundleDocumentTypes": [
            {
                "CFBundleTypeName": DOCUMENT_TYPE_NAME,
                "CFBundleTypeRole": DOCUMENT_ROLE,
                "LSHandlerRank": HANDLER_RANK,
                "LSItemContentTypes": send_file_types(manifest.accepts),
            }
        ],
    }


def settings_document(
    manifest: Manifest, interpreter: str, entry: Path, path_env: str | None
) -> dict[str, object]:
    """``dock-app.json``'s fields, in the Swift `AppSettings`' snake_case keys.

    *interpreter* runs *entry*, the tool's dock entry script, made absolute and resolved
    so the app finds it from any working folder. *path_env* is the installing shell's
    ``PATH``, which the app gives the jobs it runs, since an app opened from the Dock
    gets a minimal one; the ``path`` key is left out when it is None. A manifest that
    declares tool settings adds ``settings`` (each declaration as the manifest spelled
    it) and ``collapsed_groups``; their values never go into this sealed document.
    ``accepts.expand`` is written only when true.
    """
    layout = layout_for(manifest)
    accepts: dict[str, object] = {
        "folders": manifest.accepts.folders,
        "extensions": list(manifest.accepts.extensions),
    }
    if manifest.accepts.expand:
        # Written only when true, so a tool that does not expand bakes the same bytes.
        accepts["expand"] = True
    document: dict[str, object] = {
        "name": manifest.name,
        "display_name": layout.display_name,
        "scheme": scheme_for(manifest),
        "interpreter": interpreter,
        "entry": str(entry.resolve()),
        "accepts": accepts,
    }
    if path_env is not None:
        document["path"] = path_env
    if manifest.settings:
        # Written only when declared, so a tool without settings bakes the same bytes.
        document["settings"] = [declaration_document(s) for s in manifest.settings]
        document["collapsed_groups"] = list(manifest.collapsed_groups)
    return document


def settings_bytes(
    manifest: Manifest, interpreter: str, entry: Path, path_env: str | None
) -> bytes:
    """`settings_document` as ASCII JSON, so no reader's encoding can change it."""
    document = settings_document(manifest, interpreter, entry, path_env)
    text = json.dumps(document, ensure_ascii=True, indent=2)
    return (text + "\n").encode("ascii")
