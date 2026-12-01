"""[DEPRECATED] 此模块已废弃，将在下个版本移除。

新代码请使用 app.ingest 模块。
旧流水线（pipeline）仅供 jobs.py 兼容使用，新导入请通过 ingest 模块。

stage 顺序与归属见 PLANNING.md 第 6 节。
"""
import warnings

warnings.warn(
    "pipeline 模块已废弃，请使用 app.ingest",
    DeprecationWarning,
    stacklevel=2,
)
