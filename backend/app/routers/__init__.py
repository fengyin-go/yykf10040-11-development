"""业务路由汇总：通用资源路由按模块 key 分派，影像归属交接走专用领域路由。"""
from app.routers import handover, resource

# 专用路由在前：/api/handover/... 不会被 /api/{module}/{entry_id} 动态路由吞掉。
ROUTERS = [handover, resource]
