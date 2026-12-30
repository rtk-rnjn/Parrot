# extensions/cc/jinja.py

from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import functools
import re
import secrets
import time
from typing import Any

from jinja2 import StrictUndefined, TemplateSyntaxError, UndefinedError, nodes, pass_eval_context
from jinja2.exceptions import SecurityError
from jinja2.sandbox import ImmutableSandboxedEnvironment
from jinja2.visitor import NodeVisitor

__all__ = [
    "SandboxConfig",
    "SandboxForbiddenSyntax",
    "SandboxInternalError",
    "SandboxMemoryExceeded",
    "SandboxOperatorLimitExceeded",
    "SandboxOutputLimitExceeded",
    "SandboxRenderError",
    "SandboxSecurityViolation",
    "SandboxTemplateRuntimeError",
    "SandboxTemplateSyntaxError",
    "SandboxTimeoutExceeded",
    "TemplateActionError",
    "render_sandboxed",
    "validate_template",
]


class SandboxRenderError(Exception):
    pass


class SandboxTemplateSyntaxError(SandboxRenderError):
    pass


class SandboxSecurityViolationError(SandboxRenderError):
    pass


SandboxSecurityViolation = SandboxSecurityViolationError


class SandboxOutputLimitExceededError(SandboxRenderError):
    pass


SandboxOutputLimitExceeded = SandboxOutputLimitExceededError


class SandboxOperatorLimitExceededError(SandboxRenderError):
    pass


SandboxOperatorLimitExceeded = SandboxOperatorLimitExceededError


class SandboxTimeoutExceededError(SandboxRenderError):
    pass


SandboxTimeoutExceeded = SandboxTimeoutExceededError


class SandboxMemoryExceededError(SandboxRenderError):
    pass


SandboxMemoryExceeded = SandboxMemoryExceededError


class SandboxInternalError(SandboxRenderError):
    pass


class SandboxTemplateRuntimeError(SandboxRenderError):
    pass


class TemplateActionError(SandboxRenderError):
    pass


class SandboxForbiddenSyntaxError(SandboxRenderError):
    def __init__(self, message: str, *, line: int | None = None) -> None:
        super().__init__(message)
        self.line = line


SandboxForbiddenSyntax = SandboxForbiddenSyntaxError


@dataclasses.dataclass(frozen=True)
class SandboxConfig:
    max_output_bytes: int = 256 * 1024
    max_sequence_repeat: int = 10_000
    max_combined_sequence_length: int = 100_000
    max_operand_length: int = 256
    max_int_bits: int = 1024

    allow_power_operator: bool = False
    max_exponent: int = 32
    max_power_base_abs: int = 1_000_000

    wall_timeout_seconds: float = 1.5
    max_loop_steps: int = 20_000
    max_template_chars: int = 100_000
    output_encoding: str = "utf-8"

    def validate(self) -> None:
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value <= 0:
                msg = f"{field.name} must be > 0"
                raise ValueError(msg)


class RestrictedNodeVisitor(NodeVisitor):
    FORBIDDEN_NODES = {  # noqa: RUF012
        nodes.Extends: "extends",
        nodes.Include: "include",
        nodes.Import: "import",
        nodes.FromImport: "from import",
    }

    def generic_visit(self, node: nodes.Node, *args: Any, **kwargs: Any):
        forbidden = self.FORBIDDEN_NODES.get(type(node))
        if forbidden is not None:
            error = f"{forbidden!r} is disabled"
            raise SandboxForbiddenSyntax(error, line=getattr(node, "lineno", None))
        return super().generic_visit(node, *args, **kwargs)


_TICK_NAME = f"_t{secrets.token_hex(6)}"
_BAD_FORMAT = re.compile(r"\{[^{}]*:[^{}]*(?:\d{6,}|\{)")
_PAD_METHODS = frozenset({"center", "ljust", "rjust", "zfill"})
SEQUENCE_TYPES = (str, bytes, tuple, list)
DISABLED_FILTERS = ("center", "indent", "format", "batch", "slice")
DISABLED_GLOBALS = ("lipsum", "cycler", "joiner")


@dataclasses.dataclass
class _Budget:
    deadline: float
    steps: int = 0


_budget: contextvars.ContextVar[_Budget | None] = contextvars.ContextVar("sandbox_budget", default=None)


_SNOWFLAKE = re.compile(r"<(?:@[!&]?|#)(\d{1,20})>|(\d{1,20})")
_DURATION = re.compile(r"(?:\d{1,7}[dhms])+")
_DURATION_PART = re.compile(r"(\d{1,7})([dhms])")
_DURATION_UNITS = (("d", 86_400), ("h", 3_600), ("m", 60), ("s", 1))
MAX_DURATION_SECONDS = 10 * 365 * 86_400
_TIMESTAMP_STYLES = frozenset("tTdDfFR")


