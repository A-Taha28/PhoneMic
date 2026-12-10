"""Self-updater for PhoneMic Termux CLI (`phonemic update`).

Checks GitHub Releases (or local git clone) and updates the Termux CLI
installation cleanly using Python standard library modules only, while
preserving user configuration in ~/.config/phonemic-termux/config.json.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import APP_NAME, CMD_NAME, GITHUB_REPO, GITHUB_URL, RELEASE_ASSET_NAME, VERSION

_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_GITHUB_SLUG_RE = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_MANAGED_FILES = ("phonemic", "phonemic_termux.py", "setup_termux.sh", "README.md")
_EXECUTABLE_FILES = ("phonemic", "phonemic_termux.py", "setup_termux.sh")
_ALLOWED_DOWNLOAD_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})
_MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
_STDLIB_URLOPEN = urllib.request.urlopen


def _validate_download_url(url: str) -> str:
    parsed = urllib.parse.urlsplit((url or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or host not in _ALLOWED_DOWNLOAD_HOSTS:
        raise UpdateError(
            f"Refusing update download from untrusted host/scheme: {host or url!r}"
        )
    return url


class _ValidatedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_download_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UpdateError(RuntimeError):
    """Raised when checking for or applying a self-update fails."""


@dataclass
class ReleaseInfo:
    tag_name: str
    version: str
    name: str
    html_url: str
    asset_name: str
    download_url: str
    published_at: str = ""
    notes: str = ""


@dataclass
class UpdateCheckResult:
    repo: str
    current_version: str
    latest_version: str
    update_available: bool
    install_dir: str
    install_mode: str  # "release" or "git"
    git_root: str = ""
    release: ReleaseInfo | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class UpdateApplyResult:
    updated: bool
    method: str  # "release", "git", or "none"
    previous_version: str
    new_version: str
    install_dir: str
    repo: str
    detail: str
    release_url: str = ""


def parse_version(raw: str) -> tuple[tuple[int, ...], int, str]:
    """Parse tag/version string into comparable (nums, stability, prerelease)."""
    cleaned = (raw or "").strip()
    m = _SEMVER_RE.match(cleaned)
    if not m:
        nums = tuple(int(p) for p in re.findall(r"\d+", cleaned))
        if not nums:
            raise ValueError(f"Unrecognized version format: {raw!r}")
        return nums, 1, ""
    nums = tuple(int(p) for p in m.group(1).split("."))
    pre = m.group(2) or ""
    # Final releases (pre == "") sort higher than pre-releases (stability=0)
    stability = 0 if pre else 1
    return nums, stability, pre.lower()


def normalize_version_str(raw: str) -> str:
    txt = (raw or "").strip()
    if txt.lower().startswith("v"):
        txt = txt[1:].strip()
    return txt


def is_newer_version(candidate: str, current: str) -> bool:
    """Return True if candidate version is strictly newer than current version."""
    c_nums, c_stab, c_pre = parse_version(candidate)
    cur_nums, cur_stab, cur_pre = parse_version(current)
    max_len = max(len(c_nums), len(cur_nums))
    c_pad = c_nums + (0,) * (max_len - len(c_nums))
    cur_pad = cur_nums + (0,) * (max_len - len(cur_nums))
    if c_pad != cur_pad:
        return c_pad > cur_pad
    if c_stab != cur_stab:
        return c_stab > cur_stab
    if c_stab == 0 and cur_stab == 0:
        return c_pre > cur_pre
    return False


def detect_install_root() -> Path:
    """Return the root folder containing `phonemic` and `phonemic_tx/`."""
    return Path(__file__).resolve().parent.parent


def detect_git_repo_root(install_dir: Path | None = None) -> Path | None:
    """Return git repo root if installed inside a git clone and `git` is available."""
    if not shutil.which("git"):
        return None
    root = Path(install_dir or detect_install_root()).resolve()
    for candidate in (root, root.parent):
        if (candidate / ".git").exists():
            return candidate
    return None


def infer_repo_slug(default_repo: str = GITHUB_REPO, git_root: Path | None = None) -> str:
    """Infer owner/repo from git origin remote when available, falling back to GITHUB_REPO."""
    if git_root is not None and shutil.which("git"):
        try:
            proc = subprocess.run(
                ["git", "-C", str(git_root), "remote", "get-url", "origin"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                m = _GITHUB_SLUG_RE.search(proc.stdout.strip())
                if m:
                    return m.group(1)
        except Exception:  # noqa: BLE001
            pass
    return default_repo


def normalize_repo_slug(repo: str | None) -> str:
    raw = (repo or GITHUB_REPO).strip()
    m = _GITHUB_SLUG_RE.search(raw)
    if m:
        return m.group(1)
    if "/" not in raw:
        raise ValueError(f"Expected GitHub repo as 'owner/repo' or URL, got {repo!r}")
    return raw.strip("/")


def fetch_latest_release(repo: str = GITHUB_REPO, timeout: float = 12.0) -> ReleaseInfo:
    """Fetch latest release metadata from GitHub Releases API."""
    slug = normalize_repo_slug(repo)
    url = f"https://api.github.com/repos/{slug}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"PhoneMic-Termux-CLI/{VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError(
                f"No GitHub release is published yet at https://github.com/{slug}/releases.\n"
                f"Tip: If you cloned the repo with git, update via `{CMD_NAME} update --method git`."
            ) from exc
        if exc.code in (403, 429):
            raise UpdateError(
                "GitHub API rate limit reached while checking updates. Please retry shortly or update with `git pull`."
            ) from exc
        raise UpdateError(f"GitHub API returned HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise UpdateError(f"Network error contacting GitHub ({exc.reason}). Check your internet connection.") from exc
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"Failed to read GitHub release metadata: {exc}") from exc

    tag_name = str(payload.get("tag_name") or "").strip()
    if not tag_name:
        raise UpdateError("GitHub latest release response did not include a tag_name.")

    assets = payload.get("assets") or []
    chosen_asset = None
    for asset in assets:
        if str(asset.get("name") or "") == RELEASE_ASSET_NAME:
            chosen_asset = asset
            break
    if chosen_asset is None:
        for asset in assets:
            nm = str(asset.get("name") or "").lower()
            if "termux" in nm and nm.endswith((".tar.gz", ".tgz")):
                chosen_asset = asset
                break

    if chosen_asset and chosen_asset.get("browser_download_url"):
        asset_name = str(chosen_asset.get("name") or RELEASE_ASSET_NAME)
        download_url = str(chosen_asset["browser_download_url"])
    else:
        asset_name = RELEASE_ASSET_NAME
        download_url = f"https://github.com/{slug}/releases/latest/download/{RELEASE_ASSET_NAME}"

    html_url = str(payload.get("html_url") or f"https://github.com/{slug}/releases/tag/{tag_name}")
    return ReleaseInfo(
        tag_name=tag_name,
        version=normalize_version_str(tag_name),
        name=str(payload.get("name") or tag_name).strip(),
        html_url=html_url,
        asset_name=asset_name,
        download_url=download_url,
        published_at=str(payload.get("published_at") or ""),
        notes=str(payload.get("body") or "").strip(),
    )


def check_for_updates(
    repo: str | None = None,
    install_dir: Path | None = None,
    method: str = "auto",
    timeout: float = 12.0,
) -> UpdateCheckResult:
    """Inspect install layout and query GitHub for an available update."""
    root = Path(install_dir or detect_install_root()).resolve()
    git_root = detect_git_repo_root(root)
    slug = normalize_repo_slug(repo) if repo else infer_repo_slug(GITHUB_REPO, git_root)

    if method == "git" and git_root is None:
        raise UpdateError("`--method git` requested, but no `.git` repository or `git` command was found.")

    use_git_mode = (method == "git") or (method == "auto" and git_root is not None)
    install_mode = "git" if use_git_mode else "release"

    notes: list[str] = []
    release: ReleaseInfo | None = None
    try:
        release = fetch_latest_release(repo=slug, timeout=timeout)
    except UpdateError as exc:
        if install_mode == "git":
            notes.append(f"GitHub release check unavailable ({exc}); git pull can still update from origin.")
        else:
            raise

    latest_ver = release.version if release is not None else VERSION
    update_avail = is_newer_version(latest_ver, VERSION) if release is not None else False
    return UpdateCheckResult(
        repo=slug,
        current_version=VERSION,
        latest_version=latest_ver,
        update_available=update_avail,
        install_dir=str(root),
        install_mode=install_mode,
        git_root=str(git_root) if git_root is not None else "",
        release=release,
        notes=notes,
    )


def _safe_extract_tar_gz(archive_path: Path, dest_dir: Path):
    """Extract a .tar.gz archive safely after blocking traversal and external links."""
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:gz") as tf:
        members = tf.getmembers()
        for member in members:
            member_path = Path(member.name)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise UpdateError(f"Unsafe archive entry path blocked: {member.name!r}")
            target = (dest_resolved / member_path).resolve()
            if target != dest_resolved and dest_resolved not in target.parents:
                raise UpdateError(f"Archive entry escapes target directory: {member.name!r}")
            if member.issym() or member.islnk():
                raise UpdateError(f"Unexpected link entry blocked in release archive: {member.name!r}")
        filter_err = getattr(tarfile, "FilterError", tarfile.TarError)
        try:
            try:
                tf.extractall(dest_resolved, members=members, filter="data")
            except TypeError:
                tf.extractall(dest_resolved, members=members)
        except filter_err as exc:
            raise UpdateError(f"Archive entry blocked by tar extraction filter: {exc}") from exc


def _find_extracted_bundle_root(extract_dir: Path) -> Path:
    """Locate extracted directory containing `phonemic` and `phonemic_tx/__init__.py`."""
    candidates = [extract_dir, *[p for p in extract_dir.iterdir() if p.is_dir()]]
    for cand in candidates:
        if (cand / "phonemic").is_file() and (cand / "phonemic_tx" / "__init__.py").is_file():
            return cand
    raise UpdateError(
        f"Downloaded archive does not match expected {APP_NAME} structure (`phonemic` + `phonemic_tx/`)."
    )


def _refresh_prefix_wrappers(install_dir: Path, prefix_dir: Path | None = None):
    """Ensure `$PREFIX/bin/phonemic` and `phonemic-termux` point cleanly at install_dir."""
    prefix = Path(prefix_dir or os.environ.get("PREFIX", "/data/data/com.termux/files/usr"))
    bin_dir = prefix / "bin"
    if not bin_dir.is_dir() or not os.access(bin_dir, os.W_OK):
        return
    launcher = install_dir / "phonemic"
    for alias in ("phonemic", "phonemic-termux"):
        wrapper = bin_dir / alias
        content = f"#!/usr/bin/env sh\nexec python3 \"{launcher}\" \"$@\"\n"
        tmp = bin_dir / f".{alias}.tmp"
        tmp.write_text(content, encoding="utf-8")
        os.chmod(tmp, 0o755)
        os.replace(tmp, wrapper)


def _read_installed_version(install_dir: Path, fallback: str) -> str:
    init_file = install_dir / "phonemic_tx" / "__init__.py"
    try:
        txt = init_file.read_text(encoding="utf-8")
        m = re.search(r'^VERSION\s*=\s*"([^"]+)"', txt, re.M)
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    return fallback


def apply_tarball_update(
    install_dir: Path,
    download_url: str,
    timeout: float = 45.0,
    prefix_dir: Path | None = None,
    max_bytes: int = _MAX_DOWNLOAD_BYTES,
) -> str:
    """Download release tarball and update `phonemic` + `phonemic_tx/` in place."""
    _validate_download_url(download_url)
    install_dir = Path(install_dir).resolve()
    with tempfile.TemporaryDirectory(prefix="phonemic_update_") as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / RELEASE_ASSET_NAME
        extract_dir = tmp_path / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)

        req = urllib.request.Request(
            download_url,
            headers={"User-Agent": f"PhoneMic-Termux-CLI/{VERSION}"},
        )
        try:
            if urllib.request.urlopen is not _STDLIB_URLOPEN:
                cm = urllib.request.urlopen(req, timeout=timeout)
            else:
                opener = urllib.request.build_opener(_ValidatedRedirectHandler())
                cm = opener.open(req, timeout=timeout)
            with cm as resp, open(archive_path, "wb") as out:
                if hasattr(resp, "geturl") and resp.geturl():
                    _validate_download_url(resp.geturl())
                hdrs = getattr(resp, "headers", None)
                if hdrs is not None:
                    cl_raw = hdrs.get("Content-Length") if hasattr(hdrs, "get") else None
                    if cl_raw is not None:
                        try:
                            if int(cl_raw) > max_bytes:
                                raise UpdateError(f"Update archive exceeds maximum allowed size ({max_bytes} bytes).")
                        except ValueError:
                            pass
                total = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise UpdateError(f"Update archive exceeds maximum allowed size ({max_bytes} bytes).")
                    out.write(chunk)
        except UpdateError:
            raise
        except urllib.error.HTTPError as exc:
            raise UpdateError(f"Failed to download update archive (HTTP {exc.code}: {exc.reason}).") from exc
        except urllib.error.URLError as exc:
            raise UpdateError(f"Network error downloading update archive: {exc.reason}") from exc
        except Exception as exc:  # noqa: BLE001
            raise UpdateError(f"Could not download update archive: {exc}") from exc

        try:
            _safe_extract_tar_gz(archive_path, extract_dir)
        except tarfile.TarError as exc:
            raise UpdateError(f"Downloaded update archive is invalid or corrupt: {exc}") from exc

        src_root = _find_extracted_bundle_root(extract_dir)
        stage_pkg = tmp_path / "phonemic_tx_new"
        shutil.copytree(
            src_root / "phonemic_tx",
            stage_pkg,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

        # Stage old package directory for rollback in case replacing files fails
        pkg_dest = install_dir / "phonemic_tx"
        pkg_backup = tmp_path / "phonemic_tx_backup"
        try:
            if pkg_dest.exists():
                shutil.move(str(pkg_dest), str(pkg_backup))
            shutil.move(str(stage_pkg), str(pkg_dest))
            for fname in _MANAGED_FILES:
                src_f = src_root / fname
                if src_f.is_file():
                    dst_f = install_dir / fname
                    tmp_f = install_dir / f".{fname}.update_tmp"
                    shutil.copy2(src_f, tmp_f)
                    os.replace(tmp_f, dst_f)
                    if fname in _EXECUTABLE_FILES:
                        os.chmod(dst_f, 0o755)
        except Exception as exc:  # noqa: BLE001
            if pkg_backup.exists():
                if pkg_dest.exists():
                    shutil.rmtree(pkg_dest, ignore_errors=True)
                shutil.move(str(pkg_backup), str(pkg_dest))
            raise UpdateError(f"Failed while installing updated files: {exc}") from exc

        _refresh_prefix_wrappers(install_dir, prefix_dir=prefix_dir)
        return _read_installed_version(install_dir, VERSION)


def apply_git_update(
    git_root: Path,
    install_dir: Path,
    force: bool = False,
    prefix_dir: Path | None = None,
) -> tuple[bool, str, str]:
    """Update a git-cloned Termux CLI installation via `git pull --ff-only`.

    Returns `(updated, new_version, summary_detail)`.
    """
    git_root = Path(git_root).resolve()
    install_dir = Path(install_dir).resolve()

    if not force:
        status_proc = subprocess.run(
            ["git", "-C", str(git_root), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if status_proc.returncode == 0 and status_proc.stdout.strip():
            raise UpdateError(
                "Local uncommitted changes detected in git checkout.\n"
                "Commit/stash them first, run with `--force` if intentional, or use `--method release`."
            )

    head_before = subprocess.run(
        ["git", "-C", str(git_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        timeout=10.0,
        check=False,
    ).stdout.strip()

    pull_proc = subprocess.run(
        ["git", "-C", str(git_root), "pull", "--ff-only"],
        capture_output=True,
        text=True,
        timeout=30.0,
        check=False,
    )
    if pull_proc.returncode != 0:
        err_msg = (pull_proc.stderr or pull_proc.stdout or "git pull failed").strip()
        raise UpdateError(
            f"Git fast-forward update failed: {err_msg}\n"
            f"Tip: Download the prebuilt release directly with `{CMD_NAME} update --method release`."
        )

    head_after = subprocess.run(
        ["git", "-C", str(git_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        timeout=10.0,
        check=False,
    ).stdout.strip()

    for fname in _EXECUTABLE_FILES:
        target = install_dir / fname
        if target.is_file():
            os.chmod(target, 0o755)
    _refresh_prefix_wrappers(install_dir, prefix_dir=prefix_dir)

    new_ver = _read_installed_version(install_dir, VERSION)
    changed = bool(head_after and head_after != head_before)
    detail = (pull_proc.stdout or "").strip() or ("Already up to date." if not changed else f"Updated to {new_ver}")
    return changed, new_ver, detail


def perform_update(
    check_only: bool = False,
    auto_yes: bool = False,
    force: bool = False,
    repo: str | None = None,
    method: str = "auto",
    install_dir: Path | None = None,
    prefix_dir: Path | None = None,
    confirm_fn=None,
) -> tuple[UpdateCheckResult, UpdateApplyResult | None]:
    """Check GitHub (or git remote) and optionally install the update."""
    check = check_for_updates(repo=repo, install_dir=install_dir, method=method)
    root = Path(check.install_dir)

    if check_only:
        return check, None

    if check.install_mode == "git" and (force or check.update_available or check.release is None):
        if not auto_yes and confirm_fn is not None and not confirm_fn(check):
            return check, UpdateApplyResult(
                updated=False,
                method="none",
                previous_version=VERSION,
                new_version=VERSION,
                install_dir=str(root),
                repo=check.repo,
                detail="Update cancelled by user.",
                release_url=check.release.html_url if check.release else GITHUB_URL,
            )
        changed, new_ver, detail = apply_git_update(
            Path(check.git_root),
            root,
            force=force,
            prefix_dir=prefix_dir,
        )
        return check, UpdateApplyResult(
            updated=changed,
            method="git",
            previous_version=VERSION,
            new_version=new_ver,
            install_dir=str(root),
            repo=check.repo,
            detail=detail,
            release_url=check.release.html_url if check.release else f"https://github.com/{check.repo}",
        )

    if not check.update_available and not force:
        return check, UpdateApplyResult(
            updated=False,
            method="none",
            previous_version=VERSION,
            new_version=VERSION,
            install_dir=str(root),
            repo=check.repo,
            detail=f"{APP_NAME} is already up to date (v{VERSION}).",
            release_url=check.release.html_url if check.release else f"https://github.com/{check.repo}/releases",
        )

    if check.release is None:
        raise UpdateError(
            f"No GitHub release archive found at https://github.com/{check.repo}/releases."
        )

    if not auto_yes and confirm_fn is not None and not confirm_fn(check):
        return check, UpdateApplyResult(
            updated=False,
            method="none",
            previous_version=VERSION,
            new_version=VERSION,
            install_dir=str(root),
            repo=check.repo,
            detail="Update cancelled by user.",
            release_url=check.release.html_url,
        )

    installed_ver = apply_tarball_update(
        root,
        check.release.download_url,
        prefix_dir=prefix_dir,
    )
    return check, UpdateApplyResult(
        updated=True,
        method="release",
        previous_version=VERSION,
        new_version=installed_ver,
        install_dir=str(root),
        repo=check.repo,
        detail=f"Updated {CMD_NAME} from v{VERSION} to v{installed_ver}. Saved config preserved.",
        release_url=check.release.html_url,
    )
