"""Canonical project and filesystem path resolution for Bitwig MCP servers.

The Bitwig Controller API exposes the current project *name* and *modified* flag,
not a portable filesystem path. This module resolves that live project binding to
the project directory and enforces a single, shared path contract for every MCP
server. Bitwig itself is the source of truth for roots: configured project,
library, and sound-content locations are discovered from ``*.prefs`` (plus the
live recent-project list), while runtime state uses ``tempfile`` and
``platformdirs`` instead of hardcoded paths.

* ``recordings``       ``{projectDir}/recordings``            read/list
* ``samples``          ``{projectDir}/samples``               read/list
* ``managed samples``  ``{projectDir}/samples/drumsmcp``      read/write (persistent)
* ``assets``           discovered Bitwig library/sound content + optional env  read/list
* ``work``             OS temp dir + /drumsmcp-dsp (or optional env)          ephemeral

Environment variables remain strictly optional overrides; normal operation never
requires any path env var. ``BITWIG_PROJECT_OVERRIDE`` exists solely for headless
CLI/testing without Bitwig running.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from platformdirs import user_cache_dir, user_data_dir

from .bridge import BridgeError, bridge_project

APP_NAME = "drumsmcp"
WORK_DIR_NAME = "drumsmcp-dsp"
AUDIO_EXTENSIONS = (".wav", ".flac", ".aiff", ".aif", ".ogg", ".mp3", ".m4a")

DEFAULT_WORK_ENV_KEYS = (
    "DRUMSMCP_WORK_DIR",
    "DRUMSMCP_DSP_WORK_DIR",
    "VOICE_MCP_WORK_DIR",
    "VOICE_MCP_DSP_WORK_DIR",
)
DEFAULT_SAMPLES_ENV_KEYS = (
    "BITWIG_MANAGED_SAMPLES_DIR",
    "DRUMSMCP_SAMPLES_DIR",
    "VOICE_MCP_SAMPLES_DIR",
)


class PathResolutionError(ValueError):
    """Structured path/binding failure with a machine-readable code."""

    def __init__(self, message: str, code: str = "bad_request", details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def _split_env_paths(*keys: str) -> list[Path]:
    out: list[Path] = []
    for key in keys:
        raw = os.environ.get(key)
        if not raw:
            continue
        for part in raw.split(os.pathsep):
            if part.strip():
                out.append(Path(part.strip()).expanduser())
    return out


def _dedupe_paths(paths: Iterable[Path]) -> list[Path]:
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        try:
            rp = p.expanduser().resolve()
        except OSError:
            rp = p.expanduser()
        key = str(rp)
        if key not in seen:
            seen.add(key)
            out.append(rp)
    return out


def _first_env_path(keys: Iterable[str]) -> Path | None:
    for key in keys:
        raw = os.environ.get(key)
        if raw:
            return Path(raw).expanduser()
    return None


def _is_within(path: Path, root: Path) -> bool:
    try:
        p = path.resolve()
        r = root.resolve()
    except OSError:
        p, r = path, root
    return p == r or r in p.parents


def _within_any(path: Path, roots: Iterable[Path]) -> bool:
    return any(_is_within(path, root) for root in roots)


def default_work_dir() -> Path:
    """OS temp directory based scratch root (no hardcoded /tmp)."""
    return Path(tempfile.gettempdir()).expanduser() / WORK_DIR_NAME


def cache_dir() -> Path:
    """Platform cache directory for model weights and temporary DSP caches."""
    return Path(user_cache_dir(APP_NAME))


def data_dir() -> Path:
    """Platform user-data directory for persistent fallback artifacts."""
    return Path(user_data_dir(APP_NAME))


def default_managed_samples_dir() -> Path:
    return data_dir() / "samples"


def bitwig_config_dirs() -> list[Path]:
    """Bitwig Studio user/config directories for the current OS."""
    override = os.environ.get("BITWIG_CONFIG_DIR")
    if override:
        return _dedupe_paths([Path(override).expanduser()])
    home = Path.home()
    candidates: list[Path] = []
    if sys.platform.startswith("linux"):
        candidates = [home / ".BitwigStudio"]
    elif sys.platform == "darwin":
        candidates = [
            home / "Library" / "Application Support" / "Bitwig" / "Bitwig Studio",
            home / ".BitwigStudio",
        ]
    elif os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        roaming = os.environ.get("APPDATA")
        if local:
            candidates.append(Path(local) / "Bitwig" / "Bitwig Studio")
        if roaming:
            candidates.append(Path(roaming) / "Bitwig" / "Bitwig Studio")
        candidates.append(home / ".BitwigStudio")
    else:
        candidates = [home / ".BitwigStudio"]
    return _dedupe_paths(candidates)


def bitwig_prefs_files() -> list[Path]:
    """All Bitwig ``*.prefs`` files, newest first."""
    files: list[Path] = []
    seen: set[str] = set()
    for cfg in bitwig_config_dirs():
        prefs = cfg / "prefs"
        if not prefs.is_dir():
            continue
        for p in prefs.glob("*.prefs"):
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key not in seen:
                seen.add(key)
                files.append(p)

    def _mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    files.sort(key=lambda p: (_mtime(p), p.name), reverse=True)
    return files


_PREF_PATH_RE = re.compile(
    rb"(?:[A-Za-z]:[\\/]|/)[^\x00-\x1f\x7f-\xff]{1,600}"
)
_BWPROJECT_PATH_RE = re.compile(
    rb"(?:[A-Za-z]:[\\/]|/)[^\x00-\x1f\x7f-\xff]{1,600}?\.bwproject",
    re.IGNORECASE,
)


def _prefs_path_strings() -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for pref in bitwig_prefs_files():
        try:
            data = pref.read_bytes()
        except OSError:
            continue
        for match in _PREF_PATH_RE.finditer(data):
            raw = match.group(0).decode("utf-8", "ignore").strip()
            if not raw or raw in seen:
                continue
            seen.add(raw)
            out.append(raw)
    return out


def recent_project_paths() -> list[Path]:
    """Recent ``.bwproject`` paths from Bitwig prefs (cross-platform)."""
    out: list[Path] = []
    seen: set[str] = set()
    for pref in bitwig_prefs_files():
        try:
            data = pref.read_bytes()
        except OSError:
            continue
        for match in _BWPROJECT_PATH_RE.finditer(data):
            raw = match.group(0).decode("utf-8", "ignore").strip()
            if not raw:
                continue
            p = Path(raw)
            if not p.is_file():
                continue
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key not in seen:
                seen.add(key)
                out.append(p)
    return out


def _looks_like_projects_root(p: Path) -> bool:
    """True when a directory looks like a Bitwig projects folder."""
    try:
        if not p.is_dir():
            return False
        if p == Path.home() or p == Path(p.anchor):
            return False
        if any(p.glob("*.bwproject")):
            return True
        for child in p.iterdir():
            if not child.is_dir():
                continue
            try:
                if any(child.glob("*.bwproject")):
                    return True
            except OSError:
                continue
    except OSError:
        return False
    return False


def _default_project_candidates() -> list[Path]:
    home = Path.home()
    cands = [
        home / "Bitwig Studio" / "Projects",
        home / "Documents" / "Bitwig Studio" / "Projects",
    ]
    return [p for p in cands if p.is_dir()]


def bitwig_roots() -> dict[str, list[Path]]:
    """Discover Bitwig project/library/sound-content roots from prefs + OS defaults."""
    strings = _prefs_path_strings()
    existing_dirs: list[Path] = []
    for s in strings:
        try:
            p = Path(s).expanduser()
        except (OSError, ValueError):
            continue
        try:
            if p.is_dir():
                existing_dirs.append(p)
        except OSError:
            continue
    existing_dirs = _dedupe_paths(existing_dirs)

    project_roots: list[Path] = []
    for d in existing_dirs:
        if _looks_like_projects_root(d):
            project_roots.append(d)
        elif d.name.lower() in ("projects", "my projects") and "bitwig" in str(d).lower():
            project_roots.append(d)
    for p in recent_project_paths():
        candidate = p.parent.parent
        if _looks_like_projects_root(candidate) or candidate.name.lower() in (
            "projects",
            "my projects",
        ):
            project_roots.append(candidate)
    if not project_roots:
        project_roots.extend(_default_project_candidates())
    project_roots = _dedupe_paths(project_roots)

    bases: list[Path] = []
    for p in project_roots:
        if p.name.lower() in ("projects", "my projects"):
            bases.append(p.parent)
        else:
            bases.append(p)
    bases.extend(
        [
            Path.home() / "Bitwig Studio",
            Path.home() / "Documents" / "Bitwig Studio",
        ]
    )
    bases = _dedupe_paths([b for b in bases if b.is_dir()])

    library_roots: list[Path] = []
    for d in existing_dirs:
        nm = d.name.lower()
        if nm in ("library", "my library"):
            library_roots.append(d)
    for base in bases:
        for name in ("Library", "My Library"):
            cand = base / name
            if cand.is_dir():
                library_roots.append(cand)

    sound_roots: list[Path] = []
    for d in existing_dirs:
        nm = d.name.lower()
        if "sound content" in nm or nm in ("sound-content", "soundcontent"):
            sound_roots.append(d)
    for base in bases:
        for name in ("Sound Content", "Sound Content Locations"):
            cand = base / name
            if cand.is_dir():
                sound_roots.append(cand)

    return {
        "projects": project_roots,
        "libraries": _dedupe_paths(library_roots),
        "soundContent": _dedupe_paths(sound_roots),
    }


def projects_search_roots() -> list[Path]:
    """Project search roots: optional env override, else Bitwig's own config."""
    explicit = _split_env_paths(
        "BITWIG_PROJECTS_ROOTS",
        "BITWIG_MCP_PROJECTS_ROOT",
        "DRUMSMCP_PROJECTS_ROOT",
    )
    if explicit:
        return _dedupe_paths(explicit)
    return _dedupe_paths(bitwig_roots()["projects"])


