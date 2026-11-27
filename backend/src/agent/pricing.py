"""Token 定价模块 - Stage 8 Iteration Token 统计

基于阿里云百炼（DashScope）2026年5月官方定价。
单位：元/百万 Token（CNY / 1M tokens）

模型使用说明：
- qwen-turbo：轻量高速，适合简单问答、文本分类（高频调用场景）
- qwen-plus：企业长上下文，适合日常开发、内容生成、多轮对话（默认）
- qwen3.5-plus：多模态性价比款，支持文本+图像+视频（中等复杂度）
- qwen3.6-plus：旗舰预览版，适合复杂推理（高成本）
"""

from dataclasses import dataclass


@dataclass
class ModelPricing:
    """单个模型的定价信息"""
    input_price_per_m: float  # 输入：元/百万 Token
    output_price_per_m: float  # 输出：元/百万 Token
    description: str = ""


# 阿里云百炼 2026年5月 官方定价表（元/百万 Token）
# 参考：https://bailian.console.aliyun.com
MODEL_PRICING: dict[str, ModelPricing] = {
    # Turbo 系列（轻量高速）
    "qwen-turbo": ModelPricing(
        input_price_per_m=0.3,
        output_price_per_m=0.6,
        description="轻量高速，适合简单问答、高频调用",
    ),
    "qwen3.5-turbo": ModelPricing(
        input_price_per_m=0.3,
        output_price_per_m=0.6,
        description="Qwen3.5 Turbo，同等价格更高性能",
    ),
    "qwen3-turbo": ModelPricing(
        input_price_per_m=0.3,
        output_price_per_m=0.6,
        description="Qwen3 Turbo，最新轻量版",
    ),

    # Plus 系列（均衡性价比）
    "qwen-plus": ModelPricing(
        input_price_per_m=0.8,
        output_price_per_m=2.0,
        description="企业长上下文，适合日常开发、内容生成（默认模型）",
    ),
    "qwen3.5-plus": ModelPricing(
        input_price_per_m=0.8,
        output_price_per_m=4.8,
        description="多模态性价比，支持文本+图像+视频",
    ),
    "qwen3.6-plus": ModelPricing(
        input_price_per_m=2.0,
        output_price_per_m=12.0,
        description="旗舰预览版，复杂推理任务",
    ),
    "qwen3.7-plus": ModelPricing(
        input_price_per_m=2.0,
        output_price_per_m=12.0,
        description="最新预览版，复杂推理任务（qwen3.6-plus 升级）",
    ),

    # Max 系列（旗舰）
    "qwen-max": ModelPricing(
        input_price_per_m=2.4,
        output_price_per_m=9.6,
        description="旗舰稳定版，适合高精度任务",
    ),
    "qwen3-max": ModelPricing(
        input_price_per_m=2.5,
        output_price_per_m=10.0,
        description="Qwen3 旗舰版，复杂推理（≤32K）",
    ),

    # Long 系列（超长文档）
    "qwen-long": ModelPricing(
        input_price_per_m=0.5,
        output_price_per_m=2.0,
        description="超长文档专用，低成本长文本",
    ),

    # Flash 系列（极低成本）
    "qwen3.5-flash": ModelPricing(
        input_price_per_m=0.2,
        output_price_per_m=0.0,
        description="极低成本，适合批量离线处理",
    ),
}


def get_model_pricing(model_id: str) -> ModelPricing:
    """获取模型的定价信息

    Args:
        model_id: 模型 ID（如 "qwen-plus", "qwen-turbo"）

    Returns:
        ModelPricing 对象（未知模型返回 qwen-plus 默认价）
    """
    model_lower = model_id.lower()
    if model_lower in MODEL_PRICING:
        return MODEL_PRICING[model_lower]

    # 模糊匹配（处理带版本号后缀的情况）
    for key, pricing in MODEL_PRICING.items():
        if key in model_lower or model_lower in key:
            return pricing

    # 未知模型，返回 qwen-plus 默认价
    return MODEL_PRICING["qwen-plus"]


def calc_cost(
    input_tokens: int,
    output_tokens: int,
    model_id: str,
) -> float:
    """计算单次 LLM 调用的费用（美元）

    阿里云定价单位是 元/百万 Token，1元 ≈ 0.14 美元

    Args:
        input_tokens: 输入 Token 数
        output_tokens: 输出 Token 数
        model_id: 模型 ID

    Returns:
        费用（美元）
    """
    pricing = get_model_pricing(model_id)

    CNY_TO_USD = 0.14  # 近似汇率

    input_cost_cny = (input_tokens / 1_000_000) * pricing.input_price_per_m
    output_cost_cny = (output_tokens / 1_000_000) * pricing.output_price_per_m

    total_cny = input_cost_cny + output_cost_cny
    return round(total_cny * CNY_TO_USD, 6)


def calc_cost_cny(
    input_tokens: int,
    output_tokens: int,
    model_id: str,
) -> float:
    """计算单次 LLM 调用的费用（元）

    Args:
        input_tokens: 输入 Token 数
        output_tokens: 输出 Token 数
        model_id: 模型 ID

    Returns:
        费用（元）
    """
    pricing = get_model_pricing(model_id)
    input_cost = (input_tokens / 1_000_000) * pricing.input_price_per_m
    output_cost = (output_tokens / 1_000_000) * pricing.output_price_per_m
    return round(input_cost + output_cost, 6)
