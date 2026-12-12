"""Stage a container checkout for a native DTS Unity job."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory
from uuid import uuid4

PROJECT_VERSION = Path("ProjectSettings/ProjectVersion.txt")
LAUNCHER = Path("Tools/unity_devel.py")
GENERATED = {
    "library",
    "temp",
    "obj",
    "logs",
    "build",
    "builds",
    "release",
    "usersettings",
    "memorycaptures",
    "recordings",
    ".vs",
}
BUILD_ROOTS = ("Builds", "Release")
BUILD_TARGETS = ("linux", "macos", "windows", "webgl")


class StagingError(ValueError):
    """A Unity checkout or result could not be staged safely."""


def _query(command: list[str], *, cwd: Path | None = None) -> str:
    return subprocess.run(  # noqa: S603
        command,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout


def _workspace(docker: str, script: Path, cwd: str, probe: str) -> str:
    ids = _query(
        [
            docker,
            "container",
            "ls",
            "--quiet",
            "--no-trunc",
            "--filter",
            "label=com.docker.compose.service=workspace",
            "--filter",
            f"label=com.docker.compose.project.working_dir={script.parent.parent}",
        ],
    ).split()
    if any(
        re.fullmatch(r"[0-9a-f]{64}", container) is None for container in ids
    ):
        message = "Docker returned invalid Workspace container IDs."
        raise StagingError(message)
    check = (
        "import sys; from pathlib import Path; "
        "marker = Path(sys.argv[1]) / 'Logs' / sys.argv[2]; "
        "matches = marker.is_dir() and marker.resolve() == marker; "
        "print('yes' if matches else 'no')"
    )
    for container in ids:
        if (
            _query(
                [
                    docker,
                    "container",
                    "exec",
                    container,
                    "python3",
                    "-I",
                    "-c",
                    check,
                    cwd,
                    probe,
                ],
            ).strip()
            == "yes"
        ):
            return container
    message = f"No active Workspace container could verify checkout {cwd!r}."
    raise StagingError(message)


def _verify_checkout(project: Path, commit: str) -> None:
    root = _query(
        ["git", "rev-parse", "--show-toplevel"], cwd=project,
    ).removesuffix("\n")
    head = _query(["git", "rev-parse", "HEAD"], cwd=project).strip()
    if Path(root).resolve() != project or head != commit:
        message = (
            f"The checkout at {project} is not at revision {commit}. "
            "Retry from the checkout root."
        )
        raise StagingError(message)
    for required in (PROJECT_VERSION, LAUNCHER):
        path = project / required
        if not path.is_file() or path.resolve() != path:
            message = f"Expected a regular file at {path}."
            raise StagingError(message)


def _transfer_project(probe: str, commit: str) -> Path:
    project = Path.cwd().resolve()
    marker = project / "Logs" / probe
    if not marker.is_dir() or marker.resolve() != marker:
        message = f"The Unity checkout marker is missing at {marker}."
        raise StagingError(message)
    _verify_checkout(project, commit)
    return project


def _snapshot_entries(project: Path) -> list[Path]:
    git_dir = project / ".git"
    if (
        not git_dir.is_dir()
        or git_dir.is_symlink()
        or (git_dir / "objects/info/alternates").exists()
    ):
        message = (
            "Unity staging requires a checkout with its Git directory "
            "and objects inside the project."
        )
        raise StagingError(message)
    entries = [
        Path(path.name)
        for path in project.iterdir()
        if path.name.lower() not in GENERATED
    ]
    # Release/ contains tracked placeholders alongside ignored builds.
    indexed = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=project,
        check=True,
        capture_output=True,
    ).stdout
    for name in sorted(set(indexed.split(b"\0")) - {b""}):
        path = Path(os.fsdecode(name))
        if path.parts[0].lower() in GENERATED and os.path.lexists(
            project / path,
        ):
            entries.append(path)
    return entries


def _pack(
    archive: tarfile.TarFile, project: Path, entries: Iterable[Path],
) -> None:
    parents: set[Path] = set()
    for path in entries:
        parent_dir = project / path.parent
        if (
            path.is_absolute()
            or ".." in path.parts
            or parent_dir.resolve() != parent_dir
        ):
            message = f"Cannot transfer {path} through a redirected directory."
            raise StagingError(message)
        for parent in reversed(path.parents):
            if parent != Path() and parent not in parents:
                archive.add(
                    project / parent,
                    arcname=parent.as_posix(),
                    recursive=False,
                )
                parents.add(parent)
        archive.add(project / path, arcname=path.as_posix())


def _unpack(archive: tarfile.TarFile, directory: Path) -> None:
    if not hasattr(tarfile, "data_filter"):
        message = (
            "Unity staging requires Python with tar extraction filters "
            "(Python 3.12 or newer)."
        )
        raise StagingError(message)

    def checked_members() -> Iterable[tarfile.TarInfo]:
        for member in archive:
            path = PurePosixPath(member.name)
            if (
                path.is_absolute()
                or not path.parts
                or ".." in path.parts
                or (
                    os.name == "nt"
                    and any(
                        "\\" in part
                        or ":" in part
                        or part.endswith((".", " "))
                        or PureWindowsPath(part).is_reserved()
                        for part in path.parts
                    )
                )
            ):
                message = f"Cannot transfer archive path {member.name!r}."
                raise StagingError(message)
            if os.path.lexists(directory.joinpath(*path.parts)):
                message = (
                    f"{member.name!r} collides with another path "
                    "on the staging filesystem."
                )
                raise StagingError(message)
            yield member

    archive.extractall(directory, members=checked_members(), filter="data")


def _export(project: Path) -> None:
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        _pack(archive, project, _snapshot_entries(project))


def _replace_output(source: Path, destination: Path) -> None:
    if destination.is_symlink() or (
        destination.exists() and not destination.is_dir()
    ):
        message = f"Refusing to replace non-directory output {destination}."
        raise StagingError(message)
    if not destination.exists():
        source.rename(destination)
        return
    backup = destination.with_name(f".dts-previous-{uuid4().hex}")
    destination.rename(backup)
    try:
        source.rename(destination)
    except OSError:
        backup.rename(destination)
        raise
    shutil.rmtree(backup)


def _restore(project: Path) -> None:
    with TemporaryDirectory(
        prefix=".dts-unity-output-", dir=project,
    ) as temporary:
        incoming = Path(temporary)
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            _unpack(archive, incoming)
        for category in incoming.iterdir():
            destination = project / category.name
            if (
                category.name not in ("Logs", *BUILD_ROOTS)
                or not category.is_dir()
                or category.is_symlink()
                or destination.is_symlink()
            ):
                message = f"Invalid Unity output directory {destination}."
                raise StagingError(message)
            destination.mkdir(exist_ok=True)
            for entry in category.iterdir():
                output = destination / entry.name
                if entry.is_dir() and not entry.is_symlink():
                    if category.name == "Logs" and not os.path.lexists(output):
                        entry.rename(output)
                        continue
                    if (
                        category.name in BUILD_ROOTS
                        and entry.name in BUILD_TARGETS
                    ):
                        _replace_output(entry, output)
                        continue
                message = (
                    f"Unexpected or already existing Unity output {output}."
                )
                raise StagingError(message)


def _outputs(project: Path) -> dict[Path, int]:
    outputs = {}
    for path in project.glob("Logs/unity-editmode-*"):
        report = path / "results.xml"
        if report.is_file() and report.resolve() == report:
            outputs[path.relative_to(project)] = report.stat().st_mtime_ns
    for category in BUILD_ROOTS:
        for target in BUILD_TARGETS:
            output = project / category / target
            metadata = output / "Duckiematrix.json"
            if metadata.is_file() and metadata.resolve() == metadata:
                outputs[output.relative_to(project)] = (
                    metadata.stat().st_mtime_ns
                )
    return outputs


def _receive(command: list[str], project: Path) -> None:
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:  # noqa: S603
        if process.stdout is None:
            message = "Docker did not provide the snapshot stream."
            raise StagingError(message)
        with (
            process.stdout,
            tarfile.open(fileobj=process.stdout, mode="r|") as archive,
        ):
            _unpack(archive, project)
        if process.wait():
            message = (
                "Could not copy the checkout from the Workspace container."
            )
            raise StagingError(message)


def _send(command: list[str], project: Path, outputs: list[Path]) -> None:
    with subprocess.Popen(command, stdin=subprocess.PIPE) as process:  # noqa: S603
        if process.stdin is None:
            message = "Docker did not provide the result stream."
            raise StagingError(message)
        with (
            process.stdin,
            tarfile.open(fileobj=process.stdin, mode="w|") as archive,
        ):
            _pack(archive, project, outputs)
        if process.wait():
            message = (
                "Could not return Unity outputs to the Workspace checkout."
            )
            raise StagingError(message)


def _run(options: argparse.Namespace) -> int:
    docker = shutil.which("docker")
    if docker is None:
        message = (
            "Docker is required on the host to stage a Workspace checkout."
        )
        raise StagingError(message)
    script = Path(__file__).resolve()
    container = _workspace(docker, script, options.cwd, options.probe)
    exec_args = [
        "--workdir",
        options.cwd,
        container,
        "python3",
        "-I",
        "-c",
        script.read_text(encoding="utf-8"),
    ]
    staging = Path.home() / ".duckietown" / "duckiematrix" / "staging"
    staging.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="unity-", dir=staging) as temporary:
        project = Path(temporary).resolve()
        if sys.platform == "darwin":
            test_file = project / "CaseProbe"
            test_file.touch()
            if not test_file.with_name("caseprobe").is_file():
                message = (
                    "Unity requires case-insensitive staging storage "
                    f"on macOS: {staging}."
                )
                raise StagingError(message)
            test_file.unlink()
        sys.stdout.write(f"Staging {options.cwd} for Unity at {project}\n")
        sys.stdout.flush()
        _receive(
            [
                docker,
                "container",
                "exec",
                *exec_args,
                "export",
                options.probe,
                options.commit,
            ],
            project,
        )
        _verify_checkout(project, options.commit)
        before = _outputs(project)
        code = subprocess.run(  # noqa: S603
            options.command, cwd=project, check=False,
        ).returncode
        outputs = [
            path
            for path, stamp in _outputs(project).items()
            if before.get(path) != stamp
            and (code == 0 or path.parts[0] == "Logs")
        ]
        if outputs:
            try:
                _send(
                    [
                        docker,
                        "container",
                        "exec",
                        "--interactive",
                        *exec_args,
                        "restore",
                        options.probe,
                        options.commit,
                    ],
                    project,
                    outputs,
                )
                paths = ", ".join(path.as_posix() for path in outputs)
                sys.stdout.write(
                    f"Unity outputs returned to {options.cwd}: {paths}\n",
                )
            except (OSError, StagingError, tarfile.TarError) as error:
                sys.stderr.write(f"Could not return Unity outputs: {error}\n")
                code = code or 1
        expected = ("Logs",) if options.operation == "check" else BUILD_ROOTS
        if code == 0 and not any(
            path.parts[0] in expected for path in outputs
        ):
            message = (
                "Host DTS produced no Unity results. "
                "Check that its command set includes 'matrix devel'."
            )
            raise StagingError(message)
        return code if code >= 0 else 128 - code


def main() -> int:
    """Run a staged job or its container-side transfer."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    for action in ("export", "restore"):
        transfer = subparsers.add_parser(action)
        transfer.add_argument("probe")
        transfer.add_argument("commit")
    run = subparsers.add_parser("run")
    run.add_argument("cwd")
    run.add_argument("probe")
    run.add_argument("commit")
    run.add_argument("operation", choices=("check", "build"))
    run.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    try:
        if options.action == "run":
            return _run(options)
        project = _transfer_project(options.probe, options.commit)
        if options.action == "export":
            _export(project)
        else:
            _restore(project)
    except subprocess.CalledProcessError as error:
        detail = (
            os.fsdecode(error.stderr).strip() if error.stderr else str(error)
        )
        sys.stderr.write(f"Unity staging failed: {detail}\n")
        return 1
    except (
        OSError,
        StagingError,
        subprocess.TimeoutExpired,
        tarfile.TarError,
    ) as error:
        sys.stderr.write(f"Unity staging failed: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
