# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""Request bodies of the catena HTTP API."""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ManifestIn(BaseModel):
    """A manifest by path (on this machine) or as YAML text."""
    path: Optional[str] = None
    yaml: Optional[str] = None
    base_dir: Optional[str] = Field(None, description="folder scripts are relative to (with yaml)")
    cluster: Optional[str] = Field(None, description="cluster profile instead of the manifest's")
    lux_root: Optional[str] = None


class RunIn(ManifestIn):
    run_id: Optional[str] = None


class GraphIn(BaseModel):
    graph: Dict[str, Any]


class SessionIn(BaseModel):
    cluster: str
    folder: Optional[str] = Field(None, description="folder code-server opens (default: work_dir or home)")
    partition: Optional[str] = None
    cpus: int = 2
    memory: str = '4G'
    hours: float = 4
    modules: List[str] = []
    account: Optional[str] = None


