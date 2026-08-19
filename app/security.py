from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from fastapi import Request, Response, status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

WZOR_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
WZOR_SEKRETU = re.compile(r"(?i)(authorization|api[_-]?key|token|secret|password)(\s*[=:]\s*)([^\s,;]+)")


def redaguj_sekrety(value: str) -> str:
    """Redaguje typowe sekrety przed zapisaniem komunikatu operatora."""

    return WZOR_SEKRETU.sub(r"\1\2[USUNIĘTO]", value.replace("\r", "\\r").replace("\n", "\\n"))


class OgranicznikRuchu:
    """Procesowy limiter okienkowy; wdrożenie wieloreplikowe wymaga wspólnego storage."""

    def __init__(self, limit: int, okno_sekund: int = 60) -> None:
        self.limit = limit
        self.okno_sekund = okno_sekund
        self._zdarzenia: dict[str, deque[float]] = defaultdict(deque)
        self._blokada = threading.Lock()

    def zezwol(self, klucz: str, teraz: float | None = None) -> bool:
        teraz = time.monotonic() if teraz is None else teraz
        granica = teraz - self.okno_sekund
        with self._blokada:
            zdarzenia = self._zdarzenia[klucz]
            while zdarzenia and zdarzenia[0] <= granica:
                zdarzenia.popleft()
            if len(zdarzenia) >= self.limit:
                return False
            zdarzenia.append(teraz)
            return True

    def wyczysc(self) -> None:
        """Zapomnij całą historię okna.

        Limiter jest procesowy, więc jedna instancja `app` współdzieli budżet
        między wszystkimi wywołaniami w procesie. W teście oznacza to, że
        niezależne testy wydają sobie nawzajem ten budżet i zaczynają oblewać
        na 429 wyłącznie z powodu kolejności. Ta metoda pozwala przywrócić
        izolację bez dotykania samego limitu.
        """
        with self._blokada:
            self._zdarzenia.clear()


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        *,
        limit_na_minute: int,
        maksymalny_request: int,
        produkcja: bool,
        logger: logging.Logger | None = None,
        zegar: Callable[[], float] | None = None,
    ) -> None:
        super().__init__(app)
        self.maksymalny_request = maksymalny_request
        self.produkcja = produkcja
        self.limiter = OgranicznikRuchu(limit_na_minute)
        self.logger = logger or logging.getLogger("osa.security")
        self.zegar = zegar or time.monotonic

    async def dispatch(self, request: Request, call_next) -> Response:
        correlation = request.headers.get("X-Correlation-ID", "")
        if not WZOR_CORRELATION_ID.fullmatch(correlation):
            correlation = str(uuid4())

        content_length = request.headers.get("content-length")
        if content_length:
            try:
                too_large = int(content_length) > self.maksymalny_request
            except ValueError:
                too_large = True
            if too_large:
                response = JSONResponse(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    content={"detail": "Żądanie przekracza dozwolony limit rozmiaru"},
                )
                return self._naglowki(response, correlation)

        if request.url.path.startswith("/api/"):
            authorization = request.headers.get("authorization", "")
            identity = hashlib.sha256(authorization.encode()).hexdigest()[:16]
            client = request.client.host if request.client else "nieznany"
            if not self.limiter.zezwol(f"{client}:{identity}", self.zegar()):
                response = JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Przekroczono limit żądań; spróbuj ponownie później"},
                    headers={"Retry-After": "60"},
                )
                return self._naglowki(response, correlation)

        started = self.zegar()
        response = await call_next(request)
        elapsed_ms = round((self.zegar() - started) * 1000, 3)
        event: dict[str, Any] = {
            "zdarzenie": "http_request",
            "correlation_id": correlation,
            "metoda": request.method,
            "sciezka": request.url.path,
            "status": response.status_code,
            "czas_ms": elapsed_ms,
        }
        self.logger.info(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
        return self._naglowki(response, correlation)

    def _naglowki(self, response: Response, correlation: str) -> Response:
        response.headers["X-Correlation-ID"] = correlation
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        if self.produkcja:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response
