"""Central, dry-run-aware boundary for application filesystem mutations."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


@dataclass(frozen=True)
class FilesystemOperation:
    """One planned or completed filesystem mutation."""

    action: str
    source: Optional[Path]
    destination: Optional[Path]
    stateKind: str


class FilesystemOperations:
    """Validate, plan, and execute filesystem mutations consistently."""

    def __init__(
        self,
        *,
        dryRun: bool = True,
        quarantineRoot: Optional[Path] = None,
    ) -> None:
        self.dryRun = dryRun
        self.quarantineRoot = quarantineRoot
        self.operations: list[FilesystemOperation] = []
        # Quarantine names already planned in this run, so a dry run does not
        # plan two items into the same not-yet-existing path.
        self._quarantineReserved: set[Path] = set()

    def _record(
        self,
        action: str,
        source: Optional[Path] = None,
        destination: Optional[Path] = None,
        stateKind: str = "media",
    ) -> None:
        """Append an operation to the auditable in-memory plan."""
        self.operations.append(
            FilesystemOperation(action, source, destination, stateKind)
        )

    def createDirectory(self, path: Path, *, stateKind: str = "media") -> Path:
        """Plan or create *path* and its missing parents."""
        path = Path(path)
        self._record("create-directory", destination=path, stateKind=stateKind)
        if not self.dryRun:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def writeText(
        self,
        path: Path,
        content: str,
        *,
        encoding: str = "utf-8",
        stateKind: str = "application-state",
    ) -> Path:
        """Plan or atomically write text to *path*."""
        return self._atomicWrite(
            Path(path), content.encode(encoding), stateKind=stateKind
        )

    def writeBytes(
        self,
        path: Path,
        content: bytes,
        *,
        stateKind: str = "media",
    ) -> Path:
        """Plan or atomically write bytes to *path*."""
        return self._atomicWrite(Path(path), content, stateKind=stateKind)

    def _atomicWrite(self, path: Path, content: bytes, *, stateKind: str) -> Path:
        """Write bytes through a sibling temporary file and atomic replace."""
        self._record("write", destination=path, stateKind=stateKind)
        if self.dryRun:
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._temporaryPath(path)
        try:
            with temporary.open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return path

    def copyFile(
        self,
        source: Path,
        destination: Path,
        *,
        preserveMetadata: bool = True,
        exclusivePublish: bool = False,
        stateKind: str = "media",
        progressCallback: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        """Copy through a verified temporary; exclusive publication requires hard links."""
        source = Path(source)
        destination = Path(destination)
        self._validateTransfer(source, destination)
        self._record("copy", source, destination, stateKind)
        if self.dryRun:
            return destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._temporaryPath(destination)
        try:
            self._copyFileContents(
                source,
                temporary,
                preserveMetadata=preserveMetadata,
                progressCallback=progressCallback,
            )
            self._verifyFiles(source, temporary)
            # A hard-link publish is atomic and refuses a destination created
            # after validation; rename() could silently overwrite that file.
            if exclusivePublish:
                os.link(temporary, destination)
                temporary.unlink()
            else:
                temporary.rename(destination)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return destination

    def _copyFileContents(
        self,
        source: Path,
        destination: Path,
        *,
        preserveMetadata: bool,
        progressCallback: Optional[Callable[[int, int], None]],
    ) -> None:
        """Stream one file to *destination* while optionally reporting bytes."""
        totalBytes = source.stat().st_size
        copiedBytes = 0
        with (
            source.open("rb") as sourceStream,
            destination.open("xb") as destinationStream,
        ):
            while True:
                chunk = sourceStream.read(1024 * 1024)
                if not chunk:
                    break
                destinationStream.write(chunk)
                copiedBytes += len(chunk)
                if progressCallback is not None:
                    progressCallback(copiedBytes, totalBytes)
            destinationStream.flush()
            os.fsync(destinationStream.fileno())
        if preserveMetadata:
            shutil.copystat(source, destination)
        if progressCallback is not None and copiedBytes == 0:
            progressCallback(0, totalBytes)

    def setModificationTime(self, path: Path, nanoseconds: int) -> None:
        """Set only mtime; Linux UTIME_OMIT leaves atime untouched.

        Inode ctime is maintained by the kernel and cannot be preserved across
        writes. Do not attempt to set it or round-trip atime through os.utime.
        """
        path = Path(path)
        self._record("set-mtime", destination=path, stateKind="camera-correction")
        if self.dryRun:
            return

        class Timespec(ctypes.Structure):
            _fields_ = [("seconds", ctypes.c_long), ("nanoseconds", ctypes.c_long)]

        seconds, remainder = divmod(nanoseconds, 1_000_000_000)
        times = (Timespec * 2)(Timespec(0, (1 << 30) - 2), Timespec(seconds, remainder))
        library = ctypes.CDLL(None, use_errno=True)
        function = library.utimensat
        function.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.POINTER(Timespec),
            ctypes.c_int,
        ]
        function.restype = ctypes.c_int
        if function(-100, os.fsencode(path), times, 0x100) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(path))
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        if path.stat().st_mtime_ns != nanoseconds:
            raise ValueError(
                f"filesystem cannot preserve requested mtime precision: {path}"
            )

    def publishVerifiedCopy(
        self,
        source: Path,
        destination: Path,
        *,
        correctedDigest: str,
        originalDigest: str,
        backup: Path,
        correctedMtimeNs: int,
    ) -> None:
        """Publish a verified correction, retaining any original destination.

        Exclusive hard-link publication cannot overwrite a concurrent arrival.
        A pre-existing original is linked to a journalled recovery path before
        vacating its name, including when source and final archive names match.
        """
        source, destination, backup = Path(source), Path(destination), Path(backup)
        self._record("publish", source, destination, "camera-correction")
        if self.dryRun:
            return

        def digest(path: Path) -> str:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"non-regular correction file: {path}")
            with path.open("rb") as stream:
                value = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    value.update(chunk)
                return value.hexdigest()

        if digest(source) != correctedDigest:
            raise ValueError("corrected copy changed before publication")
        if destination.exists():
            observed = digest(destination)
            if (
                observed == correctedDigest
                and destination.stat().st_mtime_ns == correctedMtimeNs
            ):
                return
            if observed != originalDigest:
                raise ValueError("destination changed before correction publication")
            if backup.exists():
                if digest(backup) != originalDigest:
                    raise ValueError("original recovery copy has changed")
            else:
                os.link(destination, backup)
            if (
                digest(destination) != originalDigest
                or digest(backup) != originalDigest
            ):
                raise ValueError("original changed while preserving recovery copy")
            # Persist the recovery link before vacating an original pathname.
            descriptor = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            self.removeFile(destination, stateKind="camera-correction-publication")
        os.link(source, destination)
        descriptor = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def move(
        self,
        source: Path,
        destination: Path,
        *,
        stateKind: str = "media",
        progressCallback: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        """Plan or safely move a file or directory without overwriting."""
        source = Path(source)
        destination = Path(destination)
        self._validateTransfer(source, destination)
        self._record("move", source, destination, stateKind)
        if self.dryRun:
            return destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            source.rename(destination)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            self._crossFilesystemMove(
                source,
                destination,
                progressCallback=progressCallback,
            )
        else:
            if progressCallback is not None and destination.is_file():
                totalBytes = destination.stat().st_size
                progressCallback(totalBytes, totalBytes)
        return destination

    def rename(
        self,
        source: Path,
        destination: Path,
        *,
        stateKind: str = "media",
    ) -> Path:
        """Alias a validated move as an explicit rename operation."""
        before = len(self.operations)
        result = self.move(source, destination, stateKind=stateKind)
        self.operations[before] = FilesystemOperation(
            "rename", Path(source), Path(destination), stateKind
        )
        return result

    def quarantine(self, path: Path, *, sourceRoot: Optional[Path] = None) -> Path:
        """Move a cleanup target into unique, source-filesystem quarantine."""
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(path)
        if sourceRoot is not None:
            owner = Path(sourceRoot).resolve()
            try:
                path.resolve().relative_to(owner)
            except ValueError as error:
                raise ValueError(
                    f"quarantine target is outside source root: {path}"
                ) from error
        root = self.quarantineRoot
        if root is None:
            owner = Path(sourceRoot) if sourceRoot is not None else path.parent
            root = owner / ".organiseMyVideo-quarantine"
        # Items sit directly in the quarantine folder; a name clash gets a
        # numbered name rather than a dated subfolder.
        destination = self._uniquePath(root / path.name)
        self._quarantineReserved.add(destination)
        before = len(self.operations)
        result = self.move(path, destination, stateKind="quarantine")
        self.operations[before] = FilesystemOperation(
            "quarantine", path, destination, "quarantine"
        )
        return result

    def removeFile(self, path: Path, *, stateKind: str = "application-state") -> None:
        """Plan or remove one existing regular file."""
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        self._record("remove-file", source=path, stateKind=stateKind)
        if not self.dryRun:
            path.unlink()

    def removeEmptyDirectory(
        self, path: Path, *, stateKind: str = "application-state"
    ) -> None:
        """Plan or remove a directory only when it is empty."""
        path = Path(path)
        self._record("remove-empty-directory", source=path, stateKind=stateKind)
        if not self.dryRun:
            path.rmdir()

    def _crossFilesystemMove(
        self,
        source: Path,
        destination: Path,
        *,
        progressCallback: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        """Copy, verify, finalize, then remove a cross-filesystem source."""
        temporary = self._temporaryPath(destination)
        try:
            if source.is_dir():
                shutil.copytree(source, temporary)
                self._verifyTrees(source, temporary)
                temporary.rename(destination)
                shutil.rmtree(source)
            else:
                totalBytes = source.stat().st_size
                copiedBytes = 0
                with (
                    source.open("rb") as sourceStream,
                    temporary.open("wb") as destStream,
                ):
                    for chunk in iter(lambda: sourceStream.read(1024 * 1024), b""):
                        destStream.write(chunk)
                        copiedBytes += len(chunk)
                        if progressCallback is not None:
                            progressCallback(copiedBytes, totalBytes)
                shutil.copystat(source, temporary)
                self._verifyFiles(source, temporary)
                temporary.rename(destination)
                source.unlink()
        except Exception:
            if temporary.is_dir():
                shutil.rmtree(temporary, ignore_errors=True)
            else:
                temporary.unlink(missing_ok=True)
            raise

    def _validateTransfer(self, source: Path, destination: Path) -> None:
        """Reject missing sources, identical paths, and destination collisions."""
        if not source.exists():
            raise FileNotFoundError(source)
        if source.absolute() == destination.absolute():
            raise ValueError(f"source and destination are identical: {source}")
        if destination.exists():
            raise FileExistsError(destination)

    def _temporaryPath(self, destination: Path) -> Path:
        """Return a unique sibling temporary path for atomic finalization."""
        descriptor, rawPath = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
        )
        os.close(descriptor)
        temporary = Path(rawPath)
        temporary.unlink()
        return temporary

    def _uniquePath(self, path: Path) -> Path:
        """Return *path*, or ``name (N).ext`` when it is taken, keeping the extension."""

        def taken(candidate: Path) -> bool:
            return candidate.exists() or candidate in self._quarantineReserved

        if not taken(path):
            return path
        # A folder's dotted name is not an extension, so number the whole name.
        stem, suffix = (path.name, "") if path.is_dir() else (path.stem, path.suffix)
        for counter in range(2, 10_000):
            candidate = path.with_name(f"{stem} ({counter}){suffix}")
            if not taken(candidate):
                return candidate
        raise FileExistsError(f"no quarantine destination available for {path}")

    def _verifyFiles(self, source: Path, destination: Path) -> None:
        """Verify file size and SHA-256 content identity."""
        if source.stat().st_size != destination.stat().st_size:
            raise OSError(f"copied file size differs: {source}")
        if self._digest(source) != self._digest(destination):
            raise OSError(f"copied file digest differs: {source}")

    def _verifyTrees(self, source: Path, destination: Path) -> None:
        """Verify relative file sets and content for two directory trees."""
        sourceFiles = sorted(
            path.relative_to(source) for path in source.rglob("*") if path.is_file()
        )
        destinationFiles = sorted(
            path.relative_to(destination)
            for path in destination.rglob("*")
            if path.is_file()
        )
        if sourceFiles != destinationFiles:
            raise OSError(f"copied directory contents differ: {source}")
        for relativePath in sourceFiles:
            self._verifyFiles(source / relativePath, destination / relativePath)

    def _digest(self, path: Path) -> str:
        """Return the SHA-256 digest for *path* without loading it all at once."""
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
