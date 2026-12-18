"""Build a Swift package's executable, assemble it into an `.app` bundle, and sign it.

`swift_build` runs ``swift build -c release`` on the package a caller names, into the
scratch folder a caller has already made private (never into the checkout, like
swift_gate's builds, and never under a shared temporary folder where another user could swap the
product before it is signed), and asks SwiftPM where it put the product rather than
assuming the layout. `assemble` lays out ``<out>/<app name>/Contents/{MacOS/<executable>,
Info.plist}`` from the built executable and the property list `info_plist` writes
(app_plist's, re-exported here), and copies any resources a caller names (an icon, say)
into ``Contents/Resources/``.
`sign_bundle` signs the bundle and verifies the signature strictly, refusing first an
output folder that is not a secure path (one another user, or anything above it, could
change), then signing at the resolved path that check judged; a caller may opt in to
the hardened runtime and to an entitlements file, which `sign_argv` adds to the call.
`designated_requirement` reads the signature's designated requirement, which an app can
record and later demand of its installed bundle through `verify_argv`'s `requirement`.

The signing identity is a local setting, read by swift_gate's own reader from a file that
must live outside every checkout: `read_identity` refuses a setting inside one, and
refuses an absent setting with how to write it. The identity is never printed: every
codesign output passes through `redact` first. Info.plist holds no signing value.

A refusal is `Refused` (exit 2); a build, sign or verify that fails is `BuildFailed`
(exit 1). Both carry a message that is safe to print.

Entry point assumptions: imported by an app's modules, with this library's ``src/`` and
the shared libraries on `sys.path`. Every tool runs from the entry script's folder.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final, Protocol

import swgate_signing
from app_host import Host

# Re-exported: info_plist and its floor moved to app_plist, and every caller that reaches
# them here keeps working unchanged.
from app_plist import MINIMUM_SYSTEM as MINIMUM_SYSTEM
from app_plist import info_plist as info_plist

#: The bound on one swift build: a cold release build of a package takes minutes.
SWIFT_TIMEOUT_S: Final = 900.0
#: The bound on one codesign call.
CODESIGN_TIMEOUT_S: Final = 60.0
#: The bound on one git call: swift_gate's, so a slow git refuses neither tool alone.
GIT_TIMEOUT_S: Final = swgate_signing.GIT_TIMEOUT_SECONDS
#: The bundle's executable folder and its property list, inside `Contents/`.
_CONTENTS: Final = "Contents"
_MACOS: Final = "MacOS"
_INFO_PLIST: Final = "Info.plist"
#: The folder inside `Contents/` that holds a bundle's resources, an icon among them.
_RESOURCES: Final = "Resources"
#: The names that would stay at, or step out of, the Resources folder.
_DOT_PARTS: Final = frozenset({".", ".."})
#: codesign --verify's exit for a valid signature that does not meet the -R requirement.
REQUIREMENT_UNMET_EXIT: Final = 3
#: The line of ``codesign -d -r-``'s standard output that states the designated
#: requirement. An implicit one (an ad hoc signature's) is marked as a comment.
_DESIGNATED: Final = re.compile(r"^(?:# )?designated => (.*)$")
#: The group and other write bits: either lets someone else swap a bundle in the folder.
_SHARED_WRITE: Final = stat.S_IWGRP | stat.S_IWOTH
#: root's user id: a folder of root's is as safe to sign under as one of the user's.
_ROOT_UID: Final = 0
#: No resources: read-only, so the shared default can never be changed.
_NO_RESOURCES: Final[Mapping[str, Path]] = MappingProxyType({})


class Refused(Exception):
    """The command will not run as asked; its message says why and is safe to print."""


class BuildFailed(Exception):
    """A build, sign or verify step failed; its message is safe to print."""


class BundleSpec(Protocol):
    """A bundle's names and version, as an app's layout holds them.

    Read-only, so a frozen dataclass's fields satisfy it.
    """

    @property
    def bundle_id(self) -> str:
        """The bundle identifier, `CFBundleIdentifier`."""

    @property
    def display_name(self) -> str:
        """The name macOS shows, `CFBundleName` and `CFBundleDisplayName`."""

    @property
    def executable(self) -> str:
        """The executable's file name in `Contents/MacOS/`, and SwiftPM's product."""

    @property
    def version(self) -> str:
        """The version both version keys carry."""

    @property
    def app_name(self) -> str:
        """The bundle folder's name, ending in `.app`."""