def to_snowflake(value: Any) -> int | None:
    """Best-effort conversion of an int, digit string, mention or object with an ``id`` to a Discord ID."""
    value = getattr(value, "id", value)
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        matched_pattern = _SNOWFLAKE.fullmatch(value.strip())
        if matched_pattern is None:
            return None
        value = int(matched_pattern.group(1) or matched_pattern.group(2))
    if isinstance(value, int) and value > 0:
        return value
    return None


def _mention(prefix: str, value: Any) -> str:
    snowflake = to_snowflake(value)
    return "" if snowflake is None else f"<{prefix}{snowflake}>"


def _mention_user(value: Any) -> str:
    return _mention("@", value)


def _mention_role(value: Any) -> str:
    return _mention("@&", value)


def _mention_channel(value: Any) -> str:
    return _mention("#", value)


def _random_int(start: int, stop: int | None = None) -> int:
    """Random integer in ``[start, stop)``; a single argument means ``[0, start)``."""
    if stop is None:
        start, stop = 0, start
    if any(not isinstance(value, int) or isinstance(value, bool) for value in (start, stop)):
        msg = "random_int: arguments must be integers"
        raise TemplateActionError(msg)
    if stop <= start or max(abs(start), abs(stop)) > 10**18:
        msg = "random_int: expected start < stop with values below 10**18"
        raise TemplateActionError(msg)
    return start + secrets.randbelow(stop - start)


def _timestamp() -> int:
    return int(time.time())


def _parse_duration(text: Any) -> int:
    """Turn text like ``1d2h30m`` into seconds. Invalid text gives 0 so user input can't break a template."""
    value = "".join(str(text).split()).lower()
    if len(value) > 64 or _DURATION.fullmatch(value) is None:  # noqa: PLR2004
        return 0
    units = dict(_DURATION_UNITS)
    total = sum(int(amount) * units[unit] for amount, unit in _DURATION_PART.findall(value))
    return min(total, MAX_DURATION_SECONDS)


def _humanize_duration(seconds: Any) -> str:
    try:
        total = min(abs(int(seconds)), MAX_DURATION_SECONDS)
    except (TypeError, ValueError, OverflowError):
        return "0s"
    parts = []
    for label, size in _DURATION_UNITS:
        amount, total = divmod(total, size)
        if amount:
            parts.append(f"{amount}{label}")
    return " ".join(parts) or "0s"


def _discord_time(value: Any, style: str = "R") -> str:
    if style not in _TIMESTAMP_STYLES:
        msg = "discord_time: style must be one of t, T, d, D, f, F, R"
        raise TemplateActionError(msg)
    if value is None:
        return "unknown"
    try:
        seconds = int(value)
    except (TypeError, ValueError, OverflowError):
        return "unknown"
    return f"<t:{seconds}:{style}>"


