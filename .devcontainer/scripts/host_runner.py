#!/usr/bin/env python3
# ruff: noqa: D100, D101, D102, D103, D107

import argparse
import errno
import ipaddress
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterable
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import IO, Any, BinaryIO, Protocol, TextIO

pty_module: Any = None
termios_module: Any = None
try:
    import pty as _pty_module
    import termios as _termios_module
except ImportError:
    pass
else:
    pty_module = _pty_module
    termios_module = _termios_module


SCRIPT_FILE = __file__
SCRIPT_FILE_PATH = Path(SCRIPT_FILE)
SCRIPT_PATH = SCRIPT_FILE_PATH.resolve()
SCRIPT_DIR = SCRIPT_PATH.parent
DEFAULT_REQUESTS_DIR_PATH = Path("/tmp/duckietown/host_runner_requests")  # noqa: S108
REQUESTS_DIR_ROOT_PATH = DEFAULT_REQUESTS_DIR_PATH.parent

HOST_RUNNER_ACTIVE_ENV = "DTS_HOST_RUNNER_ACTIVE"
HOST_RUNNER_TRACE_OUTPUT_ENV = "DTS_HOST_RUNNER_TRACE_OUTPUT"
HOST_RUNNER_CAPTURE_OUTPUT_ENV = "DTS_HOST_RUNNER_CAPTURE_OUTPUT"
TRACE_FINALIZE_TIMEOUT_SECONDS = 120
TRACE_EXPORT_TIMEOUT_SECONDS = 120
HOST_RUNNER_EXIT_CODE_PREFIX = "===DTS_HOST_RUNNER_EXIT_CODE==="
HOST_RUNNER_HEALTH_RESPONSE = b"host-runner:ok"
REQUEST_FILE_SUFFIX = ".request.json"
PROCESSING_FILE_SUFFIX = ".processing.json"
STREAM_FILE_SUFFIX = ".stream"
STREAM_CHUNK_FILE_SUFFIX = ".chunk"
STDIN_FILE_SUFFIX = ".stdin"
STDIN_EOF_SUFFIX = ".stdin.eof"
CANCEL_FILE_SUFFIX = ".cancel"
HEARTBEAT_FILE_SUFFIX = ".heartbeat"
DEFAULT_REQUESTS_DIR = str(DEFAULT_REQUESTS_DIR_PATH)
FORWARDED_ENVIRONMENT_MAP = {
    "HOST_DOCKER_REGISTRY": "DOCKER_REGISTRY",
    "HOST_DTSHELL_COMMANDS": "DTSHELL_COMMANDS",
    "HOST_DTS_HOST_RUNNER_ENGINE_HOST": "DTS_HOST_RUNNER_ENGINE_HOST",
    "HOST_DTS_HOST_RUNNER_FRONTEND_URL": "DTS_HOST_RUNNER_FRONTEND_URL",
    "HOST_DTS_HOST_RUNNER_MATRIX_RENDERER_ONLY": (
        "DTS_HOST_RUNNER_MATRIX_RENDERER_ONLY"
    ),
    "HOST_DTS_HOST_RUNNER_MATRIX_MAP_CONTROL": "DTS_HOST_RUNNER_MATRIX_MAP_CONTROL",
}
LOOPBACK_LISTEN_HOSTS = ("127.0.0.1", "::1", "localhost")
REQUEST_COMMAND_FIELD = "command"
REQUEST_ARGV_FIELD = "argv"
REQUEST_CWD_FIELD = "cwd"
REQUEST_ENV_FIELD = "env"
REQUEST_COMMAND_EXPECTATION = "a JSON array of non-empty strings"
REQUEST_ARGV_EXPECTATION = "a JSON array of strings"
REQUEST_CWD_EXPECTATION = "a non-empty string"
REQUEST_ENV_EXPECTATION = "a JSON object"
HOST_RUNNER_DTS_EXECUTABLE = "dts"
UNITY_DEVEL_COMMANDS = (
    ("matrix", "devel", "check"),
    ("matrix", "devel", "build"),
)
ML_ACCELERATOR_COMMANDS = (
    ("ml", "smoke"),
    ("ml", "test"),
    ("ml", "benchmark"),
)
ALLOWED_DELEGATED_DTS_COMMANDS = (
    ("matrix", "run"),
    ("matrix", "capture"),
    *UNITY_DEVEL_COMMANDS,
    *ML_ACCELERATOR_COMMANDS,
    ("ml", "view"),
    ("init_sd_card",),
    ("sd_card", "init"),
    ("sd_card", "update"),
    ("duckiebot", "image_viewer"),
    ("duckiebot", "keyboard_control"),
    ("duckiebot", "calibrate_intrinsics"),
    ("duckiebot", "calibrate_extrinsics"),
    ("duckiebot", "led_control"),
    ("duckiebot", "graph_plotter"),
)
ALLOWED_DTS_CLI_OPTIONS = {"--debug", "--verbose", "-vv", "--quiet", "-q"}
STREAM_READ_MAX_BYTES = 4096
PROCESS_WAIT_TIMEOUT_SECONDS = 5
PROCESS_INTERRUPT_INPUT_GRACE_SECONDS = 1
REQUEST_WATCHER_HEARTBEAT_TIMEOUT_SECONDS = 3
REQUEST_WATCHER_SUPERVISOR_INTERVAL_SECONDS = 1
REQUEST_CONTROL_POLL_INTERVAL_SECONDS = 0.5
REQUEST_HEARTBEAT_STALE_SECONDS = 6
MIN_INHERITED_FILE_DESCRIPTOR_LIMIT = 4
HOST_LABEL_MAX_LENGTH = 63
MAX_PORT_NUMBER = 65535
MAX_RENDERER_ID = 2147483647
MAX_TARGET_FRAME_RATE = 2147483647
HOST_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9-]+$")
PROFILE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
REQUEST_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
SAFE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9._:-]+$")
VERSION_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
COUNTRY_CODE_PATTERN = re.compile(r"^[A-Za-z]{2}$")
INIT_SD_CARD_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
INIT_SD_CARD_DEVICE_PATTERN = re.compile(r"^/dev/[A-Za-z0-9._-]+$")
SINGLE_LINE_TEXT_PATTERN = re.compile(r"^[^\x00\r\n]+$")
ML_ALGORITHM_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
VIEWER_FRONTEND_BOOLEAN_ARGS = {
    "--enable-hardware-acceleration",
    "--fullscreen",
    "--on-top",
    "--verbose",
}
VIEWER_BOOLEAN_ARGS = {*VIEWER_FRONTEND_BOOLEAN_ARGS, "--no-pull"}
INIT_SD_CARD_BOOLEAN_ARGS = {
    "--experimental",
    "--help",
    "--no-cache",
    "--verify",
    "-h",
}
SD_CARD_UPDATE_BOOLEAN_ARGS = {
    "--experimental",
    "--help",
    "--password",
    "--repair",
    "-h",
}
INIT_SD_CARD_ALLOWED_STEPS = {
    "download",
    "flash",
    "license",
    "setup",
    "verify",
}
MATRIX_TRACE_OPTION_LIMITS = {
    "--trace-duration": (-1, 300),
    "--trace-window": (-1, 60),
    "--trace-start-session": (1, 1_000_000),
}
MATRIX_TRACE_PERFORMANCE_STATES = ("default", "minimum", "medium", "maximum")
MATRIX_CAPTURE_MAX_NODES = 32
MATRIX_CAPTURE_EXECUTIONS = ("overlapping", "serial")
MATRIX_CAPTURE_NODE_PATTERN = re.compile(
    r"^/(?:commands|resources|performance|api_calls)"
    r"(?:/[A-Za-z0-9_.\[\]-]+)*$",
)
MATRIX_BOOLEAN_ARG_MAP = {
    "--no-spectator-cameras": "--no-spectator-cameras",
    "--metal-capture": "--metal-capture",
    "--trace": "--trace",
    "--trace-export": "--trace-export",
    "--trace-waiting-threads": "--trace-waiting-threads",
    "--trace-kernel-callstacks": "--trace-kernel-callstacks",
    "--trace-context-switch-sampling": "--trace-context-switch-sampling",
    "--force-opengl": "--force-opengl",
    "--force-vulkan": "--force-vulkan",
    "--no-tutorial": "--no-tutorial",
    "--no-cinematics": "--no-cinematics",
    "--on-top": "--on-top",
    "--profiler": "--profiler",
    "--live-profiler": "--live-profiler",
    "--profiler-memory": "--profiler-memory",
    "--profiler-no-table": "--profiler-no-table",
    "--verbose": "--verbose",
    "-gl": "--force-opengl",
    "-vk": "--force-vulkan",
    "-vv": "--verbose",
    "--cameras-only": "--no-spectator-cameras",
}
MATRIX_IGNORED_FLAGS = {
    "--embedded",
    "--expose-ports",
    "--gym",
    "--no-pull",
    "--sandbox",
    "--simulation",
    "--standalone",
    "--static-ports",
    "-S",
    "-s",
}
OS_FAMILY_VALUES = ("linux", "macos", "windows")


def should_use_pty() -> bool:
    return pty_module is not None


def configure_pty_slave_noecho(slave_fd: int) -> None:
    if termios_module is None:
        return
    attributes = termios_module.tcgetattr(slave_fd)
    local_modes = attributes[3]
    local_modes &= ~termios_module.ECHO
    local_modes &= ~termios_module.ECHONL
    attributes[3] = local_modes
    termios_module.tcsetattr(slave_fd, termios_module.TCSANOW, attributes)


def configure_pty_stdio_noecho() -> None:
    stdin_fd = 0
    configure_pty_slave_noecho(stdin_fd)


def inherited_file_descriptor_limit() -> int:
    default_limit = 256
    try:
        file_descriptor_limit = os.sysconf("SC_OPEN_MAX")
    except (AttributeError, OSError, ValueError):
        return default_limit
    if (
        not isinstance(file_descriptor_limit, int)
        or file_descriptor_limit < MIN_INHERITED_FILE_DESCRIPTOR_LIMIT
    ):
        return default_limit
    return file_descriptor_limit


def close_inherited_file_descriptors() -> None:
    file_descriptor_limit = inherited_file_descriptor_limit()
    os.closerange(3, file_descriptor_limit)


def exec_pty_child(
    command: list[str],
    cwd: str,
    env: dict[str, str],
) -> None:
    try:
        close_inherited_file_descriptors()
        configure_pty_stdio_noecho()
        os.chdir(cwd)
        os.execvpe(command[0], command, env)  # noqa: S606
    except (OSError, ValueError) as error:
        sys.stderr.write(f"Failed to launch host-side process: {error}\n")
        sys.stderr.flush()
    os._exit(127)


