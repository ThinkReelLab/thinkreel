# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from pathlib import Path
from fastapi.responses import FileResponse, JSONResponse

STATIC = Path(__file__).resolve().parents[2] / "static"


def register(router, service, runtime):
    @router.get("/", include_in_schema=False)
    def index():
        # The entry point points to hashed assets and must revalidate after a build.
        return FileResponse(STATIC / "index.html", media_type="text/html", headers={"Cache-Control": "no-cache"})

    @router.post(
        "/health",
        summary="健康检查",
        description="返回运行模式与 Worker 就绪状态；启动中、存储重试或 Worker 停止时返回 503。",
    )
    def health():
        worker = service.worker
        healthy = worker.healthy()
        return JSONResponse(
            {"status": "ok" if healthy else "unavailable", "mode": service.settings.mode,
             "worker": "leased", "worker_ready": healthy, "error": worker.error,
             "background_errors": worker.background_errors},
            status_code=200 if healthy else 503,
        )
