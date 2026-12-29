from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PureWindowsPath
import re

from .safety import BridgeError, absolute, read_bytes, strict_json

TOKEN = re.compile(r"[a-f0-9]{32}\Z")
BRIDGE_TAG = "bruecke-10.1-v1.4.1"
BRIDGE_RELEASE = BRIDGE_TAG.rsplit("-v", 1)[1]
BRIDGE_COMMIT = "8c2bb6e2c5db7970f802b82b6f575e0ce07cd614"
BRIDGE_IMPLEMENTATION_VERSION = "10.1-rc15"
SUPPORTED_BRIDGE_VERSIONS = ("9.2", "9.3", BRIDGE_IMPLEMENTATION_VERSION)


@dataclass(frozen=True)
class Config:
    bridge_root: Path
    session: str
    project_key: str
    project_name: str
    project_type: str
    project_path: str
    process_id: int
    started_utc: str
    output_root: Path
    input_roots: tuple[Path, ...]
    timeout_seconds: int = 20
    implementation_version: str = BRIDGE_IMPLEMENTATION_VERSION

    def __post_init__(self):
        if self.implementation_version not in SUPPORTED_BRIDGE_VERSIONS:
            raise BridgeError("unsupported-bridge-implementation")
        # Mirror the macro initializer's .NET Framework / MAX_PATH restriction.
        if len(str(self.bridge_root).encode("utf-16-le")) // 2 > 130:
            raise BridgeError("bridge-root-too-long")
        for value in (self.project_key, self.project_name, self.project_path, self.started_utc):
            if not isinstance(value, str) or not value.strip() or "\ufffd" in value:
                raise BridgeError("invalid-project-binding")
            if any(not (ord(c) in (9, 10, 13) or 0x20 <= ord(c) <= 0xD7FF
                        or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF) for c in value):
                raise BridgeError("invalid-project-binding")
        if not isinstance(self.session, str) or not TOKEN.fullmatch(self.session):
            raise BridgeError("invalid-session")
        if self.project_type not in ("DesktopSQLite", "DesktopCloud"):
            raise BridgeError("invalid-project-type")
        if self.project_type == "DesktopCloud":
            if not re.fullmatch(r"cloud:[a-z][a-z0-9]{30,60}", self.project_path):
                raise BridgeError("invalid-cloud-identity")
        elif not PureWindowsPath(self.project_path).is_absolute():
            raise BridgeError("invalid-local-identity")
        if type(self.process_id) is not int or self.process_id <= 0:
            raise BridgeError("invalid-process-id")
        try:
            stamp = datetime.fromisoformat(self.started_utc.replace("Z", "+00:00"))
            if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
                raise ValueError()
        except ValueError as exc:
            raise BridgeError("invalid-start-time") from exc
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 120:
            raise BridgeError("invalid-timeout")
        for directory in (self.bridge_root, self.output_root, *self.input_roots):
            if not isinstance(directory, Path) or not directory.is_absolute() or not directory.is_dir():
                raise BridgeError("configured-root-must-exist")
            if directory.resolve() != directory:
                raise BridgeError("configured-root-must-be-canonical")
        if self.output_root.is_relative_to(self.bridge_root) or self.bridge_root.is_relative_to(self.output_root):
            raise BridgeError("output-root-overlaps-bridge")

    @classmethod
    def load(cls, path: Path) -> Config:
        data = strict_json(read_bytes(path, 64 * 1024))
        required = {"schema", "bridge_root", "session", "project_key", "project_name", "project_type",
                    "project_path", "process_id", "started_utc", "output_root", "input_roots"}
        if (not isinstance(data, dict) or set(data) - required - {"timeout_seconds", "implementation_version"}
                or required - set(data) or type(data.get("schema")) is not int or data["schema"] != 1
                or not isinstance(data["input_roots"], list)):
            raise BridgeError("invalid-config-schema")
        data.pop("schema")
        data["bridge_root"] = absolute(data["bridge_root"])
        data["output_root"] = absolute(data["output_root"])
        data["input_roots"] = tuple(absolute(p) for p in data["input_roots"])
        return cls(**data)

    def same_project(self, value: str) -> bool:
        if self.project_type == "DesktopCloud":
            return value == self.project_path
        return PureWindowsPath(value) == PureWindowsPath(self.project_path)

    def word_project(self, value: str) -> str:
        """The project named by a Word binding. Citavi writes "CloudProjectKey=...; ProjectName=..." for cloud projects."""
        if self.project_type == "DesktopCloud" and value.startswith("CloudProjectKey="):
            keys = [part.strip().removeprefix("CloudProjectKey=").strip() for part in value.split(";")
                    if part.strip().startswith("CloudProjectKey=")]
            if len(keys) == 1:  # Two keys name no project.
                return keys[0]
        return value

    def same_snapshot_project(self, value: str) -> bool:
        if self.project_type == "DesktopCloud":
            return value in (self.project_path, self.project_path[6:])
        return self.same_project(value)