def bundle_executable(bundle: Path, bundle_info: BundleSpec) -> Path:
    """The executable inside `bundle`."""
    return bundle / _CONTENTS / _MACOS / bundle_info.executable


def _run(
    host: Host, argv: list[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Run one tool from the entry script's folder; one that cannot run is BuildFailed.

    A timeout says so apart from a tool that never started, since it did start and hung.
    """
    try:
        return host.run(argv, cwd=host.script.parent, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BuildFailed(f"{argv[0]} timed out after {timeout:g}s") from None
    except OSError as error:
        raise BuildFailed(f"could not run {argv[0]} ({type(error).__name__})") from None


def last_line(done: subprocess.CompletedProcess[str]) -> str:
    """The last line of a tool's output, stderr first, for a one-line failure."""
    lines = (done.stderr or done.stdout).strip().splitlines()
    return lines[-1] if lines else "no output"


def swift_build(host: Host, package: Path, scratch: Path, executable: str) -> Path:
    """Build `package` in release into `scratch`; return the built `executable`'s path."""
    common = [
        "swift",
        "build",
        "-c",
        "release",
        "--package-path",
        str(package),
        "--scratch-path",
        str(scratch),
    ]
    done = _run(host, common, SWIFT_TIMEOUT_S)
    if done.returncode != 0:
        raise BuildFailed(
            f"swift build failed (exit {done.returncode}): {last_line(done)}"
        )
    where = _run(host, [*common, "--show-bin-path"], SWIFT_TIMEOUT_S)
    lines = where.stdout.strip().splitlines()
    if where.returncode != 0 or not lines:
        raise BuildFailed("swift build --show-bin-path did not name the product folder")
    built = Path(lines[-1].strip()) / executable
    if not built.is_file():
        raise BuildFailed(f"swift build left no {executable} in its product folder")
    return built


def _refuse_resource_names(resources: Mapping[str, Path]) -> None:
    """Refused when a resource's name is not one plain file name inside Resources/."""
    for name in resources:
        if not name or "/" in name or name in _DOT_PARTS:
            raise Refused(
                f"a bundle resource's name must be one file name, not {name!r}"
            )


def _resolved_out_dir(out_dir: Path) -> Path:
    """`out_dir`, made if absent, then made absolute and every link in it resolved.

    It is made before it is resolved because resolving a folder not yet made cannot
    resolve a link inside it; BuildFailed when it cannot be made or resolved.
    """
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        return Path(os.path.abspath(out_dir)).resolve(strict=True)
    # A link loop is RuntimeError before Python 3.13 and OSError from it.
    except (OSError, RuntimeError) as error:
        raise BuildFailed(
            f"could not resolve the output folder {out_dir} ({type(error).__name__})"
        ) from None


def assemble(
    bundle_info: BundleSpec,
    out_dir: Path,
    built: Path,
    plist: bytes,
    *,
    resources: Mapping[str, Path] = _NO_RESOURCES,
) -> Path:
    """Assemble the bundle in `out_dir` from `built` and the `plist`; return the bundle.

    `out_dir` is made (when absent), made absolute and resolved first, and the bundle is
    assembled and returned in that resolved folder, so a caller signs (`sign_bundle`,
    which resolves its folder again) in the very folder the bundle was built in, not
    wherever a link in the given path later leads. Each of `resources` (a file name in
    the bundle, and the file to copy there) goes into ``Contents/Resources/``; with
    none, the bundle has no Resources folder at all.
    """
    bundle = _resolved_out_dir(out_dir) / bundle_info.app_name
    if bundle.exists():
        raise Refused(
            f"{bundle} already exists; remove it or choose another output folder"
        )
    _refuse_resource_names(resources)
    executable = bundle_executable(bundle, bundle_info)
    try:
        executable.parent.mkdir(parents=True)
        shutil.copy2(built, executable)
        (bundle / _CONTENTS / _INFO_PLIST).write_bytes(plist)
        for name, source in resources.items():
            folder = bundle / _CONTENTS / _RESOURCES
            folder.mkdir(exist_ok=True)
            shutil.copy2(source, folder / name)
    except OSError as error:
        raise BuildFailed(
            f"could not assemble {bundle} ({type(error).__name__})"
        ) from None
    return bundle


def read_identity(host: Host, signing_config: Path) -> str:
    """The identity set in `signing_config`; Refused when absent, in a checkout or malformed."""
    try:
        roots = (
            *swgate_signing.checkout_roots(
                host.script.parent, host.run, timeout=GIT_TIMEOUT_S, home=host.home
            ),
            *swgate_signing.enclosing_checkout(
                signing_config, host.run, timeout=GIT_TIMEOUT_S, home=host.home
            ),
        )
        setting = swgate_signing.read_signing_identity(
            signing_config, checkout_roots=roots, home=host.home
        )
    except swgate_signing.SigningConfigError as error:
        raise Refused(str(error)) from None
    if isinstance(setting, swgate_signing.NotConfigured):
        shown = swgate_signing.render_path(signing_config, host.home)
        raise Refused(
            f'no signing identity is set: write identity = "<codesign identity>" to '
            f"{shown}, a file outside every checkout, then run this again"
        )
    return setting.identity


def _codesign(host: Host, identity: str, step: str, argv: list[str]) -> None:
    """Run one codesign step; a nonzero exit is BuildFailed with its output redacted."""
    done = _run(host, argv, CODESIGN_TIMEOUT_S)
    if done.returncode != 0:
        output = swgate_signing.redact(
            (done.stdout + done.stderr).strip(), identity, home=host.home
        )
        raise BuildFailed(f"codesign {step} failed (exit {done.returncode}):\n{output}")


def verify_argv(bundle: Path, requirement: str | None = None) -> list[str]:
    """The strict signature check of `bundle`; with `requirement`, demanding it too.

    codesign reads ``-R``'s value as a file path unless it starts with ``=``, which marks
    the rest as requirement text, so the text travels as ``-R=<text>``. A signature that
    is valid but does not meet the requirement exits `REQUIREMENT_UNMET_EXIT`.
    """
    demand = [] if requirement is None else [f"-R={requirement}"]
    return ["codesign", "--verify", "--strict", "--verbose=2", *demand, str(bundle)]


def _designated_line(stdout: str) -> str | None:
    """The requirement on the one ``designated =>`` line of codesign's display, if one."""
    found = [
        match.group(1).strip()
        for match in map(_DESIGNATED.match, stdout.splitlines())
        if match is not None
    ]
    return found[0] if len(found) == 1 and found[0] else None


def designated_requirement(host: Host, bundle: Path) -> str:
    """The designated requirement of `bundle`'s signature, as codesign states it.

    It names the signing certificate, so neither it nor codesign's output is ever put in
    a message: a display that fails, or that does not print exactly one requirement, is
    BuildFailed saying only which.
    """
    done = _run(host, ["codesign", "-d", "-r-", str(bundle)], CODESIGN_TIMEOUT_S)
    if done.returncode != 0:
        raise BuildFailed(
            "codesign could not read the app's designated requirement "
            f"(exit {done.returncode})"
        )
    requirement = _designated_line(done.stdout)
    if requirement is None:
        raise BuildFailed("codesign did not print one designated requirement")
    return requirement


def sign_argv(
    bundle: Path,
    identity: str,
    *,
    hardened_runtime: bool = False,
    entitlements: Path | None = None,
) -> list[str]:
    """The codesign call that signs `bundle` with `identity`.

    With `hardened_runtime` the signature carries the hardened runtime
    (``--options runtime``), so the loader ignores ``DYLD_`` variables and loads only
    libraries Apple or the app's own team signed. With `entitlements`, that property list
    is signed in as the app's entitlements. Both are off by default, so a caller that asks
    for neither keeps the call it always had.
    """
    runtime = ["--options", "runtime"] if hardened_runtime else []
    granted = [] if entitlements is None else ["--entitlements", str(entitlements)]
    return [
        "codesign",
        "--force",
        "--sign",
        identity,
        "--timestamp=none",
        *runtime,
        *granted,
        str(bundle),
    ]


def _running_uid() -> int | None:  # pragma: only-on posix
    """The running user's id, or None on Windows, which has no POSIX uid."""
    if sys.platform == "win32":  # pragma: only-on win32
        return None
    return os.getuid()


def _canonical_folder(folder: Path, shown: str) -> Path:
    """`folder` made absolute against this process's working folder, every link resolved.

    Refused when it cannot be resolved (missing, or a link loop), so the check never
    fails open.
    """
    try:
        return Path(os.path.abspath(folder)).resolve(strict=True)
    # A link loop is RuntimeError before Python 3.13 and OSError from it.
    except (OSError, RuntimeError) as error:
        raise Refused(
            f"could not check the output folder {shown} ({type(error).__name__}); "
            "refusing to sign there"
        ) from None


def _secure_levels(canonical: Path) -> list[Path]:
    """Every folder from the root down to `canonical`, root first."""
    return [*reversed(canonical.parents), canonical]


def _judge_posix_owner_and_mode(
    where: str, status: os.stat_result, *, final: bool
) -> None:  # pragma: only-on posix
    """Refused unless `status` is owned and moded safely under POSIX rules."""
    uid = _running_uid()
    owners = (uid,) if final else (uid, _ROOT_UID)
    if status.st_uid not in owners:
        raise Refused(f"{where} belongs to another user; refusing to sign there")
    mode = stat.S_IMODE(status.st_mode)
    if mode & _SHARED_WRITE and (final or not mode & stat.S_ISVTX):
        raise Refused(
            f"{where} has mode {mode:04o}, which lets group or others write it: run "
            "chmod go-w on it, or choose another output folder"
        )


def _judge_level(
    level: Path, status: os.stat_result, *, final: bool, home: Path, shown: str
) -> None:
    """Refused unless `level` is a real folder, owned and moded so that it is safe here.

    The output folder itself (`final`) must be the user's own and not group or other
    writable at all. A folder above it may be root's too, and may be writable by others
    only when sticky: then no one but an entry's owning user (the user or root, as every level
    below is held to) can move or replace that entry. On Windows, which has no POSIX
    owners or directory mode bits, only the real-folder check applies.
    """
    where = (
        f"the output folder {shown}"
        if final
        else f"the folder {swgate_signing.render_path(level, home)} above the output "
        f"folder {shown}"
    )
    if not stat.S_ISDIR(status.st_mode):
        raise Refused(f"{where} is not a folder (a link?); refusing to sign there")
    if sys.platform == "win32":  # pragma: only-on win32
        return
    _judge_posix_owner_and_mode(where, status, final=final)  # pragma: only-on posix


def require_signable_folder(
    folder: Path, home: Path, *, lstat: Callable[[Path], os.stat_result] = os.lstat
) -> Path:
    """The resolved `folder`, once it and every folder above it are safe to sign in.

    The bundle a caller signs sits in `folder` (its output folder) between assembly and
    signing; a folder another user could change, or one reached through anything they
    could change, would let them put a bundle of their own there for the identity to
    sign. So `folder` is made absolute and resolved once, and every folder from the root
    down to it is judged as a secure path, read by `lstat`, which never follows a link:
    each must be a real folder, not a link; the output folder must be the user's own and
    not group or other writable; a folder above it may be the user's or root's, and
    writable by others only when sticky (as ``/tmp`` is). The caller signs at the
    returned path, which no other user can redirect. Folders are judged as found, never
    chmodded: they are the caller's choice. Anything that cannot be checked is Refused
    too, so the check never fails open.
    """
    shown = swgate_signing.render_path(folder, home)
    canonical = _canonical_folder(folder, shown)
    for level in _secure_levels(canonical):
        try:
            status = lstat(level)
        except OSError as error:
            raise Refused(
                f"could not check the output folder {shown} ({type(error).__name__}); "
                "refusing to sign there"
            ) from None
        _judge_level(level, status, final=level == canonical, home=home, shown=shown)
    return canonical


def sign_bundle(
    host: Host,
    bundle: Path,
    identity: str,
    *,
    hardened_runtime: bool = False,
    entitlements: Path | None = None,
) -> None:
    """Sign `bundle` with `identity`, then verify the signature strictly.

    `hardened_runtime` and `entitlements` are `sign_argv`'s, and off by default. The
    folder holding `bundle` is judged first (`require_signable_folder`), so nothing is
    signed where another user could have swapped the bundle since it was assembled, and
    codesign is handed the bundle in the resolved folder that check judged. Both paths
    are made absolute here, against this process's working folder, since codesign runs
    from the entry script's.
    """
    signed = require_signable_folder(bundle.parent, host.home) / bundle.name
    granted = None if entitlements is None else Path(os.path.abspath(entitlements))
    sign = sign_argv(
        signed, identity, hardened_runtime=hardened_runtime, entitlements=granted
    )
    _codesign(host, identity, "sign", sign)
    _codesign(host, identity, "verify", verify_argv(signed))
