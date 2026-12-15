from __future__ import annotations

from fastapi import Request

from companion.container import CompanionContainer


def get_container(request: Request) -> CompanionContainer:
    return request.app.state.container