def installed_package_roots() -> list[Path]:
    """Bitwig installed-packages roots (factory samples, presets, multisamples)."""
    roots: list[Path] = []
    for cfg in bitwig_config_dirs():
        pkgs = cfg / "installed-packages"
        if not pkgs.is_dir():
            continue
        try:
            versions = [p for p in pkgs.iterdir() if p.is_dir()]
        except OSError:
            continue
        versions.sort(key=lambda p: p.name, reverse=True)
        roots.extend(versions)
    return _dedupe_paths(roots)


def asset_roots() -> list[Path]:
    """Read-only external asset roots: optional env, else Bitwig library/content."""
    explicit = _split_env_paths("BITWIG_ASSET_ROOTS", "BITWIG_MCP_ASSET_ROOTS")
    if explicit:
        return _dedupe_paths(explicit)
    roots = bitwig_roots()
    return _dedupe_paths(
        roots["libraries"] + roots["soundContent"] + installed_package_roots()
    )


def output_roots() -> list[Path]:
    """Optional explicit allowlist for non-managed output locations."""
    return _dedupe_paths(_split_env_paths("BITWIG_OUTPUT_ROOTS"))


def project_override_path() -> Path | None:
    raw = os.environ.get("BITWIG_PROJECT_OVERRIDE")
    if not raw:
        return None
    return Path(raw).expanduser()


# Cache successful resolution only while the project name (and search roots)
# match. A changed project name immediately misses the cache and re-resolves.
_RESOLUTION_CACHE: dict[tuple[str, tuple[str, ...]], tuple[float, list[Path]]] = {}
_RESOLUTION_TTL = 15.0


