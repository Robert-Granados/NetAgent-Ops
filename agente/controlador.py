"""Controlador de sesión: entorno, credenciales, auditoría e interacción (P2 R7/R8).

Nunca imprime ni registra secretos. Las credenciales se leen del entorno/.env
y se heredan como variables de proceso para los scripts y playbooks.
"""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .aprobaciones import GestorAprobaciones
from .gateway import Gateway
from .llm import ClienteOllama

RAIZ = Path(__file__).resolve().parents[1]
SESIONES = RAIZ / "registros" / "sesiones"
_SENSIBLE = re.compile(r"(password|passwd|clave|secret|token|api[_-]?key|vault)", re.I)

__all__ = ["cargar_entorno", "RegistroSesion", "Controlador"]


def cargar_entorno() -> None:
    """Carga `.env` y conserva compatibilidad con el .env actual del grupo."""
    load_dotenv(RAIZ / ".env", override=False)
    if not os.getenv("NETAGENT_SSH_PASSWORD") and os.getenv("R1_PASSWORD"):
        os.environ["NETAGENT_SSH_PASSWORD"] = os.environ["R1_PASSWORD"]
    if not os.getenv("NETAGENT_SSH_USERNAME") and os.getenv("R1_USERNAME"):
        os.environ["NETAGENT_SSH_USERNAME"] = os.environ["R1_USERNAME"]


def _redactar(valor: Any) -> Any:
    if isinstance(valor, dict):
        return {
            clave: (
                "<REDACTED>"
                if _SENSIBLE.search(str(clave))
                else _redactar(contenido)
            )
            for clave, contenido in valor.items()
        }
    if isinstance(valor, (list, tuple)):
        return [_redactar(elemento) for elemento in valor]
    return valor


class RegistroSesion:
    """Registro JSONL de una sesión, con marcas de tiempo y redacción de secretos."""

    def __init__(self, sesion_id: str, directorio: Path = SESIONES) -> None:
        self.id = sesion_id
        self.ruta = Path(directorio) / f"{sesion_id}.jsonl"
        self.ruta.parent.mkdir(parents=True, exist_ok=True)

    def evento(self, tipo: str, **datos: Any) -> None:
        entrada = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "sesion_id": self.id,
            "evento": tipo,
            "datos": _redactar(datos),
        }
        with self.ruta.open("a", encoding="utf-8") as archivo:
            archivo.write(json.dumps(entrada, ensure_ascii=False, default=str) + "\n")


class Controlador:
    def __init__(
        self,
        operador: str,
        modelo: str | None = None,
        *,
        timeout: int = 120,
        directorio_registros: Path = SESIONES,
        observador: Any = None,
    ) -> None:
        cargar_entorno()
        if not os.getenv("NETAGENT_SSH_PASSWORD"):
            raise RuntimeError(
                "Faltan credenciales SSH: defina NETAGENT_SSH_PASSWORD (o R1_PASSWORD) "
                "en el entorno o en .env. No se guardan en código ni en el prompt."
            )
        self.operador = operador
        self.solicitud_id = uuid.uuid4().hex[:12]
        self.sesion_id = (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + self.solicitud_id
        )
        self.registro = RegistroSesion(self.sesion_id, directorio_registros)
        self.llm = ClienteOllama(modelo=modelo)
        self.aprobaciones = GestorAprobaciones()
        self.gateway = Gateway(self.aprobaciones, timeout=timeout)
        self.observador = observador
        self.registro.evento(
            "sesion_iniciada",
            operador=self.operador,
            solicitud_id=self.solicitud_id,
            modelo=self.llm.modelo,
        )

    def emitir(self, tipo: str, **datos: Any) -> None:
        """Notifica a un observador opcional (UI web). Nunca altera la lógica."""
        obs = getattr(self, "observador", None)
        if callable(obs):
            try:
                obs(tipo, _redactar(datos))
            except Exception:
                pass

    def mostrar_propuesta(self, propuesta: dict[str, Any]) -> None:
        print("\n=== PROPUESTA DE CAMBIO (requiere aprobación) ===", file=sys.stdout)
        print(f"  Operación : {propuesta.get('operacion')}", file=sys.stdout)
        print(f"  Argumentos: {json.dumps(propuesta.get('argumentos', {}), ensure_ascii=False)}", file=sys.stdout)
        print(f"  Motivo    : {propuesta.get('motivo', '')}", file=sys.stdout)
        print(f"  Solicitud : {propuesta.get('solicitud_id')}", file=sys.stdout)
        print(f"  Vence     : {propuesta.get('expira')}", file=sys.stdout)
        print("====================================================\n", file=sys.stdout)
        sys.stdout.flush()

    def pedir_decision(self, propuesta: dict[str, Any]) -> dict[str, Any]:
        """Pausa real de la CLI: la respuesta del modelo jamás cuenta como aprobación."""
        self.mostrar_propuesta(propuesta)
        try:
            respuesta = input("¿Autoriza el cambio? Escriba SI para aprobar: ")
        except (EOFError, KeyboardInterrupt):
            respuesta = ""
        aprobado = respuesta.strip().lower() in {"si", "sí", "s", "y", "yes"}
        return {
            "aprobacion_id": propuesta.get("aprobacion_id"),
            "aprobado": aprobado,
            "operador": self.operador,
        }

    def cerrar(self) -> None:
        self.aprobaciones.descartar_sesion(self.solicitud_id)
        self.registro.evento("sesion_cerrada", solicitud_id=self.solicitud_id)