class ByteWriter(Protocol):

    def write(self, data: bytes) -> object: ...

    def flush(self) -> object: ...


class ManagedProcess(Protocol):

    pid: int

    def poll(self) -> int | None: ...

    def wait(self) -> int: ...

    def send_signal(self, signal_number: int) -> None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


class ForkedPtyProcess:

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._return_code: int | None = None
        self._wait_lock = threading.Lock()

    def poll(self) -> int | None:
        with self._wait_lock:
            if self._return_code is None:
                pid, status = os.waitpid(self.pid, os.WNOHANG)
                if pid != 0:
                    self._return_code = wait_status_to_return_code(status)
            return self._return_code

    def wait(self) -> int:
        with self._wait_lock:
            if self._return_code is None:
                _, status = os.waitpid(self.pid, 0)
                self._return_code = wait_status_to_return_code(status)
            return self._return_code

    def send_signal(self, signal_number: int) -> None:
        with self._wait_lock:
            if self._return_code is None:
                os.kill(self.pid, signal_number)

    def terminate(self) -> None:
        self.send_signal(signal.SIGTERM)

    def kill(self) -> None:
        self.send_signal(signal.SIGKILL)


def wait_status_to_return_code(status: int) -> int:
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return -os.WTERMSIG(status)
    return status


class ContainerPathError(ValueError):

    def __init__(self, path: str, container_root: str) -> None:
        message = (
            f"Path {path!r} is outside the configured container root "
            f"{container_root!r}."
        )
        super().__init__(message)


class RequestFieldTypeError(TypeError):

    def __init__(self, field: str, expected: str) -> None:
        message = f"Request field {field!r} must be {expected}."
        super().__init__(message)


class RequestFieldValueError(ValueError):

    def __init__(self, field: str, expected: str) -> None:
        message = f"Request field {field!r} must be {expected}."
        super().__init__(message)


class HostWorkingDirectoryError(ValueError):

    def __init__(self, host_cwd: str) -> None:
        message = f"Mapped host working directory {host_cwd!r} does not exist."
        super().__init__(message)


class HostPathEscapeError(ValueError):
    def __init__(self, path: str, host_root: str) -> None:
        message = (
            f"Mapped host path for {path!r} escapes the configured "
            f"host root {host_root!r}."
        )
        super().__init__(message)


class HostMappedPathNotFoundError(ValueError):

    def __init__(self, path: str) -> None:
        message = f"Mapped host path for {path!r} does not exist."
        super().__init__(message)


class DelegatedArgumentError(ValueError):

    def __init__(self, message: str) -> None:
        super().__init__(message)


class RequestQueuePathError(ValueError):

    def __init__(self, message: str) -> None:
        super().__init__(message)


def delegated_argument_error(message: str) -> DelegatedArgumentError:
    return DelegatedArgumentError(message)


def invalid_option_value_error(
    option_name: str,
    description: str,
) -> DelegatedArgumentError:
    message = f"{option_name} must be {description}."
    return delegated_argument_error(message)


def invalid_hostname_or_ip_error(option_name: str) -> DelegatedArgumentError:
    message = f"{option_name} must be a valid hostname or IP address."
    return delegated_argument_error(message)


def missing_option_value_error(option_name: str) -> DelegatedArgumentError:
    message = f"{option_name} requires a value."
    return delegated_argument_error(message)


def invalid_delegated_arguments_error(
    command: tuple[str, ...],
    detail: str,
) -> DelegatedArgumentError:
    command_text = " ".join(command)
    message = f"Invalid delegated arguments for '{command_text}': {detail}."
    return delegated_argument_error(message)


def option_must_be_one_of_error(
    option_name: str,
    values: tuple[str, ...],
) -> DelegatedArgumentError:
    values_text = ", ".join(values)
    message = f"{option_name} must be one of {values_text}."
    return delegated_argument_error(message)


def option_not_permitted_error(option_name: str) -> DelegatedArgumentError:
    message = f"{option_name} is not permitted in delegated matrix runs."
    return delegated_argument_error(message)


def request_queue_path_error(message: str) -> RequestQueuePathError:
    return RequestQueuePathError(message)


def invalid_request_id_error(request_id: str) -> RequestQueuePathError:
    message = f"Invalid host-runner request id {request_id!r}."
    return request_queue_path_error(message)


def symlinked_request_artifact_error(name: str) -> RequestQueuePathError:
    message = f"Refusing symlinked host-runner artifact {name!r}."
    return request_queue_path_error(message)


def request_artifact_outside_queue_error(name: str) -> RequestQueuePathError:
    message = (
        f"Host-runner artifact {name!r} is outside the request queue."
    )
    return request_queue_path_error(message)


def unexpected_request_artifact_suffix_error(
    artifact_name: str,
) -> RequestQueuePathError:
    message = (
        f"Host-runner artifact {artifact_name!r} has an unexpected suffix."
    )
    return request_queue_path_error(message)


class HostCommandNotFoundError(ValueError):

    def __init__(self) -> None:
        message = "Could not find the 'dts' executable on the host PATH."
        super().__init__(message)


class HostRootNotFoundError(SystemExit):

    def __init__(self, host_root: str) -> None:
        message = f"Host root {host_root!r} does not exist."
        super().__init__(message)


class RequestsDirConfigurationError(SystemExit):

    def __init__(self, requests_dir: str, expected_dir: str) -> None:
        message = (
            f"Host runner requests dir {requests_dir!r} must be "
            f"{expected_dir!r}."
        )
        super().__init__(message)


class ListenerConfigurationError(SystemExit):

    def __init__(self) -> None:
        message = (
            "Refusing to bind a non-loopback host listener without --token."
        )
        super().__init__(message)


class RequestWatcherStatus:

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._last_heartbeat: float = 0.0

    def record_thread(self, thread: threading.Thread) -> None:
        with self._lock:
            self._thread = thread
            self._last_heartbeat = time.monotonic()

    def heartbeat(self) -> None:
        with self._lock:
            self._last_heartbeat = time.monotonic()

    def snapshot(self) -> tuple[bool, float]:
        with self._lock:
            thread = self._thread
            last_heartbeat = self._last_heartbeat

        is_alive = thread is not None and thread.is_alive()
        if last_heartbeat == 0:
            return is_alive, float("inf")

        heartbeat_age = time.monotonic() - last_heartbeat
        return is_alive, heartbeat_age


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Accept permitted Duckietown requests from the dev "
            "container and run them on the host."
        ),
    )
    parser.add_argument(
        "--host-root",
        required=True,
        help="Absolute path to the Duckietown workspace root on the host.",
    )
    parser.add_argument(
        "--container-root",
        default="/home/ubuntu",
        help=(
            "Absolute path to the same workspace root inside the dev "
            "container."
        ),
    )
    parser.add_argument(
        "--requests-dir",
        default=DEFAULT_REQUESTS_DIR,
        help=(
            "Optional shared directory used for file-based host launch "
            "requests."
        ),
    )
    parser.add_argument(
        "--listen-host",
        default="127.0.0.1",
        help="Interface to bind the HTTP listener to.",
    )
    parser.add_argument(
        "--listen-port",
        default=59321,
        type=int,
        help="TCP port to bind the HTTP listener to.",
    )
    parser.add_argument(
        "--token",
        default=None,
        type=str,
        help="Optional bearer token required by clients.",
    )
    return parser.parse_args()


def write_line(stream: TextIO, message: str) -> None:
    stream.write(message)
    stream.write("\n")
    stream.flush()


def write_encoded(wfile: ByteWriter, message: str) -> None:
    payload = message.encode(errors="replace")
    wfile.write(payload)


