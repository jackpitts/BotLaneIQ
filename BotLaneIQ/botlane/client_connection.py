"""Remember paths and locate the local League client without retaining secrets.

Discovery is deliberately bounded: an explicit path, a few known installation
directories and the League entries in RiotClientInstalls.json. It never searches
drives recursively, reads process arguments, or stores a lockfile's contents.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PureWindowsPath
import re

from .lcu import LCUClient, LCUError


CLIENT_SETTING_KEY = "client_connection"
DEFAULT_CLIENT_SETTINGS = {"lockfile_path": "", "ca_file": "", "auto_connect": True}
MAX_MANIFEST_BYTES = 131_072
MAX_ASSOCIATED_INSTALLS = 64
MAX_CANDIDATES = 32
MAX_CONNECTION_ATTEMPTS = 3
REQUEST_TIMEOUT_SECONDS = 2
RECOVERABLE_CONNECTION_ERRORS = frozenset(("lockfile", "connection", "authorization", "not_ready"))


def _local_path(value, *, label, lockfile=False):
    if not isinstance(value, str):
        raise ValueError(f"{label}: percorso non valido.")
    value = value.strip()
    if not value:
        return ""
    if len(value) > 4096 or any(ord(char) < 32 for char in value):
        raise ValueError(f"{label}: percorso non valido.")
    # UNC/device paths and URLs can access a remote host; this integration only
    # needs normal local absolute filesystem paths. Windows paths are accepted
    # while running portable validation tests on another operating system.
    if value.startswith(("\\\\", "//")) or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
        raise ValueError(f"{label}: scegli un file locale.")
    windows = PureWindowsPath(value)
    native = Path(value).expanduser()
    if not windows.is_absolute() and not native.is_absolute():
        raise ValueError(f"{label}: scegli un percorso assoluto.")
    if windows.drive.startswith("\\\\"):
        raise ValueError(f"{label}: scegli un file locale.")
    if lockfile and windows.name.casefold() != "lockfile":
        raise ValueError("Seleziona il file chiamato lockfile nella cartella di League.")
    return str(native) if value.startswith("~") else value


def validate_client_settings(settings, *, partial=False):
    """Strictly allow only non-secret preferences; never copy unknown fields."""
    if not isinstance(settings, dict) or set(settings) - set(DEFAULT_CLIENT_SETTINGS):
        raise ValueError("Impostazioni client non valide: sono ammessi solo percorsi e collegamento automatico.")
    result = {} if partial else dict(DEFAULT_CLIENT_SETTINGS)
    for key, value in settings.items():
        if key == "auto_connect":
            if type(value) is not bool:
                raise ValueError("Il collegamento automatico deve essere attivo o disattivo.")
            result[key] = value
        else:
            result[key] = _local_path(value, label="Lockfile" if key == "lockfile_path" else "Certificato CA",
                                      lockfile=key == "lockfile_path")
    return result


def load_client_settings(value):
    """Recover valid fields from an old/corrupt setting without exposing extras.

    Settings written by this module are always fully validated. A manually
    damaged DB should not stop the rest of the application from starting.
    """
    result = dict(DEFAULT_CLIENT_SETTINGS)
    if not isinstance(value, dict):
        return result
    for key in DEFAULT_CLIENT_SETTINGS:
        if key in value:
            try:
                result.update(validate_client_settings({key: value[key]}, partial=True))
            except ValueError:
                pass
    return result


def _manifest_league_paths(path):
    """Read only a bounded, best-effort launcher manifest's known League keys."""
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            return []
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return []
    associated = data.get("associated_client") if isinstance(data, dict) else None
    if not isinstance(associated, dict) or len(associated) > MAX_ASSOCIATED_INSTALLS:
        return []
    candidates = []
    for installed in associated:
        if not isinstance(installed, str):
            continue
        # Manifest variants may identify an executable or its installation
        # directory. A directory is accepted only with LeagueClient.exe present;
        # other Riot products, executable arguments and values are ignored.
        try:
            installed = _local_path(installed, label="Cartella League")
        except ValueError:
            continue
        cls = PureWindowsPath if "\\" in installed else Path
        source = cls(installed)
        if source.name.casefold() == "leagueclient.exe":
            parent = str(source.parent)
        else:
            try:
                if not Path(str(source / "LeagueClient.exe")).is_file():
                    continue
            except (OSError, ValueError):
                continue
            parent = str(source)
        candidate = parent.rstrip("/\\") + ("\\" if "\\" in installed else "/") + "lockfile"
        try:
            candidates.append(_local_path(candidate, label="Lockfile", lockfile=True))
        except ValueError:
            continue
    return candidates


