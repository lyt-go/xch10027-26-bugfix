"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

注册顺序很重要：带固定前缀/多段路径的专用路由（linkage、analysis、stats）
必须排在通用资源路由之前——资源路由的 ``GET /api/{module}/{entry_id}``
把 entry_id 声明为 int，若先注册会吞掉 ``/api/analysis/...`` 这类两段路径并返回 422。
"""
from app.routers import linkage, analysis, stats, resource

ROUTERS = [linkage, analysis, stats, resource]
