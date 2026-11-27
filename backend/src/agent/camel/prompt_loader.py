"""沙箱专用 Prompt 加载器（v1.0，串行安全版）

⚠️ 约束：本模块在沙箱评测时运行于 **严格串行** 环境。
- 沙箱 stage_11_runner 脚本确保 topic 1 → 2 → 3 → 4 → 5 串行执行
- 任何修改 YAML 的操作必须在两次 run 之间（不在并发运行中）

如果未来需要并发加载（生产化），需要：
  - 方案 A：标准库 functools.cache（Python 3.9+，线程安全）
  - 方案 B：外部进程隔离（每个 Worker 进程加载一次）
  - 方案 C：引入 cachetools.TTLCache 替换本实现

沙箱阶段锁死串行，本实现为最简版（单 dict + mtime，无锁，无 lru_cache）。

v1.1 增强（Stage 15 LLM Judge 需求）：
  - 新增 ``subdir`` 参数：允许加载非 camel 目录的 prompt（如 evaluation/judge）
  - 保持完全向后兼容：旧调用 ``load_prompt("reviewer")`` 不变
"""
from pathlib import Path
from typing import Optional

import yaml

# 沙箱兼容层：CAMEL prompt 目录 = backend/src/agent/camel/prompts/
_THIS_DIR = Path(__file__).parent
_DEFAULT_PROMPTS_DIR = _THIS_DIR / "prompts"

# 简单 mtime 缓存（沙箱串行安全）
# key = "subdir:name"（如 "camel:reviewer" / "evaluation:judge_base"）
# value = 加载后的 template 字符串
_template_cache: dict[str, str] = {}
_mtime_cache: dict[str, float] = {}


def _cache_key(subdir: str, name: str) -> str:
    """构造缓存 key（避免 camel:reviewer 与 evaluation:reviewer 冲突）"""
    return f"{subdir}:{name}"


def load_prompt(name: str, force_reload: bool = False, subdir: str = "camel") -> str:
    """加载指定名称的 Prompt YAML 模板

    Args:
        name: Prompt 名称（不含 .yaml 后缀），如 "reviewer" / "author" / "judge_base"
        force_reload: 强制重新加载（绕过 mtime 缓存）
        subdir: 子目录（相对 src/agent/），默认 "camel"（向后兼容）
                其它取值："evaluation"（LLM Judge 模块用）

    Returns:
        YAML 文件中 ``template`` 字段的内容（完整 prompt 字符串）

    Raises:
        FileNotFoundError: YAML 文件不存在
        KeyError: YAML 文件缺少 ``template`` 字段
    """
    prompts_dir = _THIS_DIR.parent / subdir / "judge_prompts" if subdir == "evaluation" else _DEFAULT_PROMPTS_DIR
    yaml_path = prompts_dir / f"{name}.yaml"

    if not yaml_path.exists():
        raise FileNotFoundError(
            f"[prompt_loader] YAML not found: {yaml_path}\n"
            f"  可用 prompts ({subdir}): {[p.stem for p in prompts_dir.glob('*.yaml')] if prompts_dir.exists() else '目录不存在'}"
        )

    mtime = yaml_path.stat().st_mtime
    cache_k = _cache_key(subdir, name)
    cached_mtime = _mtime_cache.get(cache_k)
    cached_template = _template_cache.get(cache_k)

    # mtime 未变且未强制重载 → 直接返回缓存
    if not force_reload and cached_mtime == mtime and cached_template is not None:
        return cached_template

    # 重新加载
    with open(yaml_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    if "template" not in data:
        raise KeyError(
            f"[prompt_loader] YAML 文件 {yaml_path} 缺少 'template' 字段\n"
            f"  现有字段: {list(data.keys())}"
        )

    template = data["template"]
    _template_cache[cache_k] = template
    _mtime_cache[cache_k] = mtime
    return template


def load_prompt_meta(name: str, subdir: str = "camel") -> dict:
    """加载 Prompt YAML 的元数据（除 template 外的所有字段）

    Args:
        name: Prompt 名称
        subdir: 子目录（默认 "camel"）

    Returns:
        包含 role / description / version 等元数据的 dict
    """
    prompts_dir = _THIS_DIR.parent / subdir / "judge_prompts" if subdir == "evaluation" else _DEFAULT_PROMPTS_DIR
    yaml_path = prompts_dir / f"{name}.yaml"
    if not yaml_path.exists():
        raise FileNotFoundError(f"[prompt_loader] YAML not found: {yaml_path}")

    with open(yaml_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    meta = {k: v for k, v in data.items() if k != "template"}
    return meta


def clear_cache() -> None:
    """清空 mtime 缓存（用于测试）"""
    _template_cache.clear()
    _mtime_cache.clear()


def list_available_prompts(subdir: str = "camel") -> list[str]:
    """列出所有可用的 Prompt 名称（不含后缀）

    Args:
        subdir: 子目录（默认 "camel"）
    """
    prompts_dir = _THIS_DIR.parent / subdir / "judge_prompts" if subdir == "evaluation" else _DEFAULT_PROMPTS_DIR
    if not prompts_dir.exists():
        return []
    return sorted([p.stem for p in prompts_dir.glob("*.yaml")])


if __name__ == "__main__":
    # 沙箱自检：列出可用 prompts
    for sd in ("camel", "evaluation"):
        prompts = list_available_prompts(subdir=sd)
        print(f"[prompt_loader] 子目录 {sd} 可用 prompts: {prompts}")
        for name in prompts:
            try:
                template = load_prompt(name, subdir=sd)
                print(f"  - {name}: {len(template)} 字符")
            except Exception as e:
                print(f"  - {name}: ❌ {e}")