def lockfile_candidates(lockfile_path="", *, environ=None, windows=None):
    """Return at most 32 non-secret paths, in preference order.

    `environ` and `windows` allow deterministic offline tests. On non-Windows
    platforms only an explicitly chosen path is examined.
    """
    env = os.environ if environ is None else environ
    is_windows = os.name == "nt" if windows is None else bool(windows)
    candidates, seen = [], set()

    def add(path, source):
        try:
            value = _local_path(str(path), label="Lockfile", lockfile=True)
        except (ValueError, TypeError):
            return
        identity = value.replace("\\", "/").casefold() if is_windows else value
        if value and identity not in seen and len(candidates) < MAX_CANDIDATES:
            seen.add(identity)
            candidates.append({"path": value, "source": source})

    if lockfile_path:
        add(lockfile_path, "saved")
    if not is_windows:
        return candidates

    # A launcher manifest can locate League on a non-system drive. Never follow
    # arbitrary files from it: only the bounded associated_client mapping above.
    program_data = env.get("PROGRAMDATA") or env.get("ProgramData")
    if program_data:
        try:
            program_data = _local_path(program_data, label="Cartella Riot")
        except ValueError:
            program_data = None
        if program_data:
            manifest = Path(program_data) / "Riot Games" / "RiotClientInstalls.json"
            for path in _manifest_league_paths(manifest):
                add(path, "riot_manifest")

    system_drive = env.get("SystemDrive", "C:")
    if not re.fullmatch(r"[A-Za-z]:", system_drive):
        system_drive = "C:"
    add(str(PureWindowsPath(system_drive + "\\") / "Riot Games" / "League of Legends" / "lockfile"), "standard")
    for variable in ("ProgramFiles", "ProgramFiles(x86)"):
        root = env.get(variable)
        if root:
            # Path handles actual native Windows paths in production and test
            # fixture paths on Linux; PureWindowsPath handles backslash fixtures.
            cls = PureWindowsPath if "\\" in root else Path
            add(str(cls(root) / "Riot Games" / "League of Legends" / "lockfile"), "standard")
    return candidates


def existing_lockfiles(settings=None, *, environ=None, windows=None):
    """Yield small current candidates; never read passwords during discovery."""
    options = validate_client_settings({} if settings is None else settings)
    for candidate in lockfile_candidates(options["lockfile_path"], environ=environ, windows=windows):
        try:
            path = Path(candidate["path"])
            if path.is_file() and 0 < path.stat().st_size <= 8192:
                yield candidate
        except (OSError, ValueError):
            continue


def find_lockfile(settings=None, *, environ=None, windows=None):
    """Locate the preferred small lockfile, without establishing a connection."""
    return next(existing_lockfiles(settings, environ=environ, windows=windows), None)


def read_client_snapshot(settings=None, *, bundled_ca=None, environ=None, windows=None):
    """Read a fresh local session, or return a quiet waiting state.

    Constructing LCUClient on every call re-reads rotated port/password values.
    The GUI owns polling, cancellation and generation checks. `auto_connect`
    controls its timer, not this function, so manual reads keep working when off.
    Certificate/network/invalid-lockfile errors retain LCUError's safe messages.
    """
    options = validate_client_settings({} if settings is None else settings)
    # A leftover lockfile from an old installation must not monopolize every
    # reconnect attempt. Try only a few candidates, each with a short local
    # request timeout. One snapshot uses at most three GET requests.
    from itertools import islice
    candidates = list(islice(existing_lockfiles(options, environ=environ, windows=windows), MAX_CONNECTION_ATTEMPTS))
    if not candidates:
        return {"connected": False, "phase": "WaitingForClient", "session": None,
                "notice": "In attesa di League. Il collegamento riprenderà quando apri il client.",
                "connection": {"state": "waiting", "path": options["lockfile_path"],
                               "source": "saved" if options["lockfile_path"] else "discovery"}}
    ca_file = options["ca_file"] or bundled_ca
    if not ca_file:
        ca_file = Path(__file__).resolve().parents[1] / "data" / "riotgames.pem"
    last_error = None
    for selected in candidates:
        try:
            snapshot = LCUClient(selected["path"], ca_file=ca_file, timeout=REQUEST_TIMEOUT_SECONDS).snapshot()
            return {**snapshot, "connection": {"state": "connected", **selected}}
        except LCUError as exc:
            if exc.code not in RECOVERABLE_CONNECTION_ERRORS:
                # In particular, certificate verification failures are explicit
                # and terminal: discovery never weakens TLS or hides bad trust.
                raise
            last_error = exc
    raise last_error from None
