"""Aprobaciones humanas vinculadas, de un solo uso y con caducidad (P1 §2.3).

La aprobación se asocia a operación + argumentos normalizados + operador +
solicitud. El modelo nunca puede aprobar: solo el `Command(resume=...)` que
entrega la CLI. Se consume en el gateway antes de escribir en el equipo.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

__all__ = [
    "ErrorAprobacion",
    "AprobacionDenegada",
    "AprobacionExpirada",
    "AprobacionNoValida",
    "Aprobacion",
    "GestorAprobaciones",
]

Reloj = Callable[[], datetime]


class ErrorAprobacion(ValueError):
    """Error base del mecanismo de aprobación."""


class AprobacionDenegada(ErrorAprobacion):
    """El operador respondió que no."""


class AprobacionExpirada(ErrorAprobacion):
    """La aprobación superó los 5 minutos."""


class AprobacionNoValida(ErrorAprobacion):
    """ID desconocido, reutilizado o no coincide con la operación."""


def _canonical(argumentos: dict[str, Any]) -> str:
    return json.dumps(argumentos, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass
class Aprobacion:
    id: str
    operacion: str
    argumentos: str
    operador: str
    solicitud_id: str
    emitida: str
    expira: str
    usada: bool = False
    decision: bool | None = None

    def publica(self) -> dict[str, Any]:
        """Datos seguros para mostrar al operador (sin secretos)."""
        return {
            "aprobacion_id": self.id,
            "operacion": self.operacion,
            "argumentos": json.loads(self.argumentos),
            "operador": self.operador,
            "solicitud_id": self.solicitud_id,
            "expira": self.expira,
        }


class GestorAprobaciones:
    """Almacén en memoria de aprobaciones pendientes por sesión."""

    def __init__(self, ttl_segundos: int = 300, reloj: Reloj | None = None) -> None:
        if ttl_segundos <= 0:
            raise ValueError("ttl_segundos debe ser positivo.")
        self.ttl = timedelta(seconds=ttl_segundos)
        self._ahora = reloj or (lambda: datetime.now(timezone.utc))
        self._pendientes: dict[str, Aprobacion] = {}

    def emitir(
        self,
        operacion: str,
        argumentos: dict[str, Any],
        operador: str,
        solicitud_id: str,
    ) -> Aprobacion:
        ahora = self._ahora()
        aprobacion = Aprobacion(
            id=uuid.uuid4().hex[:16],
            operacion=operacion,
            argumentos=_canonical(argumentos),
            operador=operador,
            solicitud_id=solicitud_id,
            emitida=ahora.isoformat(),
            expira=(ahora + self.ttl).isoformat(),
        )
        self._pendientes[aprobacion.id] = aprobacion
        return aprobacion

    def resolver(
        self,
        aprobacion_id: Any,
        aprobado: bool,
        *,
        operacion: str,
        argumentos: dict[str, Any],
        operador: str,
        solicitud_id: str,
    ) -> Aprobacion:
        """Valida y consume la aprobación. Se llama una sola vez, antes de ejecutar."""
        if not isinstance(aprobacion_id, str) or aprobacion_id not in self._pendientes:
            raise AprobacionNoValida("ID de aprobación desconocido.")
        aprobacion = self._pendientes[aprobacion_id]
        if aprobacion.usada:
            raise AprobacionNoValida("La aprobación ya fue utilizada (un solo uso).")
        if (
            aprobacion.operacion != operacion
            or aprobacion.argumentos != _canonical(argumentos)
            or aprobacion.operador != operador
            or aprobacion.solicitud_id != solicitud_id
        ):
            raise AprobacionNoValida(
                "La aprobación no coincide con la operación, argumentos, operador o solicitud."
            )
        if self._ahora() > datetime.fromisoformat(aprobacion.expira):
            aprobacion.usada = True
            raise AprobacionExpirada("La aprobación caducó (5 minutos). Solicite una nueva.")

        aprobacion.usada = True
        aprobacion.decision = bool(aprobado)
        if not aprobado:
            raise AprobacionDenegada("El operador denegó el cambio; no se ejecutó nada.")
        return aprobacion

    def descartar_sesion(self, solicitud_id: str) -> None:
        """Descarta aprobaciones no usadas al cerrar la sesión."""
        for aprobacion in list(self._pendientes.values()):
            if aprobacion.solicitud_id == solicitud_id and not aprobacion.usada:
                self._pendientes.pop(aprobacion.id, None)
