"""Model-facing excerpt cleanup from STORM utils.remove_citations (MIT).

Pinned source: fb951af7744dab086e34962e9bc6fe878e145f83. Keep the archived
original intact; its bibliography numbers are not this report's numbers.
"""
import re


def strip_source_citations(text: str) -> str:
    # Upstream handles single and comma-separated numbers. The range variant
    # adapts the same rule to the ranges accepted by BI_Agent's citation parser.
    return re.sub(r"\[\d+(?:\s*[-–—,，]\s*\d+)*\]", "", text)
