from collections.abc import Awaitable, Callable
from typing import Any

TaskHandler = Callable[[dict[str, Any]], Awaitable[str | None]]


class TaskRegistry:
    def __init__(self):
        self._handlers: dict[str, TaskHandler] = {}

    def register(self, task_type: str):
        def decorator(handler: TaskHandler):
            if task_type in self._handlers:
                raise ValueError(f"Task handler already registered: {task_type}")

            self._handlers[task_type] = handler
            return handler

        return decorator

    def get(self, task_type: str) -> TaskHandler:
        handler = self._handlers.get(task_type)

        if handler is None:
            raise ValueError(f"Unknown scheduled task type: {task_type}")

        return handler

    def list_task_types(self) -> list[str]:
        return sorted(self._handlers.keys())


task_registry = TaskRegistry()