def start_streamed_process(
    command: list[str],
    cwd: str,
    env: dict[str, str],
) -> tuple[ManagedProcess, IO[str], IO[str] | None]:
    if not should_use_pty():
        pipe_process = subprocess.Popen(  # noqa: S603
            command,
            cwd=cwd,
            env=env,
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        output_stream = pipe_process.stdout
        if output_stream is None:
            msg = "Host-side process stdout pipe was not created."
            raise RuntimeError(msg)
        input_stream = pipe_process.stdin
        return pipe_process, output_stream, input_stream

    child_pid, master_fd = pty_module.fork()
    if child_pid == 0:
        exec_pty_child(command, cwd, env)

    input_fd = os.dup(master_fd)
    output_stream = os.fdopen(
        master_fd,
        mode="r",
        encoding="utf-8",
        errors="replace",
        buffering=1,
    )
    input_stream = os.fdopen(
        input_fd,
        mode="w",
        encoding="utf-8",
        errors="replace",
        buffering=1,
    )
    process = ForkedPtyProcess(child_pid)
    return process, output_stream, input_stream


def read_stream_segment(stream: IO[str]) -> str:  # noqa: C901, PLR0912
    binary_stream = getattr(stream, "buffer", None)
    if binary_stream is not None:
        try:
            raw_chunk = binary_stream.read1(STREAM_READ_MAX_BYTES)
        except OSError as error:
            eio = getattr(errno, "EIO", None)
            if eio is not None and error.errno == eio:
                raw_chunk = b""
            else:
                raise
        if raw_chunk == b"":
            return ""
        encoding = getattr(stream, "encoding", None) or "utf-8"
        return raw_chunk.decode(encoding, errors="replace")

    try:
        chunk = stream.read(1)
    except OSError as error:
        eio = getattr(errno, "EIO", None)
        if eio is not None and error.errno == eio:
            chunk = ""
        else:
            raise
    if chunk == "":
        return ""

    buffered = [chunk]
    stream_fd = stream.fileno()
    while len(buffered) < STREAM_READ_MAX_BYTES:
        try:
            readable, _, _ = select.select([stream_fd], [], [], 0)
        except (OSError, ValueError):
            break
        if not readable:
            break
        try:
            chunk = stream.read(1)
        except OSError as error:
            eio = getattr(errno, "EIO", None)
            if eio is not None and error.errno == eio:
                break
            raise
        if chunk == "":
            break
        buffered.append(chunk)
    return "".join(buffered)


def stream_has_data_ready(
    stream: IO[str],
    *,
    timeout: float,
) -> bool:
    try:
        stream_fd = stream.fileno()
    except (OSError, ValueError):
        return False

    try:
        readable, _, _ = select.select([stream_fd], [], [], timeout)
    except (OSError, ValueError):
        return False
    return bool(readable)


def http_client_disconnected(connection: socket.socket) -> bool:
    readable, _, _ = select.select([connection], [], [], 0)
    return bool(readable) and not connection.recv(1, socket.MSG_PEEK)


def validate_single_line_text(value: str, *, option_name: str) -> str:
    if SINGLE_LINE_TEXT_PATTERN.fullmatch(value) is None:
        raise invalid_option_value_error(option_name, "a single-line value")
    return value


def validate_init_sd_card_step_list(value: str, *, option_name: str) -> str:
    validated_steps: list[str] = []
    for raw_step in value.split(","):
        step = raw_step.strip()
        if not step:
            raise invalid_option_value_error(
                option_name,
                "a comma-separated list of valid init_sd_card steps",
            )
        if step not in INIT_SD_CARD_ALLOWED_STEPS:
            allowed_steps = ", ".join(sorted(INIT_SD_CARD_ALLOWED_STEPS))
            raise invalid_option_value_error(
                option_name,
                f"a comma-separated list containing only {allowed_steps}",
            )
        validated_steps.append(step)
    return ",".join(validated_steps)


def init_sd_card_stdin_chunk_path(
    requests_dir: Path,
    request_id: str,
    index: int,
) -> Path:
    chunk_name = (
        f"{request_id}{STDIN_FILE_SUFFIX}.{index:08d}{STREAM_CHUNK_FILE_SUFFIX}"
    )
    return requests_dir / chunk_name


def cleanup_request_input_artifacts(
    requests_dir: Path,
    request_id: str,
) -> None:
    eof_path = request_path_for_suffix(
        requests_dir,
        request_id,
        STDIN_EOF_SUFFIX,
    )
    with suppress(FileNotFoundError):
        eof_path.unlink()
    chunk_pattern = (
        f"{request_id}{STDIN_FILE_SUFFIX}.*{STREAM_CHUNK_FILE_SUFFIX}"
    )
    for chunk_path in requests_dir.glob(chunk_pattern):
        with suppress(FileNotFoundError):
            chunk_path.unlink()


def forward_request_input(
    process: ManagedProcess,
    input_stream: IO[str],
    requests_dir: Path,
    request_id: str,
) -> None:
    next_chunk_index = 0
    eof_path = request_path_for_suffix(
        requests_dir,
        request_id,
        STDIN_EOF_SUFFIX,
    )
    try:
        while process.poll() is None:
            chunk_path = init_sd_card_stdin_chunk_path(
                requests_dir,
                request_id,
                next_chunk_index,
            )
            if chunk_path.exists():
                ensure_request_artifact_is_not_symlink(chunk_path)
                chunk_text = read_request_payload_text(chunk_path)
                with suppress(FileNotFoundError):
                    chunk_path.unlink()
                if chunk_text:
                    input_stream.write(chunk_text)
                    input_stream.flush()
                next_chunk_index += 1
                continue

            if eof_path.exists():
                ensure_request_artifact_is_not_symlink(eof_path)
                with suppress(FileNotFoundError):
                    eof_path.unlink()
                break

            time.sleep(REQUEST_CONTROL_POLL_INTERVAL_SECONDS)
    except (BrokenPipeError, OSError, ValueError):
        return
    finally:
        with suppress(BrokenPipeError, OSError, ValueError):
            input_stream.close()


def resolve_dts_executable() -> str:
    executable = shutil.which(HOST_RUNNER_DTS_EXECUTABLE)
    if executable is None:
        raise HostCommandNotFoundError
    return executable


def ensure_path_is_within_host_root(
    path: str,
    mapped_path: Path,
    resolved_host_root_path: Path,
) -> None:
    try:
        mapped_path.relative_to(resolved_host_root_path)
    except ValueError as error:
        host_root_text = str(resolved_host_root_path)
        raise HostPathEscapeError(
            path,
            host_root_text,
        ) from error


def ensure_default_requests_dir(requests_dir: str) -> None:
    if requests_dir != DEFAULT_REQUESTS_DIR:
        raise RequestsDirConfigurationError(
            requests_dir,
            DEFAULT_REQUESTS_DIR,
        )


def relative_container_path(
    path: str,
    container_root: str,
) -> PurePosixPath:
    container_path = PurePosixPath(path)
    container_root_path = PurePosixPath(container_root)
    try:
        relative_path = container_path.relative_to(container_root_path)
    except ValueError as error:
        raise ContainerPathError(path, container_root) from error

    if any(part == ".." for part in relative_path.parts):
        raise ContainerPathError(path, container_root)

    return relative_path


def map_container_path(path: str, container_root: str, host_root: str) -> str:
    host_root_path = Path(host_root)
    resolved_host_root_path = host_root_path.resolve(strict=True)

    if path.rstrip("/\\") == container_root.rstrip("/\\"):
        return str(resolved_host_root_path)

    relative_path = relative_container_path(path, container_root)
    mapped_path = host_root_path.joinpath(*relative_path.parts)
    try:
        resolved_mapped_path = mapped_path.resolve(strict=True)
    except FileNotFoundError as error:
        raise HostMappedPathNotFoundError(path) from error
    ensure_path_is_within_host_root(
        path,
        resolved_mapped_path,
        resolved_host_root_path,
    )
    return str(resolved_mapped_path)


def build_child_environment(
    forwarded_env: dict[str, object],
) -> dict[str, str]:
    env = os.environ.copy()
    env[HOST_RUNNER_ACTIVE_ENV] = "1"
    env["PYTHONUNBUFFERED"] = "1"

    for key, value in forwarded_env.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        target_key = FORWARDED_ENVIRONMENT_MAP.get(key)
        if target_key is None:
            continue
        env[target_key] = value

    return env


def validate_command_path(command: object) -> tuple[str, ...]:
    if not isinstance(command, list):
        raise RequestFieldTypeError(
            REQUEST_COMMAND_FIELD,
            REQUEST_COMMAND_EXPECTATION,
        )

    command_tuple = tuple(command)
    if not all(isinstance(part, str) for part in command_tuple):
        raise RequestFieldTypeError(
            REQUEST_COMMAND_FIELD,
            REQUEST_COMMAND_EXPECTATION,
        )
    if not command_tuple or any(not part for part in command_tuple):
        raise RequestFieldValueError(
            REQUEST_COMMAND_FIELD,
            REQUEST_COMMAND_EXPECTATION,
        )

    return command_tuple


def validate_delegated_command_path(command: object) -> tuple[str, ...]:
    command_tuple = validate_command_path(command)
    command_index = 0
    sanitized_command: list[str] = []

    while command_index < len(command_tuple):
        part = command_tuple[command_index]
        if not part.startswith("-"):
            break

        if part in ALLOWED_DTS_CLI_OPTIONS:
            sanitized_command.append(part)
            command_index += 1
            continue

        if part == "--profile":
            if command_index + 1 >= len(command_tuple):
                break
            profile_name = validate_pattern_value(
                command_tuple[command_index + 1],
                PROFILE_NAME_PATTERN,
                option_name="--profile",
                description="a simple profile name",
            )
            sanitized_command.extend([part, profile_name])
            command_index += 2
            continue

        if part.startswith("--profile=") and part != "--profile=":
            profile_name = validate_pattern_value(
                part[len("--profile=") :],
                PROFILE_NAME_PATTERN,
                option_name="--profile",
                description="a simple profile name",
            )
            sanitized_command.append(f"--profile={profile_name}")
            command_index += 1
            continue

        break

    delegated_command = command_tuple[command_index:]
    if delegated_command in ALLOWED_DELEGATED_DTS_COMMANDS:
        sanitized_command.extend(delegated_command)
        return tuple(sanitized_command)

    allowed_commands = [
        f"'{' '.join(command_parts)}'"
        for command_parts in ALLOWED_DELEGATED_DTS_COMMANDS
    ]
    allowed_description = ", ".join(allowed_commands)
    expected = (
        "a permitted delegated dts command "
        f"(optional global flags plus one of {allowed_description})"
    )
    raise RequestFieldValueError(REQUEST_COMMAND_FIELD, expected)


def delegated_command_key(command: tuple[str, ...]) -> tuple[str, ...]:
    command_index = 0
    while command_index < len(command):
        part = command[command_index]
        if not part.startswith("-"):
            break
        if part in ALLOWED_DTS_CLI_OPTIONS:
            command_index += 1
            continue
        if part == "--profile":
            command_index += 2
            continue
        if part.startswith("--profile=") and part != "--profile=":
            command_index += 1
            continue
        break
    return command[command_index:]


def validate_pattern_value(
    value: str,
    pattern: re.Pattern[str],
    *,
    option_name: str,
    description: str,
) -> str:
    if pattern.fullmatch(value) is None:
        raise invalid_option_value_error(option_name, description)
    return value


def validate_hostname_or_ip(value: str, *, option_name: str) -> str:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        stripped_value = value.rstrip(".")
        if not stripped_value:
            raise invalid_hostname_or_ip_error(option_name) from None
        labels = stripped_value.split(".")
        for label in labels:
            if not label:
                raise invalid_hostname_or_ip_error(option_name) from None
            if len(label) > HOST_LABEL_MAX_LENGTH:
                raise invalid_hostname_or_ip_error(option_name) from None
            if label.startswith("-") or label.endswith("-"):
                raise invalid_hostname_or_ip_error(option_name) from None
            if HOST_LABEL_PATTERN.fullmatch(label) is None:
                raise invalid_hostname_or_ip_error(option_name) from None
    return value


def validate_integer_option(
    value: str,
    *,
    option_name: str,
    minimum: int,
    maximum: int,
) -> str:
    try:
        integer_value = int(value)
    except ValueError as error:
        raise invalid_option_value_error(option_name, "an integer") from error

    if integer_value < minimum or integer_value > maximum:
        description = f"between {minimum} and {maximum}"
        raise invalid_option_value_error(option_name, description)
    return str(integer_value)


def read_option_value(
    argv: list[str],
    index: int,
    *,
    short_option: str | None = None,
    long_option: str,
) -> tuple[str | None, int]:
    arg = argv[index]
    if short_option is not None and arg == short_option:
        if index + 1 >= len(argv):
            raise missing_option_value_error(short_option)
        return argv[index + 1], 2
    if arg == long_option:
        if index + 1 >= len(argv):
            raise missing_option_value_error(long_option)
        return argv[index + 1], 2
    option_prefix = f"{long_option}="
    if arg.startswith(option_prefix):
        value = arg[len(option_prefix) :]
        if not value:
            raise missing_option_value_error(long_option)
        return value, 1
    return None, 0


def require_option_value(value: str | None, *, option_name: str) -> str:
    if value is None:
        raise missing_option_value_error(option_name)
    return value


def validate_renderer_binary_relative_parts(
    value: str,
    *,
    option_name: str = "--renderer-binary",
) -> tuple[str, ...]:
    value_posix_path = PurePosixPath(value)
    sanitized_parts: list[str] = []

    for part in value_posix_path.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            message = (
                f"{option_name} must stay within the delegated workspace."
            )
            raise delegated_argument_error(message)
        sanitized_parts.append(part)

    if not sanitized_parts:
        message = (
            f"{option_name} must stay within the delegated workspace."
        )
        raise delegated_argument_error(message)

    return tuple(sanitized_parts)


def map_renderer_binary_path(
    value: str,
    *,
    host_cwd: str,
    container_root: str,
    host_root: str,
    option_name: str = "--renderer-binary",
) -> str:
    if value.startswith("~"):
        message = (
            f"{option_name} must stay within the delegated workspace."
        )
        raise delegated_argument_error(message)

    value_posix_path = PurePosixPath(value)
    if value_posix_path.is_absolute():
        return map_container_path(value, container_root, host_root)

    host_cwd_path = Path(host_cwd)
    host_root_path = Path(host_root)
    resolved_host_root_path = host_root_path.resolve(strict=True)
    relative_parts = validate_renderer_binary_relative_parts(
        value,
        option_name=option_name,
    )
    candidate_path = host_cwd_path.joinpath(*relative_parts)
    try:
        resolved_candidate_path = candidate_path.resolve(strict=True)
    except FileNotFoundError as error:
        raise HostMappedPathNotFoundError(value) from error
    ensure_path_is_within_host_root(
        value,
        resolved_candidate_path,
        resolved_host_root_path,
    )
    return str(resolved_candidate_path)


def sanitize_viewer_argv(
    command: tuple[str, ...],
    argv: list[str],
) -> list[str]:
    sanitized: list[str] = []
    robot_name: str | None = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in VIEWER_BOOLEAN_ARGS:
            sanitized.append(arg)
            index += 1
            continue
        if arg.startswith("-"):
            detail = f"unsupported option {arg!r}"
            raise invalid_delegated_arguments_error(command, detail)
        if robot_name is not None:
            detail = "expected a single robot hostname or IP address"
            raise invalid_delegated_arguments_error(command, detail)
        robot_name = validate_hostname_or_ip(arg, option_name="robot")
        sanitized.append(robot_name)
        index += 1

    if robot_name is None:
        detail = "missing robot hostname or IP address"
        raise invalid_delegated_arguments_error(command, detail)
    return sanitized


def sanitize_init_sd_card_argv(  # noqa: C901, PLR0912, PLR0915
    command: tuple[str, ...],
    argv: list[str],
    *,
    boolean_args: set[str] | None = None,
    allow_steps: bool = True,
    command_name: str = "init_sd_card",
) -> list[str]:
    if boolean_args is None:
        boolean_args = INIT_SD_CARD_BOOLEAN_ARGS
    sanitized: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]

        if allow_steps:
            value, consumed = read_option_value(argv, index, long_option="--steps")
            if consumed:
                value = require_option_value(value, option_name="--steps")
                steps = validate_init_sd_card_step_list(
                    value,
                    option_name="--steps",
                )
                sanitized.extend(["--steps", steps])
                index += consumed
                continue

            value, consumed = read_option_value(
                argv,
                index,
                long_option="--no-steps",
            )
            if consumed:
                value = require_option_value(value, option_name="--no-steps")
                steps = validate_init_sd_card_step_list(
                    value,
                    option_name="--no-steps",
                )
                sanitized.extend(["--no-steps", steps])
                index += consumed
                continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--hostname",
        )
        if consumed:
            value = require_option_value(value, option_name="--hostname")
            hostname = validate_single_line_text(
                value,
                option_name="--hostname",
            )
            sanitized.extend(["--hostname", hostname])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--device",
        )
        if consumed:
            value = require_option_value(value, option_name="--device")
            device = validate_pattern_value(
                value,
                INIT_SD_CARD_DEVICE_PATTERN,
                option_name="--device",
                description="a /dev/... device path",
            )
            sanitized.extend(["--device", device])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--country",
        )
        if consumed:
            value = require_option_value(value, option_name="--country")
            country = validate_pattern_value(
                value,
                COUNTRY_CODE_PATTERN,
                option_name="--country",
                description="a 2-letter country code",
            )
            sanitized.extend(["--country", country])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--wifi",
        )
        if consumed:
            value = require_option_value(value, option_name="--wifi")
            wifi = validate_single_line_text(value, option_name="--wifi")
            sanitized.extend(["--wifi", wifi])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--type",
        )
        if consumed:
            value = require_option_value(value, option_name="--type")
            robot_type = validate_pattern_value(
                value,
                INIT_SD_CARD_IDENTIFIER_PATTERN,
                option_name="--type",
                description="a robot type identifier",
            )
            sanitized.extend(["--type", robot_type])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--configuration",
        )
        if consumed:
            value = require_option_value(value, option_name="--configuration")
            configuration = validate_pattern_value(
                value,
                INIT_SD_CARD_IDENTIFIER_PATTERN,
                option_name="--configuration",
                description="a robot configuration identifier",
            )
            sanitized.extend(["--configuration", configuration])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-S",
            long_option="--size",
        )
        if consumed:
            value = require_option_value(value, option_name="--size")
            size = validate_integer_option(
                value,
                option_name="--size",
                minimum=1,
                maximum=1024,
            )
            sanitized.extend(["--size", size])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--version",
        )
        if consumed:
            value = require_option_value(value, option_name="--version")
            version = validate_pattern_value(
                value,
                VERSION_PATTERN,
                option_name="--version",
                description="an alphanumeric version identifier",
            )
            sanitized.extend(["--version", version])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--placeholders-version",
        )
        if consumed:
            value = require_option_value(
                value,
                option_name="--placeholders-version",
            )
            version = validate_pattern_value(
                value,
                VERSION_PATTERN,
                option_name="--placeholders-version",
                description="an alphanumeric version identifier",
            )
            sanitized.extend(["--placeholders-version", version])
            index += consumed
            continue

        if arg in boolean_args:
            sanitized.append(arg)
            index += 1
            continue

        if arg in {"--gui", "--image", "--workdir"}:
            detail = f"{arg} is not supported in delegated {command_name} runs"
            raise invalid_delegated_arguments_error(command, detail)

        if arg.startswith("-"):
            detail = f"unsupported option {arg!r}"
            raise invalid_delegated_arguments_error(command, detail)

        detail = f"unexpected positional argument {arg!r}"
        raise invalid_delegated_arguments_error(command, detail)

    return sanitized


