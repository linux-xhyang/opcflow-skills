from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

__version__ = "0.1.0"


def version_payload(*, metadata_path: Path | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "build_digest": None,
        "compatibility_manifest_digest": None,
        "config_schema_set_digest": None,
        "core_compatibility": [],
        "dependency_lock_digest": None,
        "interpreter": {
            "implementation": sys.implementation.name,
            "realpath": str(Path(sys.executable).resolve()),
            "version": (
                f"{sys.version_info.major}."
                f"{sys.version_info.minor}."
                f"{sys.version_info.micro}"
            ),
        },
        "name": "herdr-flow",
        "release_kind": "development",
        "schema": "herdr-flow.version@1",
        "source_revision": None,
        "state_formats": {"readable": [], "writable": []},
        "supported_python": ">=3.11,<3.13",
        "version": __version__,
        "wheel_digest": None,
    }
    path = metadata_path or Path(__file__).with_name("_release.json")
    if path.exists():
        record = json.loads(path.read_text(encoding="utf-8"))
        required = {
            "schema",
            "build_digest",
            "compatibility_manifest_digest",
            "config_schema_set_digest",
            "core_compatibility",
            "dependency_lock_digest",
            "release_kind",
            "source_revision",
            "state_formats",
            "wheel_digest",
        }
        if not isinstance(record, dict) or set(record) != required:
            raise ValueError("installed release metadata is invalid")
        if record["schema"] != "herdr-flow.installed-release@1":
            raise ValueError("installed release metadata schema is unsupported")
        for key in required - {"schema"}:
            payload[key] = record[key]
    return payload
