"""Клиент GigaChat: только тексты предупреждений и подтверждений."""
import base64
import time
import uuid

import httpx

from agent.config import settings
from prompts import CONFIRM_SYSTEM_PROMPT, WARNING_SYSTEM_PROMPT


class GigaChatError(RuntimeError):
    pass


class GigaChatClient:
    def __init__(self) -> None:
        self._token: str | None = None
        self._expires_at: float = 0.0
        self._http = httpx.Client(timeout=60, verify=settings.gigachat_verify_ssl)

    @property
    def is_configured(self) -> bool:
        return bool(settings.gigachat_api_key)

    def _ensure_token(self) -> str:
        if self._token and time.time() < self._expires_at - 60:
            return self._token
        try:
            resp = self._http.post(
                settings.gigachat_auth_url,
                headers={
                    "Authorization": f"Basic {settings.gigachat_api_key}",
                    "RqUID": str(uuid.uuid4()),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={"scope": settings.gigachat_scope},
            )
            resp.raise_for_status()
            payload = resp.json()
        except httpx.HTTPError as exc:
            raise GigaChatError(f"Не удалось получить токен GigaChat: {exc}") from exc
        self._token = payload["access_token"]
        ttl = min(payload.get("expires_at", 0) / 1000 - time.time(), 25 * 60)
        self._expires_at = time.time() + max(ttl, 60)
        return self._token

    def chat(self, system_prompt: str, user_prompt: str) -> str:
        token = self._ensure_token()
        try:
            resp = self._http.post(
                f"{settings.gigachat_api_url}/chat/completions",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "model": settings.gigachat_model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": settings.gigachat_temperature,
                    "max_tokens": settings.gigachat_max_tokens,
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        except httpx.HTTPError as exc:
            raise GigaChatError(f"Ошибка запроса к GigaChat: {exc}") from exc
        try:
            return payload["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError) as exc:
            raise GigaChatError(f"Неожиданный ответ GigaChat: {payload}") from exc

    def warning_text(self, user_prompt: str) -> str:
        return self.chat(WARNING_SYSTEM_PROMPT, user_prompt)

    def confirm_text(self, user_prompt: str) -> str:
        return self.chat(CONFIRM_SYSTEM_PROMPT, user_prompt)


gigachat = GigaChatClient()