def sanitize_matrix_run_argv(  # noqa: C901, PLR0912, PLR0915
    command: tuple[str, ...],
    argv: list[str],
    *,
    host_cwd: str,
    container_root: str,
    host_root: str,
) -> list[str]:
    sanitized: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]

        if arg.split("=", 1)[0] == "--profiler-level":
            value, consumed = read_option_value(
                argv,
                index,
                long_option="--profiler-level",
            )
            value = require_option_value(value, option_name="--profiler-level")
            if value not in {"counters", "timeline"}:
                message = "--profiler-level requires counters or timeline."
                raise delegated_argument_error(message)
            if "--profiler-level" in sanitized:
                message = "--profiler-level must be specified only once."
                raise delegated_argument_error(message)
            sanitized.extend(["--profiler-level", value])
            index += consumed
            continue

        if arg.split("=", 1)[0] == "--profiler-report-interval":
            value, consumed = read_option_value(
                argv,
                index,
                long_option="--profiler-report-interval",
            )
            value = require_option_value(
                value, option_name="--profiler-report-interval",
            )
            interval = validate_integer_option(
                value, option_name="--profiler-report-interval",
                minimum=1, maximum=2_147_483_647,
            )
            if "--profiler-report-interval" in sanitized:
                message = (
                    "--profiler-report-interval must be specified only once."
                )
                raise delegated_argument_error(message)
            sanitized.extend(["--profiler-report-interval", interval])
            index += consumed
            continue

        trace_option = arg.split("=", 1)[0]
        if trace_option == "--trace-performance-state":
            value, consumed = read_option_value(
                argv, index, long_option=trace_option,
            )
            value = require_option_value(value, option_name=trace_option)
            if value not in MATRIX_TRACE_PERFORMANCE_STATES:
                raise option_must_be_one_of_error(
                    trace_option, MATRIX_TRACE_PERFORMANCE_STATES,
                )
            if trace_option in sanitized:
                message = f"{trace_option} must be specified only once."
                raise delegated_argument_error(message)
            sanitized.extend([trace_option, value])
            index += consumed
            continue

        if trace_option == "--trace-template":
            value, consumed = read_option_value(
                argv, index, long_option=trace_option,
            )
            value = require_option_value(value, option_name=trace_option)
            if trace_option in sanitized:
                message = f"{trace_option} must be specified only once."
                raise delegated_argument_error(message)
            template = map_renderer_binary_path(
                value,
                host_cwd=host_cwd,
                container_root=container_root,
                host_root=host_root,
                option_name=trace_option,
            )
            template_path = Path(template)
            if (
                template_path.suffix != ".tracetemplate"
                or not template_path.is_file()
            ):
                message = (
                    "--trace-template requires an existing "
                    ".tracetemplate file."
                )
                raise delegated_argument_error(message)
            sanitized.extend([trace_option, template])
            index += consumed
            continue

        if trace_option in MATRIX_TRACE_OPTION_LIMITS:
            value, consumed = read_option_value(
                argv, index, long_option=trace_option,
            )
            value = require_option_value(value, option_name=trace_option)
            minimum, maximum = MATRIX_TRACE_OPTION_LIMITS[trace_option]
            limit = validate_integer_option(
                value, option_name=trace_option, minimum=minimum,
                maximum=maximum,
            )
            if trace_option in sanitized:
                message = f"{trace_option} must be specified only once."
                raise delegated_argument_error(message)
            if limit == "0":
                message = (
                    f"{trace_option} requires -1 or a positive "
                    "bounded integer, once."
                )
                raise delegated_argument_error(message)
            sanitized.extend([trace_option, limit])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-v",
            long_option="--version",
        )
        if consumed:
            value = require_option_value(value, option_name="--version")
            version = validate_pattern_value(
                value,
                VERSION_PATTERN,
                option_name="--version",
                description="an alphanumeric version identifier",
            )
            sanitized.extend(["--version", version])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--target-frame-rate",
        )
        if consumed:
            value = require_option_value(
                value,
                option_name="--target-frame-rate",
            )
            target_frame_rate = validate_integer_option(
                value,
                option_name="--target-frame-rate",
                minimum=-1,
                maximum=MAX_TARGET_FRAME_RATE,
            )
            sanitized.extend(["--target-frame-rate", target_frame_rate])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--renderer-binary",
        )
        if consumed:
            value = require_option_value(
                value,
                option_name="--renderer-binary",
            )
            renderer_binary = map_renderer_binary_path(
                value,
                host_cwd=host_cwd,
                container_root=container_root,
                host_root=host_root,
            )
            sanitized.extend(["--renderer-binary", renderer_binary])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-e",
            long_option="--engine",
        )
        if consumed:
            value = require_option_value(value, option_name="--engine")
            validate_hostname_or_ip(value, option_name="--engine")
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-ep",
            long_option="--engine-control-port",
        )
        if consumed:
            value = require_option_value(
                value,
                option_name="--engine-control-port",
            )
            control_port = validate_integer_option(
                value,
                option_name="--engine-control-port",
                minimum=1,
                maximum=MAX_PORT_NUMBER,
            )
            sanitized.extend(["--engine-control-port", control_port])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-ewp",
            long_option="--engine-ws-control-port",
        )
        if consumed:
            value = require_option_value(
                value,
                option_name="--engine-ws-control-port",
            )
            websocket_port = validate_integer_option(
                value,
                option_name="--engine-ws-control-port",
                minimum=1,
                maximum=MAX_PORT_NUMBER,
            )
            sanitized.extend(["--engine-ws-control-port", websocket_port])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--port-offset",
        )
        if consumed:
            value = require_option_value(value, option_name="--port-offset")
            port_offset = validate_integer_option(
                value,
                option_name="--port-offset",
                minimum=0,
                maximum=MAX_PORT_NUMBER,
            )
            sanitized.extend(["--port-offset", port_offset])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-r",
            long_option="--renderer-id",
        )
        if consumed:
            value = require_option_value(value, option_name="--renderer-id")
            renderer_id = validate_integer_option(
                value,
                option_name="--renderer-id",
                minimum=0,
                maximum=MAX_RENDERER_ID,
            )
            sanitized.extend(["--renderer-id", renderer_id])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-k",
            long_option="--renderer-key",
        )
        if consumed:
            value = require_option_value(value, option_name="--renderer-key")
            renderer_key = validate_pattern_value(
                value,
                SAFE_TOKEN_PATTERN,
                option_name="--renderer-key",
                description="a token-like renderer key",
            )
            sanitized.extend(["--renderer-key", renderer_key])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-os",
            long_option="--os-family",
        )
        if consumed:
            if value not in OS_FAMILY_VALUES:
                option_name = "--os-family"
                raise option_must_be_one_of_error(
                    option_name,
                    OS_FAMILY_VALUES,
                )
            sanitized.extend(["--os-family", value])
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--environments",
        )
        if consumed:
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-dt" if arg == "-dt" else "-t",
            long_option="--delta-t",
        )
        if consumed:
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--shm-path",
        )
        if consumed:
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--engine-name",
        )
        if consumed:
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            short_option="-m",
            long_option="--map",
        )
        if consumed:
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--host",
        )
        if consumed:
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--port",
        )
        if consumed:
            index += consumed
            continue

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--xvfb-args",
        )
        if consumed:
            option_name = "--xvfb-args"
            raise option_not_permitted_error(option_name)

        value, consumed = read_option_value(
            argv,
            index,
            long_option="--container-image",
        )
        if consumed:
            option_name = "--container-image"
            raise option_not_permitted_error(option_name)

        if arg == "--link":
            if index + 2 >= len(argv):
                message = "--link requires exactly two values."
                raise delegated_argument_error(message)
            index += 3
            continue

        if arg in MATRIX_BOOLEAN_ARG_MAP:
            sanitized.append(MATRIX_BOOLEAN_ARG_MAP[arg])
            index += 1
            continue

        if arg in MATRIX_IGNORED_FLAGS:
            index += 1
            continue

        if arg in {"--browser", "--local", "--xvfb"}:
            raise option_not_permitted_error(arg)

        if arg.startswith("-"):
            detail = f"unsupported option {arg!r}"
            raise invalid_delegated_arguments_error(command, detail)
        detail = f"unexpected positional argument {arg!r}"
        raise invalid_delegated_arguments_error(command, detail)

    if (
        "--profiler-level" in sanitized
        and "--profiler" not in sanitized
        and "--live-profiler" not in sanitized
    ):
        message = "--profiler-level requires --profiler or --live-profiler."
        raise delegated_argument_error(message)
    reporting_controls = {
        "--profiler-memory", "--profiler-no-table",
        "--profiler-report-interval",
    }
    if (
        reporting_controls.intersection(sanitized)
        and "--live-profiler" not in sanitized
    ):
        message = (
            "Profiler memory and reporting options require --live-profiler."
        )
        raise delegated_argument_error(message)
    trace_controls = {
        "--trace-duration", "--trace-window", "--trace-export",
        "--trace-start-session", "--trace-template",
        "--trace-performance-state", "--trace-waiting-threads",
        "--trace-kernel-callstacks", "--trace-context-switch-sampling",
    }
    if trace_controls.intersection(sanitized) and "--trace" not in sanitized:
        message = "Trace control options require --trace."
        raise delegated_argument_error(message)
    if (
        "--trace-start-session" in sanitized
        and "--live-profiler" not in sanitized
    ):
        message = "--trace-start-session requires --live-profiler."
        raise delegated_argument_error(message)
    if "--trace-performance-state" in sanitized:
        state = sanitized[sanitized.index("--trace-performance-state") + 1]
        if state != "default" and "--trace-template" not in sanitized:
            message = (
                "A non-default --trace-performance-state requires "
                "--trace-template saved with that state in Instruments."
            )
            raise delegated_argument_error(message)
    return sanitized


