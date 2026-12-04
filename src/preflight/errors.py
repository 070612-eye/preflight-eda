"""异常类型。

刻意区分「工具自身出错」与「被检查工程有问题」：
前者抛出，后者只产出 Finding。这样单个检查器失败不会毁掉整份报告。
"""

from __future__ import annotations


class PreflightError(Exception):
    """所有可预期错误的基类。"""


class ProjectParseError(PreflightError):
    """`.eprj3` 工程无法解析（不是合法的工程目录 / 关键文件缺失）。"""


class CliNotAvailableError(PreflightError):
    """找不到 lceda-pro 可执行文件，或编辑器未运行。"""


class InvokeError(PreflightError):
    """`lceda-pro invoke` 返回 ok:false，或返回体不是合法 JSON。"""


class ProviderError(PreflightError):
    """大模型调用失败（网络、鉴权、限流等）。"""


class SchemaError(PreflightError):
    """大模型返回的结构化数据不符合约定 schema。"""


class CheckSkipped(PreflightError):
    """该检查在当前环境下无法执行（例如需要编辑器但编辑器没装）。

    这不是失败，是"跳过"，报告里会明确标注原因，绝不伪装成通过。
    """
