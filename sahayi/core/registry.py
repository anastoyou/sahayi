"""Tool and plugin system.

A tool is a normal typed function marked with @tool. Its type hints and docstring
become the schema that the AI model sees. A plugin is a .py file containing tools.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import logging
import pkgutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, get_type_hints

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from .permissions import ApprovalRequest, PermissionGate, Risk

log = logging.getLogger(__name__)

RiskRule = Risk | Callable[[dict[str, Any]], Risk]


class ToolError(Exception):
    """An expected failure, with a message the AI model can act on."""


@dataclass
class ToolResult:
    ok: bool
    content: Any
    image_png: bytes | None = None


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    function: Callable[..., Any]
    arguments: type[BaseModel]
    risk: RiskRule
    timeout: float

    def risk_for(self, arguments: dict[str, Any]) -> Risk:
        return self.risk(arguments) if callable(self.risk) else self.risk

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.arguments.model_json_schema(),
            },
        }


def tool(*, risk: RiskRule = Risk.SAFE, timeout: float = 60) -> Callable:
    """Mark a function as a tool the assistant can call."""

    def decorate(function: Callable) -> Callable:
        description = inspect.getdoc(function)
        if not description:
            raise ValueError(f"Tool {function.__name__} needs a docstring")
        hints = get_type_hints(function, include_extras=True)
        fields: dict[str, Any] = {}
        for name, parameter in inspect.signature(function).parameters.items():
            if name not in hints:
                raise ValueError(f"{function.__name__}: {name} needs a type hint")
            default = (
                ... if parameter.default is inspect.Parameter.empty else parameter.default
            )
            fields[name] = (hints[name], default)
        arguments = create_model(
            f"{function.__name__}_arguments",
            __config__=ConfigDict(extra="forbid"),
            **fields,
        )
        function.__sahayi_tool__ = Tool(
            name=function.__name__,
            description=description,
            function=function,
            arguments=arguments,
            risk=risk,
            timeout=timeout,
        )
        return function

    return decorate


def _initialise_com() -> None:
    import pythoncom

    pythoncom.CoInitialize()


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.stop_event = threading.Event()
        self._executor = self._new_executor()

    @staticmethod
    def _new_executor() -> ThreadPoolExecutor:
        # COM and browser objects belong to one thread, so tools share a single worker.
        return ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="sahayi-tool", initializer=_initialise_com
        )

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [self._tools[name].schema() for name in self.names]

    def add(self, function: Callable) -> None:
        item: Tool = function.__sahayi_tool__
        if item.name in self._tools:
            raise ValueError(f"A tool named {item.name} already exists")
        self._tools[item.name] = item

    def add_module(self, module: ModuleType) -> int:
        functions = [
            value
            for value in vars(module).values()
            if inspect.isfunction(value)
            and value.__module__ == module.__name__
            and hasattr(value, "__sahayi_tool__")
        ]
        for function in functions:
            self.add(function)
        return len(functions)

    def load_package(self, package_name: str) -> None:
        package = importlib.import_module(package_name)
        for info in pkgutil.iter_modules(package.__path__):
            self.add_module(importlib.import_module(f"{package_name}.{info.name}"))

    def load_plugins(self, folder: Path) -> dict[str, str]:
        """Load every plugin file. One broken plugin does not affect the others."""
        errors: dict[str, str] = {}
        for path in sorted(folder.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                spec = importlib.util.spec_from_file_location(
                    f"sahayi_plugin_{path.stem}", path
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self.add_module(module)
            except Exception as exc:
                log.exception("Plugin %s failed to load", path.name)
                errors[path.name] = str(exc)
        return errors

    async def run(
        self, name: str, arguments: dict[str, Any], gate: PermissionGate
    ) -> ToolResult:
        """Validate, authorise and run a tool. Failures are returned, not raised."""
        item = self.get(name)
        if item is None:
            return ToolResult(False, f"Unknown tool: {name}")
        try:
            parsed = item.arguments.model_validate(arguments)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
                for error in exc.errors()
            )
            return ToolResult(False, f"Invalid arguments: {problems}")
        values = {key: getattr(parsed, key) for key in item.arguments.model_fields}

        try:
            risk = item.risk_for(values)
        except Exception:
            log.exception("Risk check for %s failed, treating it as sensitive", name)
            risk = Risk.SENSITIVE
        request = ApprovalRequest(name, item.description, values, risk)
        if not await gate.check(request):
            return ToolResult(False, "The user did not approve this action.")
        if self.stop_event.is_set():
            return ToolResult(False, "Stopped by the user.")

        try:
            if inspect.iscoroutinefunction(item.function):
                pending = item.function(**values)
            else:
                pending = asyncio.get_running_loop().run_in_executor(
                    self._executor, lambda: item.function(**values)
                )
            result = await asyncio.wait_for(pending, item.timeout)
        except asyncio.TimeoutError:
            # The old worker may still be blocked, so later tools get a new one.
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = self._new_executor()
            return ToolResult(
                False,
                f"No response after {item.timeout:g} seconds. The action may still "
                "have taken effect, so check before trying again.",
            )
        except ToolError as exc:
            return ToolResult(False, str(exc))
        except Exception as exc:
            log.exception("Tool %s failed", name)
            return ToolResult(False, f"{type(exc).__name__}: {exc}")
        return result if isinstance(result, ToolResult) else ToolResult(True, result)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)