def split_unity_staging_args(
    operation: str, args: list[str],
) -> tuple[list[str], list[str]]:
    staging_args = []
    if args and (
        args[0] == "--build-to-probe" or args[0].startswith("--host-output=")
    ):
        flag = args[0]
        if operation != "build":
            option_name = flag.partition("=")[0]
            raise option_not_permitted_error(option_name)
        staging_args.append(flag)
        if (
            flag.startswith("--host-output=")
            and len(args) > 1
            and args[1].startswith("--replace-host-output=")
        ):
            staging_args.append(args[1])
    build_args = args[len(staging_args):]
    for arg in build_args:
        option_name = arg.partition("=")[0]
        if option_name in {
            "--output", "--host-output", "--build-to-probe",
            "--probe-host-output", "--replace-host-output",
        }:
            raise option_not_permitted_error(option_name)
    return staging_args, build_args


def unity_devel_command(
    command: tuple[str, ...], argv: list[str], cwd: str,
) -> list[str]:
    if (
        len(argv) < 4
        or argv[0] != "--expected-commit"
        or argv[2] != "--workspace-probe"
    ):
        message = "Unity delegation requires an expected commit and a checkout marker."
        raise delegated_argument_error(message)
    commit, probe = argv[1], argv[3]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        message = "--expected-commit must be a full lowercase Git commit SHA."
        raise delegated_argument_error(message)
    if not re.fullmatch(r"dts-unity-[a-z0-9_-]{1,64}", probe):
        message = "--workspace-probe is not a valid checkout marker."
        raise delegated_argument_error(message)

    path = PurePosixPath(cwd)
    if (
        path.anchor != "/" or len(path.parts) < 2 or ".." in path.parts
        or "\x00" in cwd or str(path) != cwd
    ):
        message = f"Unity delegation requires an absolute container checkout path, not {cwd!r}."
        raise delegated_argument_error(message)

    operation = delegated_command_key(command)[-1]
    args = argv[4:]
    staging = [sys.executable, "-I", str(SCRIPT_DIR / "unity_staging.py")]
    option = "--probe-host-output"
    if args and args[0].startswith(f"{option}="):
        if operation != "build":
            raise option_not_permitted_error(option)
        if len(args) != 1:
            detail = "--probe-host-output does not take Unity arguments"
            raise invalid_delegated_arguments_error(command, detail)
        return [
            *staging, "probe-host-output", "--",
            args[0].partition("=")[2],
        ]

    staging_args, build_args = split_unity_staging_args(operation, args)
    return [
        *staging, "run", *staging_args, cwd, probe, commit, operation,
        resolve_dts_executable(), *command, *build_args,
    ]


def sanitize_ml_workload_argv(
    command: tuple[str, ...],
    argv: list[str],
) -> list[str]:
    if delegated_command_key(command) == ("ml", "view"):
        flags = argv[1:]
        if flags[-2:-1] == ["--os-family"]:
            os_family = flags[-1]
            flags = flags[:-2]
            if (
                os_family not in {"linux", "macos", "windows"}
                or "--browser" in flags
            ):
                message = (
                    "ML Viewer --os-family must be linux, macos or windows, "
                    "and cannot be used with --browser."
                )
                raise delegated_argument_error(message)
        allowed = VIEWER_FRONTEND_BOOLEAN_ARGS | {"--browser", "--no-wait"}
        unique = set(flags)
        if (
            argv[:1] == ["--frontend"]
            and len(unique) == len(flags)
            and unique <= allowed
        ):
            return argv
        message = (
            "Only the ML Viewer frontend can run on the host, "
            "without an artifact path or backend options."
        )
        raise delegated_argument_error(message)
    options = argv
    if command == ("ml", "benchmark") and options[-2:] == ["--output", "-"]:
        options = options[:-2]
    if options[-1:] == ["--verbose"]:
        options = options[:-1]
    match command, options:
        case (
            ("ml", "smoke" | "test" | "benchmark"),
            ["--device", "cuda" | "mps" | "xpu"],
        ):
            return argv
        case (
            ("ml", "benchmark"),
            ["--compare", "--device", "cuda" | "mps" | "xpu"],
        ):
            return argv
        case (
            ("ml", "test" | "benchmark"),
            [algorithm, "--device", "cuda" | "mps" | "xpu"],
        ) if ML_ALGORITHM_PATTERN.fullmatch(algorithm):
            return argv
    message = (
        "Only ML smoke, test and Gymnasium benchmark workloads can be "
        "delegated with --device cuda, mps or xpu. A delegated benchmark "
        "can use '--output -', not a host file path."
    )
    raise delegated_argument_error(message)


