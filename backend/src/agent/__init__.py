"""Agent 核心模块；请求和配置导入时不加载研究运行环境。"""
from importlib import import_module

__all__ = ["BIResearchAgent", "get_user_friendly_error"]


def __getattr__(name: str):
    # Preserve the existing package exports while keeping pure contracts light.
    if name in __all__:
        value = getattr(import_module(".research", __name__), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