class HardenedSandboxedEnvironment(ImmutableSandboxedEnvironment):
    intercepted_binops = frozenset({"*", "**", "+", "%"})

    def __init__(self, config: SandboxConfig, **kwargs: Any) -> None:
        super().__init__(undefined=StrictUndefined, **kwargs)
        self._cfg = config
        self.globals[_TICK_NAME] = self._tick
        self.globals["range"] = self._guard_range
        for name in DISABLED_FILTERS:
            self.filters.pop(name, None)
        for name in DISABLED_GLOBALS:
            self.globals.pop(name, None)
        self.filters["replace"] = self._filter_replace
        self.filters["join"] = self._guard_join(self.filters["join"])
        self.globals.update(
            random_int=_random_int,
            timestamp=_timestamp,
            parse_duration=_parse_duration,
            mention_user=_mention_user,
            mention_role=_mention_role,
            mention_channel=_mention_channel,
        )
        self.filters["duration"] = _humanize_duration
        self.filters["discord_time"] = _discord_time

    def _guard_range(self, *args: int) -> range:
        if len(args) not in (1, 2, 3):
            msg = "range expects one to three integer arguments"
            raise SandboxOperatorLimitExceeded(msg)
        if not all(isinstance(value, int) for value in args):
            msg = "range arguments must be integers"
            raise SandboxOperatorLimitExceeded(msg)
        try:
            value = range(*args)
        except (TypeError, ValueError) as error:
            msg = f"range arguments are invalid: {error}"
            raise SandboxOperatorLimitExceeded(msg) from error
        length = len(value)
        if length > self._cfg.max_loop_steps or length > self._cfg.max_combined_sequence_length:
            msg = "range result exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        return value

    def _tick(self) -> None:
        budget = _budget.get()
        if budget is None:
            return
        budget.steps += 1
        if budget.steps > self._cfg.max_loop_steps:
            msg = "template exceeded the loop/macro step limit"
            raise SandboxOperatorLimitExceeded(msg)
        if time.monotonic() > budget.deadline:
            msg = "template took too long to render"
            raise SandboxTimeoutExceeded(msg)

    def _operand_too_long(self, value: Any) -> bool:
        return isinstance(value, SEQUENCE_TYPES) and len(value) > self._cfg.max_operand_length

    def _filter_replace(self, value: Any, old: Any, new: Any, count: int | None = None) -> str:
        if self._operand_too_long(new):
            msg = "replacement text exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        res = str(value).replace(str(old), str(new), -1 if count is None else int(count))
        if len(res) > self._cfg.max_combined_sequence_length:
            msg = "replacement result exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        return res

    def _guard_join(self, original: Any) -> Any:
        @pass_eval_context
        def do_join(eval_ctx: Any, value: Any, d: Any = "", attribute: Any = None) -> Any:
            if self._operand_too_long(d):
                msg = "join separator exceeds configured limit"
                raise SandboxOperatorLimitExceeded(msg)
            res = original(eval_ctx, value, d, attribute)
            if isinstance(res, SEQUENCE_TYPES) and len(res) > self._cfg.max_combined_sequence_length:
                msg = "join result exceeds configured limit"
                raise SandboxOperatorLimitExceeded(msg)
            return res

        return do_join

    def _guard_text_call(self, owner: str | bytes, name: str, args: tuple[Any, ...]) -> None:
        cfg = self._cfg
        first_int = args[0] if args and isinstance(args[0], int) else 0
        violated = (
            (name == "replace" and len(args) > 1 and self._operand_too_long(args[1]))
            or (name == "join" and len(owner) > cfg.max_operand_length)
            or (name in _PAD_METHODS and first_int > cfg.max_combined_sequence_length)
            or (name == "expandtabs" and first_int > cfg.max_operand_length)
        )
        if violated:
            msg = f"arguments to {name}() exceed configured limits"
            raise SandboxOperatorLimitExceeded(msg)

    def wrap_str_format(self, value: Any) -> Any:
        wrapped = super().wrap_str_format(value)
        if wrapped is None:
            return None
        owner = getattr(value, "__self__", None)
        if isinstance(owner, str) and _BAD_FORMAT.search(owner) is not None:
            msg = "format width/precision exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        return wrapped

    def call(self, context: Any, obj: Any, /, *args: Any, **kwargs: Any) -> Any:
        owner = getattr(obj, "__self__", None)
        if isinstance(owner, (str, bytes)):
            self._guard_text_call(owner, getattr(obj, "__name__", ""), args)
        if obj is range or getattr(obj, "__name__", "") == "range":
            if len(args) == 1:
                start, stop, step = 0, args[0], 1
            elif len(args) == 2:  # noqa: PLR2004
                start, stop, step = args[0], args[1], 1
            elif len(args) == 3:  # noqa: PLR2004
                start, stop, step = args[0], args[1], args[2]
            else:
                start = stop = 0
                step = 1
            if not all(isinstance(value, int) for value in (start, stop, step)):
                msg = "range arguments must be integers"
                raise SandboxOperatorLimitExceeded(msg)
            length = len(range(start, stop, step))
            if length > self._cfg.max_loop_steps or length > self._cfg.max_combined_sequence_length:
                msg = "range result exceeds configured limit"
                raise SandboxOperatorLimitExceeded(msg)
        result = super().call(context, obj, *args, **kwargs)
        if isinstance(result, SEQUENCE_TYPES) and len(result) > self._cfg.max_combined_sequence_length:
            msg = "result length exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        return result

    def call_binop(self, context: Any, operator: str, left: Any, right: Any) -> Any:
        if operator == "*":
            return self._safe_mul(left, right)
        if operator == "**":
            return self._safe_pow(left, right)
        if operator == "+":
            return self._safe_add(left, right)
        if operator == "%":
            return self._safe_mod(left, right)
        return super().call_binop(context, operator, left, right)

    def _safe_mul(self, left: Any, right: Any) -> Any:
        if isinstance(left, SEQUENCE_TYPES) and isinstance(right, int):
            self._check_repeat_limits(len(left), right)
        elif isinstance(right, SEQUENCE_TYPES) and isinstance(left, int):
            self._check_repeat_limits(len(right), left)
        elif isinstance(left, int) and isinstance(right, int) and left.bit_length() + right.bit_length() > self._cfg.max_int_bits:
            msg = "integer result exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)

        return left * right  # type: ignore[operator]

    def _check_repeat_limits(self, unit_len: int, repeat: int) -> None:
        if repeat < 0:
            return
        if repeat > self._cfg.max_sequence_repeat:
            msg = "sequence repeat exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        if unit_len * repeat > self._cfg.max_combined_sequence_length:
            msg = "sequence result length exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)

    def _safe_pow(self, left: Any, right: Any) -> Any:
        if not self._cfg.allow_power_operator:
            msg = "power operator is disabled"
            raise SandboxOperatorLimitExceeded(msg)
        if not isinstance(left, int) or not isinstance(right, int):
            msg = "power only allowed for integers"
            raise SandboxOperatorLimitExceeded(msg)
        if abs(right) > self._cfg.max_exponent:
            msg = "exponent exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        if abs(left) > self._cfg.max_power_base_abs:
            msg = "base exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        return left**right

    def _safe_add(self, left: Any, right: Any) -> Any:
        if (
            isinstance(left, SEQUENCE_TYPES)
            and isinstance(right, SEQUENCE_TYPES)
            and type(left) is type(right)
            and (len(left) + len(right) > self._cfg.max_combined_sequence_length)
        ):
            msg = "concatenation result exceeds configured limit"
            raise SandboxOperatorLimitExceeded(msg)
        return left + right  # type: ignore[operator]

    def _safe_mod(self, left: Any, right: Any) -> Any:
        if isinstance(left, (str, bytes)):
            msg = "string formatting with % is disabled"
            raise SandboxSecurityViolation(msg)
        return left % right