def sanitize_delegated_command_argv(
    command: tuple[str, ...],
    argv: list[str],
    *,
    host_cwd: str,
    container_root: str,
    host_root: str,
) -> list[str]:
    command_key = delegated_command_key(command)
    if command_key[:1] == ("ml",):
        return sanitize_ml_workload_argv(command, argv)
    if command_key == ("matrix", "capture"):
        return sanitize_matrix_capture_argv(command, argv)
    if command_key == ("matrix", "run"):
        return sanitize_matrix_run_argv(
            command,
            argv,
            host_cwd=host_cwd,
            container_root=container_root,
            host_root=host_root,
        )
    if command_key in (("init_sd_card",), ("sd_card", "init")):
        return sanitize_init_sd_card_argv(
            command,
            argv,
            command_name="sd_card init",
        )
    if command_key == ("sd_card", "update"):
        return sanitize_init_sd_card_argv(
            command,
            argv,
            boolean_args=SD_CARD_UPDATE_BOOLEAN_ARGS,
            allow_steps=False,
            command_name="sd_card update",
        )
    return sanitize_viewer_argv(command, argv)


def sanitize_matrix_capture_argv(  # noqa: C901, PLR0912, PLR0915
    command: tuple[str, ...], argv: list[str],
) -> list[str]:
    sanitized: list[str] = []
    seen: set[str] = set()
    booleans = {"--check", "--profile", "--verbose"}
    integer_options = {"--pid": 1, "--device": 0, "--boundary": 1}
    value_options = {
        *integer_options, "--version", "--input", "--profile-execution",
        "--browse", "--inspect", "--fetch",
    }
    index = 0
    node_count = 0
    while index < len(argv):
        option = argv[index].split("=", 1)[0]
        if (
            option in seen
            and option not in {"--browse", "--inspect", "--fetch"}
        ):
            message = f"{option} must be specified only once."
            raise delegated_argument_error(message)
        if option in booleans and argv[index] == option:
            sanitized.append(option)
            index += 1
        elif option in value_options:
            value, consumed = read_option_value(
                argv, index, long_option=option,
            )
            value = require_option_value(value, option_name=option)
            if option in integer_options:
                value = validate_integer_option(
                    value, option_name=option,
                    minimum=integer_options[option], maximum=2_147_483_647,
                )
            elif option == "--version":
                validate_pattern_value(
                    value, VERSION_PATTERN, option_name=option,
                    description="a simple installed version identifier",
                )
            elif option == "--input":
                if value != "input.gputrace":
                    message = (
                        "--input must use the request-owned staged trace."
                    )
                    raise delegated_argument_error(message)
            elif option == "--profile-execution":
                if value not in MATRIX_CAPTURE_EXECUTIONS:
                    raise option_must_be_one_of_error(
                        option, MATRIX_CAPTURE_EXECUTIONS,
                    )
            else:
                node_count += 1
                if (
                    not MATRIX_CAPTURE_NODE_PATTERN.fullmatch(value)
                    or any(part in (".", "..") for part in value.split("/"))
                    or node_count > MATRIX_CAPTURE_MAX_NODES
                ):
                    message = "Invalid or excessive gpudebug inspection paths."
                    raise delegated_argument_error(message)
            sanitized.extend([option, value])
            index += consumed
        else:
            detail = f"unsupported capture option {argv[index]!r}"
            raise invalid_delegated_arguments_error(command, detail)
        seen.add(option)
    if "--profile" in seen and "--input" not in seen:
        message = "--profile requires a staged --input trace."
        raise delegated_argument_error(message)
    if "--profile-execution" in seen and "--profile" not in seen:
        message = "--profile-execution requires --profile."
        raise delegated_argument_error(message)
    if "--input" in seen and seen.intersection(
        {"--pid", "--boundary", "--version"},
    ):
        message = (
            "--input cannot be combined with live Renderer target options."
        )
        raise delegated_argument_error(message)
    if (
        "--input" in seen and "--device" in sanitized
        and sanitized[sanitized.index("--device") + 1] != "0"
    ):
        message = "--device is only valid for a live capture."
        raise delegated_argument_error(message)
    if "--check" in seen and seen.intersection(
        {
            "--input", "--profile", "--browse", "--inspect", "--fetch",
            "--pid", "--boundary", "--version",
        },
    ):
        message = (
            "--check cannot be combined with trace analysis "
            "or live target options."
        )
        raise delegated_argument_error(message)
    return sanitized


def prepare_capture_output(
    argv: list[str], config: argparse.Namespace, request_id: str | None,
) -> str:
    if request_id is None or config.requests_dir is None:
        message = "Metal capture requires the shared request queue."
        raise delegated_argument_error(message)
    if sys.platform != "darwin":
        message = "Metal capture requires a macOS host."
        raise delegated_argument_error(message)
    directory = request_path_for_suffix(
        Path(config.requests_dir), request_id, ".capture-artifacts",
    )
    if directory.is_symlink():
        message = "Capture artifacts cannot be symbolic links."
        raise delegated_argument_error(message)
    directory.mkdir(mode=0o700, exist_ok=True)
    if "--input" in argv:
        source = directory / "input.gputrace"
        if source.is_symlink() or not source.is_dir():
            message = "The request-owned staged GPU trace is missing."
            raise delegated_argument_error(message)
        argv[argv.index("--input") + 1] = str(source)
    output = directory / "result"
    if (
        output.exists() or output.is_symlink()
        or (directory / "complete").exists()
    ):
        message = "Refusing to overwrite Metal capture artifacts."
        raise delegated_argument_error(message)
    return str(output)


def prepare_trace_output(
    argv: list[str],
    config: argparse.Namespace,
    request_id: str | None,
) -> str:
    if request_id is None or config.requests_dir is None:
        message = "--trace requires the shared request queue for retrieval."
        raise delegated_argument_error(message)
    if sys.platform != "darwin":
        message = "--trace requires a macOS host with Xcode Instruments."
        raise delegated_argument_error(message)
    duration = (
        int(argv[argv.index("--trace-duration") + 1])
        if "--trace-duration" in argv else 30
    )
    window = (
        int(argv[argv.index("--trace-window") + 1])
        if "--trace-window" in argv else min(10, duration)
    )
    if duration > 0 and window > duration:
        message = "--trace-window cannot exceed --trace-duration."
        raise delegated_argument_error(message)
    artifact_directory = request_path_for_suffix(
        Path(config.requests_dir), request_id, ".trace-artifacts",
    )
    artifact_directory.mkdir(mode=0o700)
    return str(artifact_directory / "renderer.trace")


def resolve_ml_checkout(
    host_root: Path,
    configured: str | None,
    subcommand: str,
) -> str:
    job = f"dts ml {subcommand}"
    if configured:
        checkout = (host_root / Path(configured).expanduser()).resolve()
    else:
        checkout = (host_root / "duckietown-shell-commands").resolve()
        ensure_path_is_within_host_root(job, checkout, host_root)
    command = (checkout / "ml" / subcommand / "command.py").resolve()
    ensure_path_is_within_host_root(job, command, checkout)
    if not command.is_file():
        message = f"Host command checkout {checkout} lacks {job}."
        raise delegated_argument_error(message)
    return str(checkout)


def resolve_delegated_context(
    command_key: tuple[str, ...],
    cwd: str,
    forwarded_env: dict[str, object],
    config: argparse.Namespace,
) -> tuple[str, dict[str, str]]:
    accelerator_workload = command_key in ML_ACCELERATOR_COMMANDS
    if accelerator_workload:
        # Use the runner's own directory and command checkout.
        cwd = config.container_root
        forwarded_env = {}
    host_cwd = map_container_path(cwd, config.container_root, config.host_root)
    if not Path(host_cwd).is_dir():
        raise HostWorkingDirectoryError(host_cwd)
    child_env = build_child_environment(forwarded_env)
    if accelerator_workload:
        child_env["DTSHELL_COMMANDS"] = resolve_ml_checkout(
            Path(host_cwd), child_env.get("DTSHELL_COMMANDS"), command_key[1],
        )
    return host_cwd, child_env


def parse_request_payload(
    payload: object,
    config: argparse.Namespace,
    *,
    request_id: str | None = None,
) -> tuple[list[str], str, dict[str, str], bool]:
    if not isinstance(payload, dict):
        raise RequestFieldTypeError(REQUEST_ENV_FIELD, REQUEST_ENV_EXPECTATION)

    command = payload.get("command")
    argv = payload.get("argv", [])
    cwd = payload.get("cwd")
    forwarded_env = payload.get("env", {})

    if not isinstance(argv, list):
        raise RequestFieldTypeError(
            REQUEST_ARGV_FIELD,
            REQUEST_ARGV_EXPECTATION,
        )
    if not all(isinstance(arg, str) for arg in argv):
        raise RequestFieldTypeError(
            REQUEST_ARGV_FIELD,
            REQUEST_ARGV_EXPECTATION,
        )
    if not isinstance(cwd, str):
        raise RequestFieldTypeError(REQUEST_CWD_FIELD, REQUEST_CWD_EXPECTATION)
    if not cwd:
        raise RequestFieldValueError(
            REQUEST_CWD_FIELD,
            REQUEST_CWD_EXPECTATION,
        )
    if not isinstance(forwarded_env, dict):
        raise RequestFieldTypeError(REQUEST_ENV_FIELD, REQUEST_ENV_EXPECTATION)

    command_path = validate_delegated_command_path(command)
    command_key = delegated_command_key(command_path)
    if command_key in UNITY_DEVEL_COMMANDS:
        child_env = build_child_environment(forwarded_env)
        command_list = unity_devel_command(command_path, argv, cwd)
        return command_list, config.host_root, child_env, False

    host_cwd, child_env = resolve_delegated_context(
        command_key, cwd, forwarded_env, config,
    )
    mapped_argv = sanitize_delegated_command_argv(
        command_path,
        argv,
        host_cwd=host_cwd,
        container_root=config.container_root,
        host_root=config.host_root,
    )
    if command_key == ("matrix", "capture"):
        child_env[HOST_RUNNER_CAPTURE_OUTPUT_ENV] = prepare_capture_output(
            mapped_argv, config, request_id,
        )
    if command_key == ("matrix", "run") and "--trace" in mapped_argv:
        child_env[HOST_RUNNER_TRACE_OUTPUT_ENV] = prepare_trace_output(
            mapped_argv, config, request_id,
        )
    command_list = [resolve_dts_executable(), *command_path, *mapped_argv]
    emit_launch_context = "--verbose" in mapped_argv or "-vv" in mapped_argv
    return command_list, host_cwd, child_env, emit_launch_context


