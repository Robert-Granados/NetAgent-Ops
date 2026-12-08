"""Cliente de la API local de Ollama para function calling (P2 R1).

Usa solo la biblioteca estándar. Ninguna credencial de red viaja en estos
mensajes: el agente solo envía instrucciones, definiciones y resúmenes JSON.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

__all__ = ["ErrorLLM", "LlamadaHerramienta", "ClienteOllama"]


class ErrorLLM(RuntimeError):
    """El modelo no está disponible o devolvió una respuesta inesperada."""


@dataclass(frozen=True)
class LlamadaHerramienta:
    nombre: str
    argumentos: dict[str, Any]
    id: str | None = None


class ClienteOllama:
    """Cliente mínimo para `POST /api/chat` con `tools` y `stream: false`."""

    def __init__(
        self,
        modelo: str | None = None,
        base_url: str | None = None,
        timeout: int = 180,
    ) -> None:
        self.modelo = modelo or os.getenv("OLLAMA_MODEL", "qwen3:8b")
        self.base_url = (
            base_url or os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
        ).rstrip("/")
        self.timeout = timeout
        # Con qwen3 (4b incluido) desactivar el razonamiento NO lo elimina: el
        # modelo lo escribe como `content` normal, consume el presupuesto de
        # tokens y termina mostrándose al operador. Se deja activo para que
        # Ollama lo separe en `message.thinking`.
        self.think = os.getenv("OLLAMA_THINK", "true").strip().lower() in {
            "1",
            "true",
            "si",
            "sí",
            "yes",
        }
        try:
            self.num_predict = max(1, int(os.getenv("OLLAMA_NUM_PREDICT", "2048")))
        except ValueError:
            self.num_predict = 2048

    def chat(
        self,
        mensajes: list[dict[str, Any]],
        herramientas: list[dict[str, Any]] | None = None,
        opciones: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cuerpo: dict[str, Any] = {
            "model": self.modelo,
            "messages": mensajes,
            "stream": False,
            "think": self.think,
        }
        if herramientas:
            cuerpo["tools"] = herramientas
        cuerpo["options"] = {
            "temperature": 0,
            "num_predict": self.num_predict,
            **(opciones or {}),
        }

        peticion = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(peticion, timeout=self.timeout) as respuesta:
                datos = json.loads(respuesta.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detalle = error.read().decode("utf-8", errors="replace")[:500]
            raise ErrorLLM(
                f"Ollama devolvió HTTP {error.code}: {detalle}"
            ) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ErrorLLM(
                f"No se pudo contactar Ollama en {self.base_url}: {error}"
            ) from error
        except json.JSONDecodeError as error:
            raise ErrorLLM("Ollama devolvió una respuesta JSON inválida.") from error

        if not isinstance(datos, dict) or not isinstance(datos.get("message"), dict):
            raise ErrorLLM("Respuesta de Ollama sin campo 'message' válido.")
        return datos

    def chat_reforzado(
        self,
        mensajes: list[dict[str, Any]],
        herramientas: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Reintenta una vez si el modelo respondió texto en vez de `tool_calls`.

        No inventa la llamada: solo vuelve a pedirla con una instrucción más
        explícita. La validación local sigue siendo la única que autoriza la
        herramienta propuesta.
        """
        reforzado = list(mensajes) + [
            {
                "role": "user",
                "content": (
                    "Tu respuesta anterior no incluyó ninguna llamada a herramienta. "
                    "Respondé exclusivamente con una tool_call válida, usando uno de "
                    "los nombres y esquemas recibidos; no escribas texto explicativo."
                ),
            }
        ]
        return self.chat(reforzado, herramientas, {"temperature": 0})

    def llamadas(self, respuesta: dict[str, Any]) -> list[LlamadaHerramienta]:
        """Extrae llamadas estructuradas de `message.tool_calls`."""
        Mensaje = respuesta.get("message") or {}
        crudas = Mensaje.get("tool_calls") or []
        if isinstance(crudas, dict):
            crudas = [crudas]
        if not isinstance(crudas, list):
            raise ErrorLLM("tool_calls no es una lista.")

        llamadas: list[LlamadaHerramienta] = []
        for cruda in crudas:
            if not isinstance(cruda, dict):
                raise ErrorLLM("Llamada a herramienta con formato inesperado.")
            funcion = cruda.get("function") if isinstance(cruda.get("function"), dict) else cruda
            nombre = funcion.get("name")
            argumentos = funcion.get("arguments", {})
            if isinstance(argumentos, str):
                try:
                    argumentos = json.loads(argumentos)
                except json.JSONDecodeError as error:
                    raise ErrorLLM("Arguments de la herramienta no es JSON válido.") from error
            if not isinstance(nombre, str) or not isinstance(argumentos, dict):
                raise ErrorLLM("La llamada no incluye nombre y argumentos válidos.")
            llamadas.append(
                LlamadaHerramienta(
                    nombre=nombre,
                    argumentos=argumentos,
                    id=cruda.get("id"),
                )
            )
        return llamadas

    @staticmethod
    def texto(respuesta: dict[str, Any]) -> str:
        """Devuelve el texto final, o "" si no es una respuesta publicable.

        Se descarta el contenido cuando la generación se cortó por límite de
        tokens (`done_reason == "length"`) o cuando está en inglés: en ambos
        casos lo que hay es el razonamiento interno del modelo, no una
        respuesta para el operador. El nodo que lo consume aplica entonces su
        propio mensaje en español.
        """
        mensaje = respuesta.get("message") or {}
        contenido = mensaje.get("content")
        if isinstance(contenido, list):
            contenido = " ".join(
                str(parte.get("text", ""))
                for parte in contenido
                if isinstance(parte, dict)
            )
        if not isinstance(contenido, str):
            return ""
        texto = contenido.strip()
        if not texto:
            return ""
        if respuesta.get("done_reason") == "length":
            return ""
        if _es_razonamiento_en_ingles(texto):
            return ""
        return texto


_PALABRAS_INGLESAS = frozenset(
    "the a an and to of is are that this it i we you for with in on be can "
    "should need let let's okay wait now here also user tool tools call calls "
    "function functions parameters response so but not what if then there".split()
)
_PALABRAS_ESPANOLAS = frozenset(
    "que de la el los las un una no se en por para con del es ya al lo como "
    "más sin sobre está ruta equipo cambio lectura estado".split()
)


def _es_razonamiento_en_ingles(texto: str) -> bool:
    """Heurística conservadora: el modelo debía responder en español."""
    palabras = [
        "".join(c for c in palabra.lower() if c.isalpha())
        for palabra in texto.split()
    ]
    palabras = [palabra for palabra in palabras if palabra]
    if len(palabras) < 6:
        return False
    if any(palabra in _PALABRAS_ESPANOLAS for palabra in palabras):
        return False
    inglesas = sum(1 for palabra in palabras if palabra in _PALABRAS_INGLESAS)
    return inglesas / len(palabras) >= 0.2
