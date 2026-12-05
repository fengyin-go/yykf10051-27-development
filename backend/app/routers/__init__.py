"""业务路由汇总：分幅放行专用路由先于通用资源路由注册，保证字面路径优先匹配。"""
from app.routers import bridge_release, resource

ROUTERS = [bridge_release, resource]
