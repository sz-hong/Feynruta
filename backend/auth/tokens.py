"""登入 token（記憶體）。同帳號重新登入時舊 token 失效；超過 ttl 秒也失效（需要重新登入）。"""
from __future__ import annotations

import secrets
import time
from typing import Callable, Optional


class TokenStore:
    def __init__(self, ttl: Optional[float] = None, clock: Optional[Callable[[], float]] = None) -> None:
        self.ttl = ttl
        self.clock = clock or time.monotonic
        self._token_to_user: dict[str, tuple[str, float]] = {}   # token → (帳號, 發出時間)
        self._user_to_token: dict[str, str] = {}

    def issue(self, username: str) -> tuple[str, str | None]:
        old = self._user_to_token.get(username)
        if old is not None:
            self._token_to_user.pop(old, None)
        token = secrets.token_urlsafe(32)
        self._token_to_user[token] = (username, self.clock())
        self._user_to_token[username] = token
        return token, old

    def user_for(self, token: str) -> str | None:
        entry = self._token_to_user.get(token)
        if entry is None:
            return None
        user, issued = entry
        if self.ttl and self.clock() - issued > self.ttl:
            self._token_to_user.pop(token, None)
            if self._user_to_token.get(user) == token:
                self._user_to_token.pop(user, None)
            return None
        return user

    def revoke(self, username: str) -> None:
        token = self._user_to_token.pop(username, None)
        if token is not None:
            self._token_to_user.pop(token, None)