class FileStreamWriter:

    def __init__(self, stream_path: Path) -> None:
        self._stream_path = stream_path
        self._chunk_index = 0
        self._pending = bytearray()

    def write(self, data: bytes) -> None:
        self._pending.extend(data)

    def flush(self) -> None:
        if not self._pending:
            return
        chunk_name = (
            f"{self._stream_path.name}."
            f"{self._chunk_index:08d}"
            f"{STREAM_CHUNK_FILE_SUFFIX}"
        )
        chunk_path = self._stream_path.with_name(chunk_name)
        temporary_id = uuid.uuid4()
        temporary_path = chunk_path.with_name(
            f"{chunk_name}.{temporary_id.hex}.tmp",
        )
        try:
            with open_chunk_file_for_write(temporary_path) as stream:
                stream.write(self._pending)
                stream.flush()
                file_descriptor = stream.fileno()
                os.fsync(file_descriptor)
            ensure_request_artifact_is_not_symlink(chunk_path)
            temporary_path.replace(chunk_path)
        finally:
            temporary_path.unlink(missing_ok=True)
        self._chunk_index += 1
        self._pending.clear()
        directory_fd: int | None = None
        try:
            nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
            directory_fd = os.open(
                self._stream_path.parent,
                os.O_RDONLY | nofollow_flag,
            )
            os.fsync(directory_fd)
        except OSError:
            pass
        finally:
            if directory_fd is not None:
                os.close(directory_fd)

    def close(self) -> None:
        self.flush()


def validate_request_id(request_id: str) -> str:
    if REQUEST_ID_PATTERN.fullmatch(request_id) is None:
        raise invalid_request_id_error(request_id)
    return request_id


def ensure_request_artifact_is_not_symlink(request_path: Path) -> None:
    if request_path.is_symlink():
        raise symlinked_request_artifact_error(request_path.name)


def request_path_for_suffix(
    requests_dir: Path,
    request_id: str,
    suffix: str,
) -> Path:
    validated_request_id = validate_request_id(request_id)
    return requests_dir / f"{validated_request_id}{suffix}"


def open_chunk_file_for_write(chunk_path: Path) -> BinaryIO:
    flags = os.O_CREAT | os.O_TRUNC | os.O_WRONLY
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    file_descriptor = os.open(chunk_path, flags | nofollow_flag, 0o600)
    return os.fdopen(file_descriptor, "wb")


def read_request_payload_text(request_path: Path) -> str:
    flags = os.O_RDONLY
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    file_descriptor = os.open(request_path, flags | nofollow_flag)
    with os.fdopen(file_descriptor, "r", encoding="utf-8") as request_stream:
        return request_stream.read()


def cancel_request_is_signaled(cancel_path: Path) -> bool:
    try:
        cancel_path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError:
        return False

    return not cancel_path.is_symlink()


def request_heartbeat_is_stale(
    heartbeat_path: Path,
    *,
    stale_after_seconds: float = REQUEST_HEARTBEAT_STALE_SECONDS,
) -> bool:
    try:
        heartbeat_stat = heartbeat_path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError:
        return True

    if heartbeat_path.is_symlink():
        return True

    heartbeat_mtime = heartbeat_stat.st_mtime
    heartbeat_age = time.time() - heartbeat_mtime
    return heartbeat_age > stale_after_seconds


def signal_process_group(
    process: ManagedProcess,
    signal_number: int,
) -> bool:
    if os.name != "posix" or process.pid <= 0:
        return False
    # Both launch paths create a process group with this PID, and the
    # group can outlive its leader.
    try:
        os.killpg(process.pid, signal_number)
    except ProcessLookupError:
        return False
    except PermissionError:
        if signal_number == 0:
            return True
        raise
    return True


def wait_for_job_shutdown(
    process: ManagedProcess, timeout: float,
) -> bool:
    deadline = time.monotonic() + timeout
    while process.poll() is None or signal_process_group(process, 0):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def request_process_shutdown(
    process: ManagedProcess,
    input_stream: IO[str] | None = None,
    *,
    interrupt_grace: float = PROCESS_WAIT_TIMEOUT_SECONDS,
) -> None:
    leader_running = process.poll() is None
    if not leader_running and not signal_process_group(process, 0):
        return

    if input_stream is not None and leader_running:
        with suppress(BrokenPipeError, OSError, ValueError):
            input_stream.write("\x03")
            input_stream.flush()

        if wait_for_job_shutdown(
            process, PROCESS_INTERRUPT_INPUT_GRACE_SECONDS,
        ):
            return

    if (
        not signal_process_group(process, signal.SIGINT)
        and process.poll() is None
    ):
        with suppress(ProcessLookupError, ValueError):
            process.send_signal(signal.SIGINT)

    if wait_for_job_shutdown(process, interrupt_grace):
        return
    if (
        not signal_process_group(process, signal.SIGTERM)
        and process.poll() is None
    ):
        with suppress(ProcessLookupError):
            process.terminate()

    if wait_for_job_shutdown(process, PROCESS_WAIT_TIMEOUT_SECONDS):
        return
    group_killed = os.name == "posix" and signal_process_group(
        process, signal.SIGKILL,
    )
    if not group_killed and process.poll() is None:
        with suppress(ProcessLookupError):
            process.kill()
    process.wait()


def watch_for_cancellation(  # noqa: PLR0913
    process: ManagedProcess,
    cancel_path: Path,
    heartbeat_path: Path,
    input_stream: IO[str] | None,
    *,
    finished: threading.Event,
    trace_finish_timeout: int | None = None,
) -> None:
    interrupt_grace = PROCESS_WAIT_TIMEOUT_SECONDS
    if trace_finish_timeout is not None:
        interrupt_grace = trace_finish_timeout + 5
        input_stream = None
    while True:
        if cancel_request_is_signaled(cancel_path):
            request_process_shutdown(
                process, input_stream, interrupt_grace=interrupt_grace,
            )
            return
        if request_heartbeat_is_stale(heartbeat_path):
            stale_message = (
                "Host runner request heartbeat went stale for "
                f"{heartbeat_path.name}; stopping child."
            )
            write_line(sys.stderr, stale_message)
            request_process_shutdown(
                process, input_stream, interrupt_grace=interrupt_grace,
            )
            return
        if finished.is_set():
            return
        finished.wait(REQUEST_CONTROL_POLL_INTERVAL_SECONDS)


def process_request_file(
    request_id: str,
    requests_dir: Path,
    config: argparse.Namespace,
) -> None:
    processing_path = request_path_for_suffix(
        requests_dir,
        request_id,
        PROCESSING_FILE_SUFFIX,
    )
    stream_path = request_path_for_suffix(
        requests_dir,
        request_id,
        STREAM_FILE_SUFFIX,
    )
    cancel_path = request_path_for_suffix(
        requests_dir,
        request_id,
        CANCEL_FILE_SUFFIX,
    )
    heartbeat_path = request_path_for_suffix(
        requests_dir,
        request_id,
        HEARTBEAT_FILE_SUFFIX,
    )

    writer = FileStreamWriter(stream_path)
    try:
        payload_text = read_request_payload_text(processing_path)
        payload = json.loads(payload_text)
        (
            command,
            host_cwd,
            child_env,
            emit_launch_context,
        ) = parse_request_payload(payload, config, request_id=request_id)
        stream_process_output(
            command,
            host_cwd,
            child_env,
            writer,
            requests_dir=requests_dir,
            request_id=request_id,
            cancel_path=cancel_path,
            heartbeat_path=heartbeat_path,
            emit_launch_context=emit_launch_context,
        )
    except Exception as error:  # noqa: BLE001
        error_message = f"Host runner request failed: {error}\n"
        write_encoded(writer, error_message)
        exit_code_message = f"{HOST_RUNNER_EXIT_CODE_PREFIX}1\n"
        write_encoded(writer, exit_code_message)
        writer.flush()
    finally:
        writer.close()
        processing_path.unlink(missing_ok=True)
        cancel_path.unlink(missing_ok=True)
        heartbeat_path.unlink(missing_ok=True)
        cleanup_request_input_artifacts(requests_dir, request_id)


def start_request_processor(
    request_id: str,
    requests_dir: Path,
    config: argparse.Namespace,
) -> None:
    worker_id = uuid.uuid4()
    worker_suffix = worker_id.hex[:8]
    worker_name = f"host-runner-request-{worker_suffix}"
    request_thread = threading.Thread(
        target=process_request_file,
        args=(request_id, requests_dir, config),
        daemon=True,
        name=worker_name,
    )
    request_thread.start()


def serve_request_directory(
    config: argparse.Namespace,
    status: RequestWatcherStatus,
) -> None:
    if config.requests_dir is None:
        return

    requests_dir = Path(config.requests_dir)
    requests_dir.mkdir(parents=True, exist_ok=True)
    watch_message = (
        f"Host runner watching requests dir {requests_dir}"
    )
    write_line(sys.stderr, watch_message)

    while True:
        status.heartbeat()
        try:
            request_paths = sorted(
                candidate.name for candidate in requests_dir.iterdir()
            )
            for request_name in request_paths:
                if not request_name.endswith(REQUEST_FILE_SUFFIX):
                    continue
                try:
                    request_id = validate_request_id(
                        request_name[: -len(REQUEST_FILE_SUFFIX)],
                    )
                except RequestQueuePathError as error:
                    message = f"Host runner rejected request artifact: {error}"
                    write_line(sys.stderr, message)
                    continue

                request_path = request_path_for_suffix(
                    requests_dir,
                    request_id,
                    REQUEST_FILE_SUFFIX,
                )
                ensure_request_artifact_is_not_symlink(request_path)
                claimed_path = request_path_for_suffix(
                    requests_dir,
                    request_id,
                    PROCESSING_FILE_SUFFIX,
                )
                try:
                    request_path.rename(claimed_path)
                except FileNotFoundError:
                    continue
                except OSError:
                    continue

                claim_message = (
                    f"Host runner claimed request "
                    f"{claimed_path.name}"
                )
                write_line(sys.stderr, claim_message)
                start_request_processor(request_id, requests_dir, config)
        except Exception as error:  # noqa: BLE001
            failure_message = (
                f"Host runner request watcher failed: {error}"
            )
            write_line(sys.stderr, failure_message)

        status.heartbeat()
        time.sleep(0.1)


