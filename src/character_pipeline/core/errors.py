"""Standardized exception hierarchy and CLI exit-code mapping.

Exit codes: 0 success, 1 pipeline/validation failure, 2 CLI/config/usage error.
"""
from __future__ import annotations


class PipelineError(RuntimeError):
    exit_code = 1


class CliUsageError(ValueError, PipelineError):
    exit_code = 2


class ConfigValidationError(ValueError, PipelineError):
    exit_code = 2


class SourceAnalysisError(PipelineError):
    exit_code = 1


class ToolExecutionError(PipelineError):
    exit_code = 1


class PipelineStageError(PipelineError):
    exit_code = 1


class ValidationFailedError(PipelineError):
    exit_code = 1


def cli_exit_code(exc: BaseException) -> int:
    if isinstance(exc, (CliUsageError, ConfigValidationError)):
        return 2
    if isinstance(exc, PipelineError):
        return int(getattr(exc, 'exit_code', 1))
    return 1
