import json
from types import SimpleNamespace
from typing import Any


class FakeModel:
    """Plays back prepared replies and keeps the messages it was sent."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.sent: list[list[dict[str, Any]]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **request: Any) -> Any:
        self.sent.append(list(request["messages"]))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(choices=[SimpleNamespace(message=reply)])


def say(text: str) -> Any:
    return SimpleNamespace(content=text, tool_calls=None)


def use(*calls: tuple[str, dict[str, Any]]) -> Any:
    return SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id=f"call_{i}_{name}",
                        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))
        for i, (name, arguments) in enumerate(calls)
    ])
