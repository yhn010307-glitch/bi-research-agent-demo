"""BI_Agent package.

Directory structure:
- agent/   : Agent core modules (research, prompts, retry, config)
- api/     : API routes
- db/      : Database layer (models, CRUD)
- memory/  : Memory system
- services/: Service layer (search)
- utils/   : Utility functions (logging)

使用方式：
    from src.main import app
    from src.agent.research import BIResearchAgent
    from src.db.database import create_session
"""

import os
import sys

# 确保 backend 目录在 Python 路径中
_src_dir = os.path.dirname(os.path.abspath(__file__))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

__version__ = "0.2.0"