config = SandboxConfig()
config.validate()
env = HardenedSandboxedEnvironment(
    config,
    loader=None,
    autoescape=False,
    extensions=["jinja2.ext.do"],
    enable_async=True,
    auto_reload=False,
)


@functools.lru_cache(maxsize=256)
def _compile(code: str):
    if len(code) > config.max_template_chars:
        msg = f"template is longer than {config.max_template_chars} characters"
        raise SandboxTemplateSyntaxError(msg)

    try:
        tree = env.parse(code)
    except TemplateSyntaxError as error:
        msg = f"line {error.lineno}: {error.message}"
        raise SandboxTemplateSyntaxError(msg) from error

    try:
        RestrictedNodeVisitor().visit(tree)
    except SandboxForbiddenSyntax as error:
        msg = f"line {error.line}: {error}" if error.line else str(error)
        raise SandboxForbiddenSyntax(msg, line=error.line) from error

    for node in list(tree.find_all((nodes.For, nodes.Macro, nodes.CallBlock))):
        tick = nodes.ExprStmt(nodes.Call(nodes.Name(_TICK_NAME, "load"), [], [], None, None))
        tick.set_lineno(node.lineno)
        tick.set_environment(env)
        node.body.insert(0, tick)

    return env.from_string(tree)


def validate_template(code: str) -> None:
    _compile(code)


async def _collect(template: Any, context: dict[str, Any]) -> str:
    parts: list[str] = []
    size = 0
    async for chunk in template.generate_async(context):
        size += len(chunk.encode(config.output_encoding))
        if size > config.max_output_bytes:
            msg = "template output is too large"
            raise SandboxOutputLimitExceeded(msg)
        parts.append(chunk)
    return "".join(parts)


async def render_sandboxed(code: str, *, action_queue: Any | None = None, **context: Any) -> str:
    from .variables.actions import reset_action_queue, set_action_queue  # noqa: PLC0415

    template = _compile(code)

    token = _budget.set(_Budget(deadline=time.monotonic() + config.wall_timeout_seconds))
    action_token = set_action_queue(action_queue)
    try:
        return await asyncio.wait_for(_collect(template, context), config.wall_timeout_seconds)
    except SandboxRenderError:
        raise
    except SecurityError as error:
        msg = f"sandbox security violation: {error}"
        raise SandboxSecurityViolation(msg) from error
    except UndefinedError as error:
        msg = f"undefined template variable: {error}"
        raise SandboxTemplateRuntimeError(msg) from error
    except (AttributeError, TypeError, ZeroDivisionError, ArithmeticError, ValueError) as error:
        msg = f"template runtime error: {error}"
        raise SandboxTemplateRuntimeError(msg) from error
    except TimeoutError as error:
        msg = "template render wait exceeded the 1.5s render budget"
        raise SandboxTimeoutExceeded(msg) from error
    finally:
        _budget.reset(token)
        reset_action_queue(action_token)