def stream_process_output(  # noqa: C901, PLR0912, PLR0913, PLR0915
    command: Iterable[str],
    cwd: str,
    env: dict[str, str],
    wfile: ByteWriter,
    *,
    requests_dir: Path | None = None,
    request_id: str | None = None,
    cancel_path: Path | None = None,
    heartbeat_path: Path | None = None,
    client_connection: socket.socket | None = None,
    emit_launch_context: bool = False,
) -> None:
    command_list = list(command)
    if emit_launch_context:
        cwd_message = f"[host-runner] cwd: {cwd}\n"
        write_encoded(wfile, cwd_message)
        dtshell_commands = env.get("DTSHELL_COMMANDS")
        if dtshell_commands:
            commands_message = (
                "[host-runner] DTSHELL_COMMANDS="
                f"{dtshell_commands}\n"
            )
            write_encoded(wfile, commands_message)
        exec_message = "[host-runner] exec: delegated host-side process\n"
        write_encoded(wfile, exec_message)
        wfile.flush()

    if cancel_path is not None and cancel_request_is_signaled(cancel_path):
        exit_code_message = f"{HOST_RUNNER_EXIT_CODE_PREFIX}130\n"
        write_encoded(wfile, exit_code_message)
        wfile.flush()
        return
    if heartbeat_path is not None and request_heartbeat_is_stale(
        heartbeat_path,
    ):
        exit_code_message = f"{HOST_RUNNER_EXIT_CODE_PREFIX}130\n"
        write_encoded(wfile, exit_code_message)
        wfile.flush()
        return

    try:
        process, stdout_stream, stdin_stream = start_streamed_process(
            command_list,
            cwd,
            env,
        )
    except OSError as error:
        launch_error_message = f"Failed to launch host-side process: {error}\n"
        write_encoded(wfile, launch_error_message)
        exit_code_message = f"{HOST_RUNNER_EXIT_CODE_PREFIX}127\n"
        write_encoded(wfile, exit_code_message)
        wfile.flush()
        return

    cancellation_thread: threading.Thread | None = None
    finished = threading.Event()
    if cancel_path is not None and heartbeat_path is not None:
        trace_finish_timeout: int | None = None
        if HOST_RUNNER_TRACE_OUTPUT_ENV in env:
            trace_finish_timeout = TRACE_FINALIZE_TIMEOUT_SECONDS
            if "--trace-export" in command_list:
                trace_finish_timeout += 2 * TRACE_EXPORT_TIMEOUT_SECONDS
        cancellation_thread = threading.Thread(
            target=watch_for_cancellation,
            args=(process, cancel_path, heartbeat_path, stdin_stream),
            kwargs={
                "finished": finished,
                "trace_finish_timeout": trace_finish_timeout,
            },
            daemon=True,
            name=f"host-runner-cancel-{process.pid}",
        )
        cancellation_thread.start()

    input_thread: threading.Thread | None = None
    if (
        requests_dir is not None
        and request_id is not None
        and stdin_stream is not None
    ):
        input_thread = threading.Thread(
            target=forward_request_input,
            args=(process, stdin_stream, requests_dir, request_id),
            daemon=True,
            name=f"host-runner-stdin-{process.pid}",
        )
        input_thread.start()

    output_eof = False
    try:
        while True:
            if client_connection is not None and http_client_disconnected(
                client_connection,
            ):
                request_process_shutdown(process)
                return
            if not output_eof and stream_has_data_ready(
                stdout_stream,
                timeout=REQUEST_CONTROL_POLL_INTERVAL_SECONDS,
            ):
                segment = read_stream_segment(stdout_stream)
                if segment:
                    write_encoded(wfile, segment)
                    wfile.flush()
                    continue
                output_eof = True
            if process.poll() is not None:
                break
            if output_eof:
                time.sleep(REQUEST_CONTROL_POLL_INTERVAL_SECONDS)
    except ConnectionError:
        if client_connection is None:
            raise
        request_process_shutdown(process)
        return
    finally:
        if cancellation_thread is not None:
            finished.set()
            cancellation_thread.join()
        stdout_stream.close()
        if input_thread is not None:
            input_thread.join(timeout=0.2)
        if stdin_stream is not None:
            with suppress(BrokenPipeError, OSError, ValueError):
                stdin_stream.close()

    return_code = process.wait()
    exit_code_message = f"{HOST_RUNNER_EXIT_CODE_PREFIX}{return_code}\n"
    try:
        write_encoded(wfile, exit_code_message)
        wfile.flush()
    except ConnectionError:
        if client_connection is None:
            raise


def make_handler(
    config: argparse.Namespace,
) -> type[BaseHTTPRequestHandler]:
    class HostRunnerHandler(BaseHTTPRequestHandler):

        def do_GET(self) -> None:
            request_path = self.path.rstrip("/")
            if request_path == "/healthz":
                request_watcher_healthy, health_message = (
                    request_watcher_ready(config)
                )
                if not request_watcher_healthy:
                    self.send_response(503)
                    self.send_header(
                        "Content-Type",
                        "text/plain; charset=utf-8",
                    )
                    self.end_headers()
                    write_encoded(self.wfile, health_message)
                    self.wfile.flush()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(HOST_RUNNER_HEALTH_RESPONSE)
                self.wfile.flush()
                return

            self.send_error(404, "Not found")

        def do_POST(self) -> None:
            request_path = self.path.rstrip("/")
            if request_path != "/run":
                self.send_error(404, "Not found")
                return

            if config.token is not None:
                expected = f"Bearer {config.token}"
                authorization_header = self.headers.get("Authorization")
                if authorization_header != expected:
                    self.send_error(403, "Forbidden")
                    return

            try:
                content_length_value = self.headers.get("Content-Length", "0")
                content_length = int(content_length_value)
                payload_bytes = self.rfile.read(content_length)
                payload_text = payload_bytes.decode()
                payload = json.loads(payload_text)
                (
                    command,
                    host_cwd,
                    child_env,
                    emit_launch_context,
                ) = parse_request_payload(payload, config)
            except (TypeError, ValueError) as error:
                error_message = str(error)
                self.send_error(400, error_message)
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            stream_process_output(
                command,
                host_cwd,
                child_env,
                self.wfile,
                client_connection=self.connection,
                emit_launch_context=emit_launch_context,
            )

        def log_message(
            self,
            message_format: str,
            *args: object,
        ) -> None:
            message = message_format % args
            prefix = "host-runner: "
            write_line(sys.stderr, prefix + message)

    return HostRunnerHandler


def request_watcher_ready(config: argparse.Namespace) -> tuple[bool, str]:
    if config.requests_dir is None:
        return True, ""

    status = getattr(config, "request_watcher_status", None)
    if not isinstance(status, RequestWatcherStatus):
        return False, "Host runner request watcher status is unavailable."

    watcher_alive, heartbeat_age = status.snapshot()
    if not watcher_alive:
        return False, "Host runner request watcher is not running."

    if heartbeat_age > REQUEST_WATCHER_HEARTBEAT_TIMEOUT_SECONDS:
        return (
            False,
            "Host runner request watcher heartbeat is stale after "
            f"{heartbeat_age:.1f}s.",
        )

    return True, ""


def launch_request_watcher(
    config: argparse.Namespace,
    status: RequestWatcherStatus,
) -> None:
    watcher_id = uuid.uuid4()
    watcher_suffix = watcher_id.hex[:8]
    thread_name = f"host-runner-file-{watcher_suffix}"
    request_thread = threading.Thread(
        target=serve_request_directory,
        args=(config, status),
        daemon=True,
        name=thread_name,
    )
    request_thread.start()
    status.record_thread(request_thread)


def supervise_request_watcher(
    config: argparse.Namespace,
    status: RequestWatcherStatus,
) -> None:
    stale_warning_emitted = False

    while True:
        watcher_alive, heartbeat_age = status.snapshot()
        if not watcher_alive:
            write_line(
                sys.stderr,
                "Host runner request watcher stopped; restarting.",
            )
            launch_request_watcher(config, status)
            stale_warning_emitted = False
        elif heartbeat_age > REQUEST_WATCHER_HEARTBEAT_TIMEOUT_SECONDS:
            if not stale_warning_emitted:
                stall_message = (
                    "Host runner request watcher heartbeat is stale after "
                    f"{heartbeat_age:.1f}s."
                )
                write_line(sys.stderr, stall_message)
                stale_warning_emitted = True
        else:
            stale_warning_emitted = False

        time.sleep(REQUEST_WATCHER_SUPERVISOR_INTERVAL_SECONDS)


def start_request_watcher(config: argparse.Namespace) -> RequestWatcherStatus:
    status = RequestWatcherStatus()
    launch_request_watcher(config, status)

    supervisor_id = uuid.uuid4()
    supervisor_suffix = supervisor_id.hex[:8]
    thread_name = f"host-runner-watchdog-{supervisor_suffix}"
    supervisor_thread = threading.Thread(
        target=supervise_request_watcher,
        args=(config, status),
        daemon=True,
        name=thread_name,
    )
    supervisor_thread.start()

    return status


def main() -> int:
    args = parse_args()
    host_root_path = Path(args.host_root).expanduser()
    if not host_root_path.is_dir():
        raise HostRootNotFoundError(args.host_root)
    host_root_path = host_root_path.resolve(strict=True)
    args.host_root = str(host_root_path)

    if args.requests_dir is not None:
        ensure_default_requests_dir(args.requests_dir)
        DEFAULT_REQUESTS_DIR_PATH.mkdir(parents=True, exist_ok=True)
        requests_dir_path = DEFAULT_REQUESTS_DIR_PATH.resolve(strict=True)
        args.requests_dir = str(requests_dir_path)

    is_loopback_listener = args.listen_host in LOOPBACK_LISTEN_HOSTS
    if args.token is None and not is_loopback_listener:
        raise ListenerConfigurationError

    if args.requests_dir is not None:
        requests_dir_path = Path(args.requests_dir)
        requests_dir_path.mkdir(parents=True, exist_ok=True)
        request_watcher_status = start_request_watcher(args)
        args.request_watcher_status = request_watcher_status

    handler = make_handler(args)
    server = ThreadingHTTPServer(
        (args.listen_host, args.listen_port),
        handler,
    )
    listen_message = (
        "Host runner listening on "
        f"http://{args.listen_host}:{args.listen_port}/run"
        f" with requests dir {args.requests_dir}"
    )
    write_line(sys.stdout, listen_message)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()

    return 0


if __name__ == "__main__":
    exit_code = main()
    raise SystemExit(exit_code)
