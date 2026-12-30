"""Discover a compatible CLI, installing the official standalone runtime if needed."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import logging
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import tempfile
import time
import threading

import httpx

from ._process import RuntimeStartError

# Both the released CLI version floor and SDK protocol support are required.
# Each SDK release ships its own floor. Raise this value
# when that SDK release relies on newer CLI features. It is a compatibility
# requirement, not a download pin: installation always uses the latest stable CLI.
MIN_CLI_VERSION = "0.6.8"
SDK_PROTOCOL = "edgespeak-sdk-v2"
_LOG = logging.getLogger("edgespeak")
_lock_streams = set()
_stream_guard = threading.Lock()


def _release_inherited_locks():
    # Raw FileIO has no buffered-I/O mutex inherited from another thread.
    for stream in _lock_streams:
        stream.close()
    _lock_streams.clear()
    _stream_guard.release()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(before=_stream_guard.acquire,
                        after_in_parent=_stream_guard.release,
                        after_in_child=_release_inherited_locks)


@contextmanager
def _lock_file(path):
    with _stream_guard:
        stream = path.open("a+b", buffering=0)
        _lock_streams.add(stream)
    try:
        yield stream
    finally:
        with _stream_guard:
            _lock_streams.discard(stream)
            stream.close()


def _environment():
    # Neither discovery nor installation needs account/gateway credentials or
    # inherited runtime/download overrides. In particular, probe the sibling host.
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("EDGESPEAK_")}


def _candidates():
    home = Path.home()
    executable = "edgespeak-cli.exe" if os.name == "nt" else "edgespeak-cli"
    found = shutil.which(executable)
    paths = [Path(found)] if found else []
    # Only parse the exact launcher format emitted by the official Windows
    # installer, never execute arbitrary shell text from a .cmd file.
    if os.name == "nt":
        shim = shutil.which("edgespeak-cli.cmd")
        if shim:
            try:
                match = re.fullmatch(r'@echo off\s+"([^"\r\n]+)" %\*\s*', Path(shim).read_text(encoding="ascii"))
                if match and Path(match[1]).is_absolute():
                    paths.append(Path(match[1]))
            except (OSError, UnicodeError):
                pass
    try:
        generation = json.loads((home / ".edgespeak/sdk/current.json").read_text())["generation"]
        if isinstance(generation, str) and re.fullmatch(r"runtime-[a-zA-Z0-9_-]+", generation):
            paths.insert(0, home / ".edgespeak/sdk" / generation / "runtime/Resources" / executable)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    paths += [home / ".edgespeak/runtime/Resources" / executable,
              home / ".local/bin" / executable]
    if platform.system() == "Darwin":
        paths += [base / "EdgeSpeak.app/Contents/Resources/edgespeak-cli"
                  for base in (Path("/Applications"), home / "Applications")]
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        paths += [local / "EdgeSpeak/bin" / executable]
    return dict.fromkeys(path.resolve() for path in paths if path.is_file())


_VERSION = r"(\d+)\.(\d+)\.(\d+)(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"


def _version_key(version: str) -> tuple[int, ...]:
    match = re.fullmatch(_VERSION, version)
    return tuple(map(int, match.groups())) if match else ()


def compatible_version(version: str) -> bool:
    key = _version_key(version)
    return bool(key and key >= tuple(map(int, MIN_CLI_VERSION.split("."))))


def _cli_version(cli: Path, above: tuple[int, ...] = ()) -> str | None:
    """Return the CLI version when it meets the floor and speaks the SDK protocol.

    Versions not newer than ``above`` return None without the serve --help probe.
    """
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        version = subprocess.run([str(cli), "--version"], stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=10, env=_environment(), **options)
        match = re.fullmatch(rb"edgespeak(?:-cli)?\s+([^\s]+)\s*", version.stdout.strip())
        if version.returncode or not match:
            return None
        text = match[1].decode("ascii", errors="replace")
        if not compatible_version(text) or _version_key(text) <= above:
            return None
        help_result = subprocess.run([str(cli), "serve", "--help"], stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=10, env=_environment(), **options)
        supported = (help_result.returncode == 0
                     and re.search(rb"(?<![\w-])" + re.escape(SDK_PROTOCOL.encode()) + rb"(?![\w-])", help_result.stdout) is not None
                     and re.search(rb"(?<!\S)\[?--sdk(?:\]|\s|$)", help_result.stdout) is not None)
        return text if supported else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _compatible(cli: Path) -> bool:
    return _cli_version(cli) is not None


def _find():
    """Pick the highest compatible version; ties keep discovery preference order."""
    best, best_version, best_key = None, None, ()
    for cli in _candidates():
        version = _cli_version(cli, best_key)
        if version is not None and _version_key(version) > best_key:
            best, best_version, best_key = cli, version, _version_key(version)
    if best is not None:
        _LOG.debug("Selected EdgeSpeak CLI %s (version %s).", best, best_version)
    return best


def _apple_silicon() -> bool:
    """True on Apple Silicon hardware, including x86_64 Python under Rosetta."""
    try:
        # Absolute path: /usr/sbin is often missing from launchd/daemon PATHs.
        result = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=5, env=_environment())
        return result.returncode == 0 and result.stdout.strip() == b"1"
    except (OSError, subprocess.TimeoutExpired):
        return False


@contextmanager
def _installation_lock():
    # OS locks survive stale lock files and are released even if Python is killed.
    directory = Path.home() / ".edgespeak/sdk"
    directory.mkdir(parents=True, exist_ok=True)
    with _lock_file(directory / "install.lock") as stream:
        if stream.seek(0, 2) == 0:
            stream.write(b"\0")
        deadline = time.monotonic() + 1800
        previous = None
        while True:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                now = time.monotonic()
                if now >= deadline:
                    # Another process can legitimately spend over 30 minutes
                    # fetching the ZIP. Extend the wait only for active transfers.
                    try:
                        sizes = {p.name: p.stat().st_size for p in
                                 (directory / "downloads/windows-x86_64").glob("*.zip*")}
                    except OSError:
                        sizes = {}
                    if not sizes or sizes == previous:
                        raise RuntimeStartError("Timed out waiting for CLI installation.") from None
                    previous = sizes
                    deadline = now + 1800
                time.sleep(.1)
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _matches(path: Path, digest: str) -> bool:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest() == digest


def _download_verified(http: httpx.Client, url: str, dest: Path, digest: str) -> bool:
    """Keep partial bytes across process restarts. Only return true after verification."""
    if dest.exists() and _matches(dest, digest):
        return True
    failures = high_water = 0
    while failures < 4:
        offset = dest.stat().st_size if dest.exists() else 0
        high_water = max(high_water, offset)
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        failures += 1
        try:
            with http.stream("GET", url, headers=headers) as response:
                if response.status_code == 404:
                    return False
                if response.status_code == 416 and offset:
                    dest.unlink()
                    continue
                if response.status_code == 429 or response.status_code >= 500:
                    time.sleep(2 ** (failures - 1))
                    continue
                response.raise_for_status()
                append = response.status_code == 206
                total = end = None
                if append:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or int(match[1]) != offset or not offset or not offset <= int(match[2]) < int(match[3]):
                        raise RuntimeStartError("Invalid Windows CLI download range.")
                    end, total = int(match[2]) + 1, int(match[3])
                elif response.status_code != 200:
                    raise RuntimeStartError("Unexpected Windows CLI download response.")
                with dest.open("ab" if append else "wb") as target:
                    for block in response.iter_bytes():
                        target.write(block)
                size = dest.stat().st_size
                if end is not None and size != end:
                    raise RuntimeStartError("Incomplete Windows CLI range.")
                if total is not None and size < total:
                    if size > high_water:
                        failures = 0
                    continue
        except httpx.TransportError:
            if dest.exists() and dest.stat().st_size > high_water:
                failures = 0
            time.sleep(2 ** max(0, failures - 1))
            continue
        if _matches(dest, digest):
            return True
        dest.unlink()
        if not append:
            raise RuntimeStartError("Windows CLI checksum mismatch.")
    raise RuntimeStartError("Windows CLI download interrupted. Retry to resume.")


def _windows_archive(http: httpx.Client, cache: Path) -> bool:
    """Stage the stable ZIP for the official installer under the installation lock."""
    name = "edgespeak-cli-mcp-windows-x86_64.zip"
    base = "https://download.edgespeak.com/cli/windows-x86_64/"
    checksum = http.get(base + name + ".sha256")
    if checksum.status_code == 404:
        return False
    checksum.raise_for_status()
    words = checksum.text.split()
    if not words or not re.fullmatch("[a-fA-F0-9]{64}", words[0]):
        raise RuntimeStartError("Invalid Windows CLI checksum.")
    digest = words[0].lower()
    archive = cache / "windows-x86_64" / name
    archive.parent.mkdir(parents=True, exist_ok=True)
    marker = archive.with_suffix(".zip.sha256")
    if marker.exists() and marker.read_bytes() != digest.encode():
        archive.unlink(missing_ok=True)
    marker.write_bytes(digest.encode())
    if _download_verified(http, base + name, archive, digest):
        return True

    # Follow the official installer's parts format; never use arbitrary manifest paths.
    manifest = http.get(base + name + ".parts")
    manifest.raise_for_status()
    parts = []
    for line in manifest.text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(re.escape(name) + r"\.part-[0-9]{3}\|([0-9]+)\|([0-9a-f]{64})", line)
        if not match:
            raise RuntimeStartError("Invalid Windows CLI parts manifest.")
        part = archive.parent / line.split("|")[0]
        if not _download_verified(http, base + part.name, part, match[2]) or part.stat().st_size != int(match[1]):
            raise RuntimeStartError("Invalid Windows CLI part.")
        parts.append(part)
    with archive.open("wb") as target:
        for part in parts:
            with part.open("rb") as source:
                shutil.copyfileobj(source, target)
    if not parts or not _matches(archive, digest):
        archive.unlink()
        raise RuntimeStartError("Windows CLI checksum mismatch.")
    for part in set(parts):
        part.unlink()
    return True


def _install():
    """Install the latest official stable CLI and verify this SDK's requirements.

    The official stable installer selects the latest platform release. Never pass
    MIN_CLI_VERSION as a target download version; it is only the acceptance floor.
    """
    system, machine = platform.system(), platform.machine().lower()
    # The official installer ships only macOS arm64. x86_64 Python under Rosetta
    # on Apple Silicon is accepted (the installer maps it to arm64); Intel Macs
    # are rejected here instead of failing inside the installer.
    if (system, machine) not in {("Darwin", "arm64"), ("Darwin", "x86_64"), ("Linux", "x86_64"),
                               ("Windows", "amd64"), ("Windows", "x86_64")}:
        raise RuntimeStartError("Automatic CLI installation is unavailable on this platform.")
    if (system, machine) == ("Darwin", "x86_64") and not _apple_silicon():
        raise RuntimeStartError("Automatic CLI installation on macOS requires Apple Silicon; Intel Macs are not supported.")
    windows = system == "Windows"
    shell = shutil.which("powershell.exe" if windows else "sh")
    if not shell:
        raise RuntimeStartError("The system shell required by the CLI installer is unavailable.")
    suffix = ".ps1" if windows else ".sh"
    _LOG.warning("Installing a compatible EdgeSpeak CLI (requires >= %s and %s).",
                 MIN_CLI_VERSION, SDK_PROTOCOL)
    root = Path.home() / ".edgespeak/sdk"
    root.mkdir(parents=True, exist_ok=True)
    # Never replace a running runtime. Each attempt has its own directory/lock;
    # failed or interrupted attempts cannot block a later generation.
    directory = Path(tempfile.mkdtemp(prefix="runtime-", dir=root))
    script = directory / ("install" + suffix)
    try:
        with httpx.Client(timeout=60, follow_redirects=False) as http:
            response = http.get("https://edgespeak.com/install" + suffix)
            response.raise_for_status()
            if (not response.content or len(response.content) > 1024 * 1024
                    or b"EDGESPEAK_SDK_INSTALL_V1" not in response.content):
                raise RuntimeStartError("The official installer does not yet support SDK-managed installation. A matching installer release is required.")
            # Windows PowerShell 5.1 reads -File as ANSI unless UTF-8 has a BOM.
            # Keep the public irm | iex installer unchanged; encode only this copy.
            content = response.content
            if windows and not content.startswith(b"\xef\xbb\xbf"):
                content = b"\xef\xbb\xbf" + content
            script.write_bytes(content)
            # HTTPX limits idle reads. A progressing ZIP transfer may take longer
            # than the separate bounded extraction and runtime preflight below.
            cache = root / "downloads"
            staged = windows and _windows_archive(http, cache)
    except httpx.HTTPError:
        raise RuntimeStartError("Cannot download the official CLI installer. Check your network and retry.") from None
    env = _environment()
    if staged:
        env["EDGESPEAK_DOWNLOAD_BASE"] = str(cache)
    env["EDGESPEAK_DATA_DIR"] = str(directory / "data")
    env["EDGESPEAK_RUNTIME_DIR"] = str(directory / "runtime")
    env["EDGESPEAK_INSTALL_DIR"] = str(directory / "bin")
    env["EDGESPEAK_INSTALL_CONTEXT"] = "sdk"
    env["EDGESPEAK_LEGACY_INSTALL_PATH"] = str(directory / "unused-legacy-entry")
    command = ([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)]
               if windows else [shell, str(script)])
    options = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
               if windows else {"start_new_session": True})
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, env=env, **options)
    try:
        code = process.wait(timeout=1200)
    except BaseException:
        # Bounded cleanup, with no Popen context manager (its exit waits forever).
        try:
            if windows:
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            else:
                os.killpg(process.pid, signal.SIGKILL)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise
    if code:
        raise RuntimeStartError("Official CLI installation failed. Check network, disk space and installation permissions, then retry.")
    cli = directory / "runtime/Resources" / ("edgespeak-cli.exe" if windows else "edgespeak-cli")
    if not _compatible(cli):
        raise RuntimeStartError(f"The available CLI does not meet SDK requirements: CLI >= {MIN_CLI_VERSION} with {SDK_PROTOCOL}. A compatible official CLI release is required.")
    # Publish only after validation. Existing generations remain valid for live
    # clients and other SDK versions; never delete them during an update.
    pointer = directory / "current.json"
    pointer.write_text(json.dumps({"generation": directory.name}))
    os.replace(pointer, root / "current.json")
    return cli


def ensure_cli(cli_path: str | os.PathLike[str] | None = None) -> Path:
    """Reuse compatible installations without network access; bootstrap once otherwise.

    An explicit cli_path is verified alone: no discovery or installation fallback.
    """
    if cli_path is not None:
        # Resolve first: a bare relative name such as "./edgespeak-cli" would otherwise
        # become "edgespeak-cli" and be probed via PATH instead of the named file.
        cli = Path(cli_path).expanduser().resolve()
        if not cli.is_file() or _cli_version(cli) is None:
            raise RuntimeStartError(f"The cli_path CLI does not meet SDK requirements: an executable CLI >= {MIN_CLI_VERSION} with {SDK_PROTOCOL}.")
        return cli
    cli = _find()
    if cli:
        return cli
    try:
        with _installation_lock():
            cli = _find()  # Another Python process may have just finished installing.
            return cli if cli else _install()
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeStartError("CLI installation could not finish. Check network and local installation permissions, then retry.") from None
