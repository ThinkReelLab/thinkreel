# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""sandbox backend request/response models"""
from dataclasses import dataclass
from typing import Optional

from deepagents.backends.protocol import FileUploadResponse as DeepAgentsFileUploadResponse
from pydantic import BaseModel


class TosMountPoint(BaseModel):
    mount_tos_bucket: str
    mount_tos_path: str
    mount_local_path: str

@dataclass
class FileUploadResponse(DeepAgentsFileUploadResponse):
    """file upload response"""
    path: str
    error: Optional[str] = None
    size: int = 0
