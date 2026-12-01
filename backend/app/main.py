"""施工作业日志台 后端服务入口。

启动：uvicorn app.main:app --host 127.0.0.1 --port 8000
健康检查：GET /api/health
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers import ROUTERS
from app.services import SERVICES
from app.store import store

app = FastAPI(title="施工作业日志台", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/health")
def health() -> dict[str, object]:
    """健康检查：确认服务已经监听、示例数据已经就绪。"""
    return {"ok": True, "app": settings.app_name, "modules": len(SERVICES)}


@app.get("/api/overview")
def overview() -> dict[str, object]:
    """运营概览：把 20 个业务模块的待处理量汇总成看板卡片。

    影像归属交接的 hd_* 领域台账由 /api/handover/* 专用接口读取，
    不计入通用业务模块看板。
    """
    data = store.overview()
    business = {name for name in SERVICES}
    modules = [m for m in data.get("modules", []) if m.get("name") in business]
    cards = [
        {"label": "业务模块", "value": len(modules)},
        {"label": "记录总数", "value": sum(int(m.get("created", 0)) for m in modules)},
        {"label": "待处理", "value": sum(int(m.get("pending", 0)) for m in modules)},
        {"label": "异常量", "value": sum(int(m.get("abnormal", 0)) for m in modules)},
    ]
    return {"cards": cards, "modules": modules}


# 资源路由含 /api/{module}，必须放在 health / overview 之后注册，
# 否则固定路径会被动态路径抢先匹配。
for module in ROUTERS:
    app.include_router(module.router)