def _resolve_project_path(
    name: str, *, refresh: bool = False
) -> tuple[Path | None, list[Path]]:
    wanted = name.strip().rstrip("*").strip()
    if not wanted:
        return None, []
    target = wanted.lower()
    roots = projects_search_roots()
    roots_sig = tuple(str(r) for r in roots)
    cache_key = (target, roots_sig)
    now = time.monotonic()
    if not refresh:
        hit = _RESOLUTION_CACHE.get(cache_key)
        if hit:
            stamp, cached = hit
            if now - stamp < _RESOLUTION_TTL and cached and all(p.exists() for p in cached):
                return (cached[0] if len(cached) == 1 else None), list(cached)

    recent = recent_project_paths()
    candidates: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        try:
            rp = p.expanduser().resolve()
        except OSError:
            rp = p.expanduser()
        key = str(rp)
        if key not in seen:
            seen.add(key)
            candidates.append(rp)

    for p in recent:
        if p.stem.lower() == target:
            add(p)
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for p in root.rglob("*.bwproject"):
                if p.stem.lower() == target:
                    add(p)
        except OSError:
            continue

    candidates.sort(key=lambda p: (str(p.parent).lower(), str(p).lower()))
    if candidates:
        _RESOLUTION_CACHE[cache_key] = (now, list(candidates))
        if len(_RESOLUTION_CACHE) > 32:
            oldest = min(_RESOLUTION_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _RESOLUTION_CACHE.pop(oldest, None)
    else:
        _RESOLUTION_CACHE.pop(cache_key, None)
    return (candidates[0] if len(candidates) == 1 else None), candidates


@dataclass
class ProjectBinding:
    name: str
    modified: bool
    binding: str  # "file" | "untitled" | "ambiguous" | "unknown"
    path: Path | None
    project_dir: Path | None
    candidates: list[Path] = field(default_factory=list)
    override: bool = False

    @property
    def recordings_dir(self) -> Path | None:
        return self.project_dir / "recordings" if self.project_dir else None

    @property
    def samples_dir(self) -> Path | None:
        return self.project_dir / "samples" if self.project_dir else None


def _binding_from_override(override: Path) -> ProjectBinding:
    override = override.expanduser()
    if not override.exists():
        raise PathResolutionError(
            f"BITWIG_PROJECT_OVERRIDE does not exist: {override}",
            "not_found",
            {"override": str(override)},
        )
    if override.is_dir():
        pdir = override.resolve()
        cands = sorted(pdir.glob("*.bwproject"))
        if len(cands) > 1:
            return ProjectBinding(
                name=pdir.name,
                modified=False,
                binding="ambiguous",
                path=None,
                project_dir=None,
                candidates=cands,
                override=True,
            )
        p = cands[0] if cands else None
        return ProjectBinding(
            name=p.stem if p else pdir.name,
            modified=False,
            binding="file",
            path=p,
            project_dir=pdir,
            candidates=cands,
            override=True,
        )
    if override.is_file():
        rp = override.resolve()
        return ProjectBinding(
            name=rp.stem,
            modified=False,
            binding="file",
            path=rp,
            project_dir=rp.parent,
            candidates=[rp],
            override=True,
        )
    raise PathResolutionError(
        f"BITWIG_PROJECT_OVERRIDE must be a project directory or .bwproject file: {override}",
        "bad_request",
        {"override": str(override)},
    )


def _ambiguous_error(binding: ProjectBinding, action: str = "resolve paths") -> PathResolutionError:
    cands = ", ".join(str(p) for p in binding.candidates)
    return PathResolutionError(
        f"Project '{binding.name}' is ambiguous: multiple .bwproject files match ({cands}). "
        "Remove the duplicate or set BITWIG_PROJECT_OVERRIDE to the intended project.",
        "ambiguous_project",
        {"project": binding.name, "candidates": [str(p) for p in binding.candidates], "action": action},
    )


def _probe_audio(path: Path) -> tuple[dict | None, str | None]:
    try:
        import soundfile as sf

        info = sf.info(str(path))
        return (
            {
                "format": str(info.format).lower(),
                "sampleRate": int(info.samplerate),
                "channels": int(info.channels),
                "frames": int(info.frames),
                "durationSec": round(float(info.duration), 4),
            },
            None,
        )
    except Exception as e:  # noqa: BLE001 - corrupt/unreadable files are reported per entry
        return None, f"{type(e).__name__}: {e}"


class PathResolver:
    """Per-server path resolver bound to one bridge base URL."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        work_env_keys: Iterable[str] | None = None,
        samples_env_keys: Iterable[str] | None = None,
    ):
        self.base_url = base_url
        self.work_env_keys = tuple(work_env_keys or DEFAULT_WORK_ENV_KEYS)
        self.samples_env_keys = tuple(samples_env_keys or DEFAULT_SAMPLES_ENV_KEYS)
        # Opaque fileId handles for the active project (cleared on project change).
        self._file_registry: dict[str, Path] = {}
        self._registry_project_key: str | None = None

    # ------------------------------------------------------------------
    # Project binding
    # ------------------------------------------------------------------
    def binding(self, *, refresh: bool = False) -> ProjectBinding:
        override = project_override_path()
        if override is not None:
            return _binding_from_override(override)

        res = bridge_project(base_url=self.base_url)
        name = str(res.get("name") or "").strip()
        modified = bool(res.get("modified", False))
        if not name:
            return ProjectBinding(
                name="",
                modified=modified,
                binding="unknown",
                path=None,
                project_dir=None,
            )

        path, candidates = _resolve_project_path(name, refresh=refresh)
        if not candidates:
            return ProjectBinding(
                name=name,
                modified=modified,
                binding="untitled",
                path=None,
                project_dir=None,
            )
        if len(candidates) > 1:
            return ProjectBinding(
                name=name,
                modified=modified,
                binding="ambiguous",
                path=None,
                project_dir=None,
                candidates=candidates,
            )
        return ProjectBinding(
            name=name,
            modified=modified,
            binding="file",
            path=path,
            project_dir=path.parent if path else None,
            candidates=candidates,
        )

    def safe_binding(self, *, refresh: bool = False) -> ProjectBinding | None:
        """Binding, or None when the bridge is unreachable. Ambiguity is preserved."""
        try:
            return self.binding(refresh=refresh)
        except BridgeError:
            return None

    def _binding_for_paths(self) -> ProjectBinding | None:
        b = self.safe_binding()
        if b is not None and b.binding == "ambiguous":
            raise _ambiguous_error(b)
        return b

    def project_info(self, *, refresh: bool = False) -> dict:
        b = self.binding(refresh=refresh)
        pdir = b.project_dir
        recordings = pdir / "recordings" if pdir else None
        samples = pdir / "samples" if pdir else None
        managed: Path | None
        if b.binding == "ambiguous":
            managed = None
            managed_source = "ambiguous"
        else:
            managed = self.managed_samples_dir(binding=b)
            managed_source = self.managed_samples_source(binding=b)

        roots = bitwig_roots()
        data: dict = {
            "name": b.name,
            "modified": b.modified,
            "projectBinding": b.binding,
            "projectOverride": str(project_override_path()) if b.override else None,
            "path": str(b.path) if b.path else None,
            "pathResolved": b.path is not None,
            "projectDir": str(pdir) if pdir else None,
            "recordingsDir": str(recordings) if recordings else None,
            "recordingsDirExists": bool(recordings and recordings.is_dir()),
            "samplesDir": str(samples) if samples else None,
            "samplesDirExists": bool(samples and samples.is_dir()),
            "managedSamplesDir": str(managed) if managed else None,
            "managedSamplesDirExists": bool(managed and managed.is_dir()),
            "managedSamplesSource": managed_source,
            "assetRoots": [str(p) for p in asset_roots()],
            "bitwigRoots": {
                "configDirs": [str(p) for p in bitwig_config_dirs() if p.exists()],
                "prefsFiles": [str(p) for p in bitwig_prefs_files()],
                "projects": [str(p) for p in roots["projects"]],
                "libraries": [str(p) for p in roots["libraries"]],
                "soundContent": [str(p) for p in roots["soundContent"]],
            },
        }
        if len(b.candidates) > 1:
            data["candidates"] = [str(p) for p in b.candidates]
        return data

    def project_root(self) -> Path | None:
        b = self._binding_for_paths()
        if b and b.binding == "file":
            return b.project_dir
        return None

    def recordings_dir(self) -> Path | None:
        b = self._binding_for_paths()
        if b and b.binding == "file":
            return b.recordings_dir
        return None

    def project_samples_dir(self) -> Path | None:
        b = self._binding_for_paths()
        if b and b.binding == "file":
            return b.samples_dir
        return None

    def recordings_source(self) -> str:
        b = self.safe_binding()
        if b is None:
            return "unresolved"
        if b.binding == "ambiguous":
            return "ambiguous"
        if b.binding == "file":
            return "override" if b.override else "project"
        if b.binding == "untitled":
            return "untitled"
        return "unresolved"

    # ------------------------------------------------------------------
    # Work and managed persistent roots
    # ------------------------------------------------------------------
    def work_dir(self) -> Path:
        env = _first_env_path(self.work_env_keys)
        if env:
            return env
        return default_work_dir()

    def managed_samples_dir(self, *, binding: ProjectBinding | None = None) -> Path:
        env = _first_env_path(self.samples_env_keys)
        if env:
            return env
        b = binding if binding is not None else self.safe_binding()
        if b is not None and b.binding == "ambiguous":
            raise _ambiguous_error(b)
        if b is not None and b.binding == "file" and b.project_dir:
            return b.project_dir / "samples" / "drumsmcp"
        return default_managed_samples_dir()

    def managed_samples_source(self, *, binding: ProjectBinding | None = None) -> str:
        if _first_env_path(self.samples_env_keys) is not None:
            return "env"
        b = binding if binding is not None else self.safe_binding()
        if b is not None and b.binding == "ambiguous":
            return "ambiguous"
        if b is not None and b.binding == "file" and b.project_dir:
            return "project"
        return "fallback"

    def is_temporary_path(self, p: str | os.PathLike) -> bool:
        rp = Path(os.path.expanduser(str(p))).resolve()
        for root in (Path(tempfile.gettempdir()), self.work_dir()):
            try:
                rr = root.resolve()
            except OSError:
                continue
            if rp == rr or rr in rp.parents:
                return True
        return False

    # ------------------------------------------------------------------
    # Logical file handles (fileId)
    # ------------------------------------------------------------------
    @staticmethod
    def _is_file_handle(value: str) -> bool:
        return value.startswith(("rec:", "smp:", "proj:", "asset:"))

    @staticmethod
    def _project_registry_key(b: ProjectBinding | None) -> str | None:
        if b is not None and b.binding == "file" and b.path is not None:
            return str(b.path)
        if b is not None:
            return b.binding
        return None

    def _sync_registry(self, b: ProjectBinding | None) -> None:
        key = self._project_registry_key(b)
        if key != self._registry_project_key:
            self._file_registry.clear()
            self._registry_project_key = key

    def _register_handle(
        self, prefix: str, key: str, path: Path, b: ProjectBinding | None
    ) -> str:
        self._sync_registry(b)
        rp = path.resolve()
        handle = f"{prefix}:{key}"
        existing = self._file_registry.get(handle)
        if existing is not None and existing != rp:
            suffix = hashlib.sha1(str(rp).encode("utf-8")).hexdigest()[:8]
            handle = f"{prefix}:{key}~{suffix}"
        self._file_registry[handle] = rp
        return handle

    def _structured_handle_path(
        self, ref: str, b: ProjectBinding | None
    ) -> Path | None:
        prefix, sep, key = ref.partition(":")
        if not sep or not key:
            return None
        key_variants = [key]
        if "~" in key:
            base_key = key.rsplit("~", 1)[0]
            if base_key:
                key_variants.append(base_key)
        if prefix == "rec":
            if b is None or b.binding != "file" or b.recordings_dir is None:
                return None
            root = b.recordings_dir
            for k in key_variants:
                cand = (root / k).resolve()
                if _is_within(cand, root) and cand.is_file():
                    return cand
            return None
        if prefix == "smp":
            if b is None or b.binding != "file" or b.samples_dir is None:
                return None
            root = b.samples_dir
            for k in key_variants:
                cand = (root / k).resolve()
                if _is_within(cand, root) and cand.is_file():
                    return cand
            return None
        if prefix == "asset":
            for root in asset_roots():
                try:
                    root_res = root.resolve()
                except OSError:
                    continue
                for k in key_variants:
                    cand = (root_res / k).resolve()
                    if _is_within(cand, root_res) and cand.is_file():
                        return cand
            return None
        if prefix == "proj":
            if b is None or b.binding != "file" or b.path is None or b.project_dir is None:
                return None
            refs = _bwproject_audio_references(b.path, b.project_dir)
            keys = _project_ref_keys(refs)
            for p in refs:
                if f"proj:{keys[str(p)]}" == ref:
                    return p
            return None
        return None

    def resolve_file_ref(
        self, ref: str, *, binding: ProjectBinding | None = None
    ) -> Path:
        """Resolve a fileId handle (or a normal raw path) to an existing file."""
        ref_s = str(ref)
        b = binding if binding is not None else self._binding_for_paths()
        if not self._is_file_handle(ref_s):
            return self._resolve_audio_path_raw(ref_s, b)
        self._sync_registry(b)
        hit = self._file_registry.get(ref_s)
        if hit is not None and hit.is_file():
            return hit.resolve()
        path = self._structured_handle_path(ref_s, b)
        if path is not None and path.is_file():
            self._sync_registry(b)
            self._file_registry[ref_s] = path.resolve()
            return path.resolve()
        raise PathResolutionError(
            f"Unknown or stale fileId handle: {ref_s}. Re-run list_audio_files or "
            "list_project_audio_references to refresh handles.",
            "not_found",
            {"fileId": ref_s},
        )

    # ------------------------------------------------------------------
    # Read roots and input resolution
    # ------------------------------------------------------------------
    def _ordered_read_roots(self, b: ProjectBinding | None) -> list[Path]:
        roots: list[Path] = []
        if b is not None and b.binding == "file" and b.project_dir:
            pdir = b.project_dir
            roots.extend(
                [
                    pdir / "recordings",
                    pdir / "samples",
                    pdir / "samples" / "drumsmcp",
                ]
            )
        # Managed samples can be env-overridden or use the global fallback.
        try:
            roots.append(self.managed_samples_dir(binding=b))
        except PathResolutionError:
            raise
        if b is not None and b.binding == "file" and b.project_dir:
            roots.append(b.project_dir)
        roots.extend(asset_roots())
        return _dedupe_paths(roots)

    def resolve_audio_path(self, p: str | os.PathLike) -> Path:
        """Resolve an input file or fileId handle within the configured contract.

        Handles (``rec:``, ``smp:``, ``proj:``, ``asset:``) are resolved inside the
        active project or Bitwig-discovered roots. Raw relative paths are searched
        strictly in order: recordingsDir, samplesDir, managedSamplesDir, projectDir,
        discovered library/sound-content roots (or optional env overrides). There is
        no CWD fallback. Raw absolute paths must land inside one of those roots or the
        work dir; symlinks escaping a root are rejected with ``path_outside_root``.
        """
        ref = str(p)
        if self._is_file_handle(ref):
            return self.resolve_file_ref(ref)
        b = self._binding_for_paths()
        return self._resolve_audio_path_raw(ref, b)

    def _resolve_audio_path_raw(
        self, p: str | os.PathLike, b: ProjectBinding | None = None
    ) -> Path:
        raw = Path(os.path.expanduser(str(p)))
        if b is None:
            b = self._binding_for_paths()
        ordered = self._ordered_read_roots(b)
        work = self.work_dir()

        if raw.is_absolute():
            target = raw.resolve()
            allowed = ordered + [work]
            if not _within_any(target, allowed):
                raise PathResolutionError(
                    f"Path outside configured read roots: {p}. Allowed: project recordings/"
                    "samples, managed samples, BITWIG_ASSET_ROOTS, or the work dir.",
                    "path_outside_root",
                    {
                        "path": str(target),
                        "allowedRoots": [str(r) for r in allowed],
                    },
                )
            if not target.is_file():
                raise PathResolutionError(
                    f"Audio file not found: {p}",
                    "not_found",
                    {"path": str(target)},
                )
            return target

        tried: list[str] = []
        outside = False
        for root in ordered:
            cand = root / raw
            try:
                rp = cand.resolve()
            except OSError:
                rp = cand
            if not _is_within(rp, root):
                outside = True
                tried.append(f"{cand} (escapes root)")
                continue
            tried.append(str(cand))
            if rp.is_file():
                return rp

        if outside:
            raise PathResolutionError(
                f"Relative path escapes its configured root: {p}",
                "path_outside_root",
                {"path": str(raw), "tried": tried},
            )
        raise PathResolutionError(
            f"Audio file not found: {p}. Tried: {'; '.join(tried) or '(no roots available)'}. "
            "Set BITWIG_ASSET_ROOTS for reference files outside the project.",
            "not_found",
            {"path": str(raw), "tried": tried},
        )

    resolve_input_path = resolve_audio_path

    # ------------------------------------------------------------------
    # Output resolution and atomic writes
    # ------------------------------------------------------------------
    def resolve_output_path(
        self,
        p: str | os.PathLike,
        *,
        persistent: bool = False,
        default_root: str | os.PathLike | None = None,
    ) -> Path:
        raw = Path(os.path.expanduser(str(p)))
        b = self._binding_for_paths()
        managed = self.managed_samples_dir(binding=b)
        work = self.work_dir()
        allowed = _dedupe_paths([managed, work, *output_roots()])

        if raw.is_absolute():
            out = raw.resolve()
            if persistent and self.is_temporary_path(out):
                raise PathResolutionError(
                    f"Output path {out} is temporary; refusing temporary path for Bitwig-referenced "
                    f"audio. Choose a persistent path under {managed}.",
                    "temporary_path",
                    {"path": str(out), "managedSamplesDir": str(managed)},
                )
            if not _within_any(out, allowed):
                raise PathResolutionError(
                    f"Output path outside allowed roots: {out}. Allowed: managed samples {managed}, "
                    f"work dir {work}.",
                    "path_outside_root",
                    {"path": str(out), "allowedRoots": [str(r) for r in allowed]},
                )
            return out

        base = (
            Path(default_root).expanduser().resolve()
            if default_root is not None
            else (managed if persistent else work)
        )
        out = (base / raw).resolve()
        if not _within_any(out, allowed):
            raise PathResolutionError(
                f"Output path outside allowed roots: {out}. Allowed: managed samples {managed}, "
                f"work dir {work}.",
                "path_outside_root",
                {"path": str(out), "allowedRoots": [str(r) for r in allowed]},
            )
        if persistent and self.is_temporary_path(out):
            raise PathResolutionError(
                f"Output path {out} is temporary; refusing temporary path for Bitwig-referenced "
                f"audio. Choose a persistent path under {managed}.",
                "temporary_path",
                {"path": str(out), "managedSamplesDir": str(managed)},
            )
        return out

    def persistent_reference(self, p: str | os.PathLike) -> Path:
        """Validate an absolute, persistent samplePath for a .bwmcp payload."""
        rp = Path(os.path.expanduser(str(p))).resolve()
        if not rp.is_file():
            raise PathResolutionError(
                f"Sample path does not exist: {p}",
                "not_found",
                {"path": str(rp)},
            )
        if self.is_temporary_path(rp):
            raise PathResolutionError(
                f"Sample path {rp} is temporary; refusing temporary path for a .bwmcp samplePath. "
                "Bitwig references the audio by absolute path, so copy it into the project "
                "recordings/samples or a persistent BITWIG_ASSET_ROOTS folder first.",
                "temporary_path",
                {"path": str(rp)},
            )
        return rp

    # ------------------------------------------------------------------
    # Audio file discovery
    # ------------------------------------------------------------------
    def list_audio_files(
        self,
        *,
        scope: str = "recordings",
        pattern: str | None = None,
        sort: str = "mtime_desc",
        limit: int = 50,
        include_metadata: bool = True,
        subdir: str | None = None,
        recursive: bool = True,
        extensions: list[str] | None = None,
        name_contains: str | None = None,
    ) -> dict:
        if scope not in ("project", "recordings", "samples", "assets"):
            raise PathResolutionError(
                "scope must be one of: project, recordings, samples, assets",
                "bad_request",
                {"scope": scope},
            )
        if not (1 <= int(limit) <= 1000):
            raise PathResolutionError("limit must be between 1 and 1000", "bad_request")
        if sort not in ("mtime_desc", "mtime", "name", "path", "duration"):
            raise PathResolutionError(
                "sort must be one of: mtime_desc, mtime, name, path, duration",
                "bad_request",
                {"sort": sort},
            )

        b = self._binding_for_paths()
        scope_label = scope
        handle_prefix = {
            "recordings": "rec",
            "samples": "smp",
            "project": "proj",
            "assets": "asset",
        }[scope]
        if scope == "assets":
            roots = asset_roots()
            if not roots:
                raise PathResolutionError(
                    "No Bitwig library/sound-content roots were discovered and "
                    "BITWIG_ASSET_ROOTS is not set; no asset roots to list.",
                    "precondition_failed",
                )
        else:
            if b is None or b.binding != "file" or b.project_dir is None:
                binding_name = b.binding if b else "unknown"
                raise PathResolutionError(
                    f"scope '{scope}' requires a resolved project file, but projectBinding is "
                    f"'{binding_name}'. Save the project or use scope='assets'.",
                    "precondition_failed",
                    {"projectBinding": binding_name},
                )
            pdir = b.project_dir
            if scope == "recordings":
                roots = [pdir / "recordings"]
            elif scope == "samples":
                roots = [pdir / "samples"]
            else:
                roots = [pdir]

        sub: Path | None = None
        if subdir:
            sub_raw = Path(subdir)
            if sub_raw.is_absolute() or any(part == ".." for part in sub_raw.parts):
                raise PathResolutionError(
                    "subdir must be a relative path without '..' components",
                    "bad_request",
                    {"subdir": subdir},
                )
            sub = sub_raw

        exts = tuple(
            (e.lower() if e.startswith(".") else f".{e.lower()}")
            for e in (extensions or AUDIO_EXTENSIONS)
        )
        pat = pattern.lower() if pattern else None
        contains = name_contains.lower() if name_contains else None

        root_records: list[dict] = []
        entries: list[dict] = []
        seen_paths: set[str] = set()

        for root in roots:
            try:
                root_res = root.expanduser().resolve()
            except OSError:
                root_res = root.expanduser()
            base = (root_res / sub).resolve() if sub is not None else root_res
            if not _is_within(base, root_res):
                raise PathResolutionError(
                    f"subdir escapes configured root: {base}",
                    "path_outside_root",
                    {"root": str(root_res), "path": str(base)},
                )
            base_exists = base.is_dir()
            root_records.append(
                {
                    "scope": scope_label,
                    "path": str(root_res),
                    "subdir": str(sub) if sub is not None else None,
                    "exists": base_exists,
                }
            )
            if sub is not None and not base_exists:
                raise PathResolutionError(
                    f"Directory not found: {base}",
                    "not_found",
                    {"root": str(root_res), "subdir": subdir},
                )
            if not base_exists:
                continue
            try:
                iterator = base.rglob("*") if recursive else base.iterdir()
                for cand in iterator:
                    try:
                        if not cand.is_file():
                            continue
                        target = cand.resolve()
                    except OSError:
                        continue
                    # Symlinks/paths escaping the configured root are ignored.
                    if not _is_within(target, root_res):
                        continue
                    key = str(target)
                    if key in seen_paths:
                        continue
                    if target.suffix.lower() not in exts:
                        continue
                    try:
                        rel = target.relative_to(root_res)
                    except ValueError:
                        rel = Path(target.name)
                    rel_str = str(rel)
                    nm = target.name
                    if pat is not None:
                        if not (
                            fnmatch.fnmatch(nm.lower(), pat)
                            or fnmatch.fnmatch(rel_str.lower(), pat)
                        ):
                            continue
                    if contains is not None and contains not in nm.lower():
                        continue
                    try:
                        st = target.stat()
                    except OSError:
                        continue
                    meta = None
                    meta_err = None
                    if include_metadata:
                        meta, meta_err = _probe_audio(target)
                    file_id = self._register_handle(
                        handle_prefix, rel_str, target, b
                    )
                    entry = {
                        "fileId": file_id,
                        "path": str(target),
                        "relativePath": rel_str,
                        "name": nm,
                        "extension": target.suffix.lower(),
                        "scope": scope_label,
                        "root": str(root_res),
                        "sizeBytes": int(st.st_size),
                        "modifiedAt": datetime.fromtimestamp(
                            st.st_mtime, tz=timezone.utc
                        ).isoformat().replace("+00:00", "Z"),
                        "metadata": meta,
                    }
                    if include_metadata and meta_err:
                        entry["metadataError"] = meta_err
                    seen_paths.add(key)
                    entries.append(entry)
            except PermissionError as e:
                raise PathResolutionError(
                    f"Permission denied while listing {base}: {e}",
                    "permission_denied",
                    {"path": str(base)},
                ) from None
            except OSError as e:
                raise PathResolutionError(
                    f"Cannot list directory {base}: {e}",
                    "not_found",
                    {"path": str(base)},
                ) from None

        if sort == "mtime_desc":
            entries.sort(key=lambda e: (-_entry_mtime(e), e["relativePath"].lower(), e["path"]))
        elif sort == "mtime":
            entries.sort(key=lambda e: (_entry_mtime(e), e["relativePath"].lower(), e["path"]))
        elif sort == "name":
            entries.sort(key=lambda e: (e["name"].lower(), e["relativePath"].lower(), e["path"]))
        elif sort == "path":
            entries.sort(key=lambda e: (e["relativePath"].lower(), e["path"]))
        elif sort == "duration":
            entries.sort(
                key=lambda e: (
                    float((e.get("metadata") or {}).get("durationSec") or 0.0),
                    e["relativePath"].lower(),
                )
            )

        total = len(entries)
        limited = entries[: int(limit)]
        return {
            "ok": True,
            "scope": scope_label,
            "roots": root_records,
            "count": len(limited),
            "totalMatches": total,
            "truncated": total > len(limited),
            "files": limited,
        }

    # ------------------------------------------------------------------
    # Arrangement/project audio references (via saved .bwproject)
    # ------------------------------------------------------------------
    def project_audio_references(
        self,
        *,
        pattern: str | None = None,
        limit: int = 200,
        include_metadata: bool = True,
    ) -> dict:
        if not (1 <= int(limit) <= 1000):
            raise PathResolutionError("limit must be between 1 and 1000", "bad_request")
        b = self._binding_for_paths()
        if b is None or b.binding != "file" or b.path is None or b.project_dir is None:
            binding_name = b.binding if b else "unknown"
            raise PathResolutionError(
                "A saved .bwproject file is required to list project audio references; "
                f"projectBinding is '{binding_name}'. Save the project in Bitwig first.",
                "precondition_failed",
                {"projectBinding": binding_name},
            )
        if not b.path.is_file():
            raise PathResolutionError(
                f"Project file not found on disk: {b.path}",
                "not_found",
                {"path": str(b.path)},
            )
        self._sync_registry(b)
        refs, missing = _bwproject_audio_reference_scan(b.path, b.project_dir)
        keys = _project_ref_keys(refs)
        pat = pattern.lower() if pattern else None
        rec_root = (b.project_dir / "recordings").resolve()
        smp_root = (b.project_dir / "samples").resolve()
        proj_root = b.project_dir.resolve()
        entries: list[dict] = []
        for p in refs:
            nm = p.name
            source = "external"
            rel_str: str | None = None
            if _is_within(p, rec_root):
                source = "recordings"
                try:
                    rel_str = str(p.relative_to(rec_root))
                except ValueError:
                    rel_str = nm
            elif _is_within(p, smp_root):
                source = "samples"
                try:
                    rel_str = str(p.relative_to(smp_root))
                except ValueError:
                    rel_str = nm
            elif _is_within(p, proj_root):
                source = "project"
                try:
                    rel_str = str(p.relative_to(proj_root))
                except ValueError:
                    rel_str = nm
            if pat is not None:
                if not (
                    fnmatch.fnmatch(nm.lower(), pat)
                    or (rel_str is not None and fnmatch.fnmatch(rel_str.lower(), pat))
                    or fnmatch.fnmatch(str(p).lower(), pat)
                ):
                    continue
            try:
                st = p.stat()
            except OSError:
                continue
            meta = None
            meta_err = None
            if include_metadata:
                meta, meta_err = _probe_audio(p)
            file_id = self._register_handle("proj", keys[str(p)], p, b)
            entry = {
                "fileId": file_id,
                "path": str(p),
                "relativePath": rel_str,
                "name": nm,
                "extension": p.suffix.lower(),
                "source": source,
                "sizeBytes": int(st.st_size),
                "modifiedAt": datetime.fromtimestamp(
                    st.st_mtime, tz=timezone.utc
                ).isoformat().replace("+00:00", "Z"),
                "metadata": meta,
            }
            if include_metadata and meta_err:
                entry["metadataError"] = meta_err
            entries.append(entry)

        entries.sort(key=lambda e: (e["source"], (e.get("relativePath") or e["name"]).lower()))
        total = len(entries)
        limited = entries[: int(limit)]
        warning = None
        if b.modified:
            warning = (
                "Project is modified (unsaved). Press Ctrl+S in Bitwig so newly added "
                "Arrangement clips are flushed to .bwproject, then re-run this tool if a "
                "reference is missing."
            )
        return {
            "ok": True,
            "project": {
                "name": b.name,
                "modified": b.modified,
                "projectBinding": b.binding,
                "path": str(b.path),
                "projectDir": str(b.project_dir),
            },
            "modified": b.modified,
            "warning": warning,
            "count": len(limited),
            "totalMatches": total,
            "truncated": total > len(limited),
            "missingCount": len(missing),
            "references": limited,
        }


_AUDIO_EXT_BYTES = rb"(?:wav|flac|aiff|aif|ogg|mp3|m4a)"
_BWPROJECT_ABS_AUDIO_RE = re.compile(
    rb"(?:[A-Za-z]:[\\/]|/)[^\x00-\x1f\x7f-\xff]{1,700}?\." + _AUDIO_EXT_BYTES,
    re.IGNORECASE,
)
_BWPROJECT_REL_AUDIO_RE = re.compile(
    rb"(?:recordings|samples|media|audio)[\\/][^\x00-\x1f\x7f-\xff]{0,700}?\."
    + _AUDIO_EXT_BYTES,
    re.IGNORECASE,
)


def _bwproject_audio_reference_scan(
    project_file: Path, project_dir: Path
) -> tuple[list[Path], list[str]]:
    """Extract existing audio file references from a saved .bwproject file."""
    try:
        data = project_file.read_bytes()
    except OSError as e:
        raise PathResolutionError(
            f"Cannot read project file {project_file}: {e}",
            "not_found",
            {"path": str(project_file)},
        ) from None
    raw_refs: list[str] = []
    seen_raw: set[str] = set()
    for regex in (_BWPROJECT_ABS_AUDIO_RE, _BWPROJECT_REL_AUDIO_RE):
        for match in regex.finditer(data):
            raw = match.group(0).decode("utf-8", "ignore").strip()
            if not raw or raw in seen_raw:
                continue
            seen_raw.add(raw)
            raw_refs.append(raw)

    refs: list[Path] = []
    missing: list[str] = []
    seen_paths: set[str] = set()
    proj_res = project_dir.resolve()
    for raw in raw_refs:
        normalized = raw.replace("\\", "/")
        lower = normalized.lower()
        is_relative = lower.startswith(
            ("recordings/", "samples/", "media/", "audio/")
        )
        try:
            if is_relative:
                p = (proj_res / normalized).resolve()
                if not _is_within(p, proj_res):
                    missing.append(raw)
                    continue
            else:
                p = Path(raw).expanduser()
                if not p.is_absolute():
                    missing.append(raw)
                    continue
                p = p.resolve()
        except (OSError, ValueError):
            missing.append(raw)
            continue
        if p.is_file():
            key = str(p)
            if key not in seen_paths:
                seen_paths.add(key)
                refs.append(p)
        elif is_relative:
            if lower.startswith("recordings/"):
                missing.append(raw)
        elif p.parent.exists() and p.parent != Path(p.anchor):
            missing.append(raw)
    return refs, missing


def _bwproject_audio_references(project_file: Path, project_dir: Path) -> list[Path]:
    refs, _ = _bwproject_audio_reference_scan(project_file, project_dir)
    return refs


def _project_ref_keys(paths: list[Path]) -> dict[str, str]:
    """Deterministic, cross-process fileId keys for project references."""
    names = Counter(p.name for p in paths)
    parent_names = Counter((p.parent.name, p.name) for p in paths)
    out: dict[str, str] = {}
    for p in paths:
        if names[p.name] == 1:
            key = p.name
        elif parent_names[(p.parent.name, p.name)] == 1:
            key = f"{p.parent.name}/{p.name}"
        else:
            suffix = hashlib.sha1(str(p).encode("utf-8")).hexdigest()[:8]
            key = f"{p.name}~{suffix}"
        out[str(p)] = key
    return out


def _entry_mtime(entry: dict) -> float:
    raw = entry.get("modifiedAt")
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def atomic_write_text(
    path: str | os.PathLike,
    text: str,
    *,
    overwrite: bool = False,
    encoding: str = "utf-8",
) -> Path:
    """Write text atomically (temp file in the same directory + os.replace)."""
    target = Path(path)
    if target.exists() and not overwrite:
        raise PathResolutionError(
            f"Output file already exists: {target}. Pass overwrite=true to replace it.",
            "file_exists",
            {"path": str(target)},
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(
    path: str | os.PathLike,
    data,
    *,
    overwrite: bool = False,
    indent: int = 2,
) -> Path:
    return atomic_write_text(
        path,
        json.dumps(data, indent=indent, default=str),
        overwrite=overwrite,
    )


# ---------------------------------------------------------------------------
# Module-level convenience wrappers (default resolver)
# ---------------------------------------------------------------------------


def project_info(base_url: str | None = None) -> dict:
    return PathResolver(base_url=base_url).project_info()


def resolve_audio_path(p: str | os.PathLike, *, base_url: str | None = None) -> Path:
    return PathResolver(base_url=base_url).resolve_audio_path(p)


def list_audio_files(*, base_url: str | None = None, **kwargs) -> dict:
    return PathResolver(base_url=base_url).list_audio_files(**kwargs)


def list_project_audio_references(
    *, base_url: str | None = None, **kwargs
) -> dict:
    return PathResolver(base_url=base_url).project_audio_references(**kwargs)
