"""登入 token（記憶體）。同帳號重新登入時舊 token 失效。"""
from __future__ import annotations

import secrets


class TokenStore:
    def __init__(self) -> None:
        self._token_to_user: dict[str, str] = {}
        self._user_to_token: dict[str, str] = {}

    def issue(self, username: str) -> tuple[str, str | None]:
        old = self._user_to_token.get(username)
        if old is not None:
            self._token_to_user.pop(old, None)
        token = secrets.token_urlsafe(32)
        self._token_to_user[token] = username
        self._user_to_token[username] = token
        return token, old

    def user_for(self, token: str) -> str | None:
        return self._token_to_user.get(token)

    def revoke(self, username: str) -> None:
        token = self._user_to_token.pop(username, None)
        if token is not None:
            self._token_to_user.pop(token, None)
