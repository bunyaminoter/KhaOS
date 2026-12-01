"""Action registry, schema export, and dispatch engine."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from khaos_core.actions.context import ActionContext

logger = logging.getLogger(__name__)


class ActionParams(BaseModel):
    """Base Pydantic model for all action parameter schemas."""

    model_config = ConfigDict(extra="forbid")


class ActionUnverified(RuntimeError):
    """An action was attempted, but its external effect could not be confirmed."""


class EmptyParams(ActionParams):
    """Parameter schema for actions taking no arguments."""


class ConfirmParams(ActionParams):
    """Parameter schema for dangerous actions taking only confirmation."""

    confirm: bool = False


class ActionError(BaseModel):
    """Structured error returned when action dispatch fails."""

    code: str
    message: str


class ActionResult(BaseModel):
    """Standard result envelope for action execution."""

    ok: bool
    data: dict[str, Any] | None = None
    error: ActionError | None = None


@dataclass(frozen=True)
class Action:
    """Registered action definition."""

    name: str
    description: str
    params_model: type[BaseModel]
    dangerous: bool
    fn: Callable[[ActionContext, Any], Any]

    def to_schema_dict(self) -> dict[str, Any]:
        """Serialize action metadata and JSON schema for clients and LLM tool-calling."""
        return {
            "name": self.name,
            "description": self.description,
            "dangerous": self.dangerous,
            "params_schema": self.params_model.model_json_schema(),
        }


def action(
    name: str,
    description: str,
    params_model: type[BaseModel] = EmptyParams,
    *,
    dangerous: bool = False,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator attaching KhaOS action metadata to a handler function."""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        setattr(
            fn,
            "_khaos_action",
            Action(
                name=name,
                description=description,
                params_model=params_model,
                dangerous=dangerous,
                fn=fn,
            ),
        )
        return fn

    return decorator


class ActionRegistry:
    """Central registry and async dispatcher for all KhaOS actions."""

    def __init__(self) -> None:
        self._actions: dict[str, Action] = {}

    def register(self, act: Action) -> None:
        """Register an Action, rejecting duplicate names."""
        if act.name in self._actions:
            raise ValueError(f"Duplicate action name: {act.name}")
        self._actions[act.name] = act

    def register_module(self, module: Any) -> None:
        """Discover and register all @action-decorated functions in a module."""
        for attr_name in dir(module):
            obj = getattr(module, attr_name)
            act = getattr(obj, "_khaos_action", None)
            if isinstance(act, Action):
                self.register(act)

    def get(self, name: str) -> Action | None:
        """Look up an action by name."""
        return self._actions.get(name)

    def list_schemas(self) -> list[dict[str, Any]]:
        """Return sorted list of action schemas for discovery or LLM tool-calling."""
        return [
            self._actions[name].to_schema_dict()
            for name in sorted(self._actions.keys())
        ]

    async def dispatch(
        self,
        ctx: ActionContext,
        name: str,
        params: dict[str, Any] | None = None,
    ) -> ActionResult:
        """Validate parameters, enforce danger confirmation, and run action."""
        act = self._actions.get(name)
        if act is None:
            return ActionResult(
                ok=False,
                error=ActionError(
                    code="unknown_action",
                    message=f"Unknown action: {name}",
                ),
            )

        raw_params = {} if params is None else params
        if not isinstance(raw_params, dict):
            return ActionResult(
                ok=False,
                error=ActionError(
                    code="invalid_params",
                    message="Action params must be a JSON object",
                ),
            )

        try:
            validated = act.params_model.model_validate(raw_params)
        except ValidationError as exc:
            return ActionResult(
                ok=False,
                error=ActionError(
                    code="invalid_params",
                    message=str(exc),
                ),
            )

        if act.dangerous and not bool(getattr(validated, "confirm", False)):
            return ActionResult(
                ok=False,
                error=ActionError(
                    code="confirmation_required",
                    message=f"Action '{name}' requires confirm=true",
                ),
            )

        try:
            if inspect.iscoroutinefunction(act.fn):
                data = await act.fn(ctx, validated)
            else:
                data = await asyncio.to_thread(act.fn, ctx, validated)
        except ValueError as exc:
            logger.warning("Action '%s' invalid params: %s", name, exc)
            return ActionResult(
                ok=False,
                error=ActionError(code="invalid_params", message=str(exc)),
            )
        except ActionUnverified as exc:
            logger.warning("Action '%s' outcome unverified: %s", name, exc)
            return ActionResult(ok=False, error=ActionError(code="unverified", message=str(exc)))
        except Exception as exc:
            logger.error("Action '%s' failed: %s", name, exc, exc_info=True)
            return ActionResult(
                ok=False,
                error=ActionError(code="action_failed", message=str(exc)),
            )

        return ActionResult(ok=True, data=data if isinstance(data, dict) else {"result": data})
