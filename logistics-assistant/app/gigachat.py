"""Клиент GigaChat (API Сбербанка).

Авторизация: Authorization key из .env -> обмен на access_token (кэшируется
до истечения), затем запрос /chat/completions. Если ключ не задан,
is_configured() == False и ассистент работает в демо-режиме по скриптам.
"""
import base64
import time
import uuid

import httpx

from app.config import settings
from app.logging_setup import log


class GigaChatError(RuntimeError):
    pass


class GigaChatClient:
    def __init__(self) -> None:
        self._token: str | None = None
        self._token_expires_at: float = 0.0
        self._http = httpx.Client(
            timeout=60,
            verify=settings.gigachat_verify_ssl,
            headers={"Accept": "application/json"},
        )

    @property
    def is_configured(self) -> bool:
        return bool(settings.gigachat_api_key)

    def _ensure_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        auth = base64.b64encode(f"{settings.gigachat_api_key}".encode()).decode()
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
        # expires_at приходит в миллисекундах; страховочный срок 25 минут
        ttl_s = min((payload.get("expires_at", 0) / 1000) - time.time(), 25 * 60)
        self._token_expires_at = time.time() + max(ttl_s, 60)
        log.info("Получен access token GigaChat (действие ~%d мин)", max(ttl_s, 60) // 60)
        return self._token

    def chat(self, messages: list[dict]) -> str:
        """Отправляет диалог в GigaChat, возвращает текст ответа."""
        token = self._ensure_token()
        try:
            resp = self._http.post(
                f"{settings.gigachat_api_url}/chat/completions",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "model": settings.gigachat_model,
                    "messages": messages,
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


gigachat = GigaChatClient()
