"""Prueba del grafo completo con LLM y herramientas simuladas (sin red real)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langgraph.types import Command

from agente.aprobaciones import GestorAprobaciones
from agente.catalogo import RUTAS_AUTORIZADAS
from agente.grafo import construir_grafo
from agente.llm import LlamadaHerramienta

ARG_R1 = {"equipo": "r1"}
ARG_T2 = {"equipo": "r1", "destino": "0.0.0.0/0", "siguiente_salto": "10.0.0.1"}


class LLMFalso:
    def __init__(self, respuesta_cambio: dict[str, Any] | None = None) -> None:
        self.llamadas_script: list[LlamadaHerramienta] = [
            LlamadaHerramienta("leer_estado_router", ARG_R1),
            respuesta_cambio
            or LlamadaHerramienta("configurar_ruta_estatica", ARG_T2),
        ]
        self.modelo = "qwen3:8b-falso"

    def chat(self, mensajes, herramientas=None, opciones=None):
        assert herramientas, "El agente debe declarar herramientas al modelo"
        return {"message": {"content": "", "tool_calls": []}}

    def llamadas(self, respuesta):
        return [self.llamadas_script.pop(0)] if self.llamadas_script else []

    @staticmethod
    def texto(respuesta):
        return ""


class RegistroFalso:
    def __init__(self) -> None:
        self.eventos: list[tuple[str, dict[str, Any]]] = []

    def evento(self, tipo: str, **datos: Any) -> None:
        self.eventos.append((tipo, datos))

    @property
    def tipos(self) -> list[str]:
        return [tipo for tipo, _ in self.eventos]


class GatewayFalso:
    def __init__(self) -> None:
        self.duracion_ms = 12
        self.lecturas = 0

    def ejecutar(self, nombre, argumentos, **kwargs):
        if nombre == "leer_estado_router":
            self.lecturas += 1
            ruta = "10.0.0.1" if self.lecturas > 1 else None
            return {
                "ok": True,
                "equipo": argumentos["equipo"],
                "plataforma": "cisco_ios",
                "interfaces": [
                    {"nombre": "Fa0/0", "estado": "up", "protocolo": "up", "ip": "10.0.0.2"},
                    {"nombre": "Fa0/1", "estado": "up", "protocolo": "up", "ip": "10.1.1.1"},
                ],
                "ruta_por_defecto": ruta,
                "errores": [],
            }
        return {
            "ok": True,
            "equipo": argumentos["equipo"],
            "destino": argumentos["destino"],
            "siguiente_salto": argumentos["siguiente_salto"],
            "changed": True,
            "verificada": True,
            "errores": [],
        }


class ControladorFalso:
    def __init__(self, respuesta_cambio=None) -> None:
        self.operador = "seidy"
        self.solicitud_id = "sol-prueba"
        self.llm = LLMFalso(respuesta_cambio)
        self.registro = RegistroFalso()
        self.aprobaciones = GestorAprobaciones()
        self.gateway = GatewayFalso()


def test_caso_completo_con_aprobacion():
    controlador = ControladorFalso()
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    salida = grafo.invoke({"instruccion": "Revisá r1", "operador": "seidy"}, config)
    propuesta = salida["__interrupt__"][0].value
    assert propuesta["operacion"] == "configurar_ruta_estatica"
    assert propuesta["argumentos"] == ARG_T2

    salida = grafo.invoke(
        Command(
            resume={
                "aprobacion_id": propuesta["aprobacion_id"],
                "aprobado": True,
                "operador": "seidy",
            }
        ),
        config,
    )
    assert "verificado" in salida["respuesta"]
    assert salida["verificacion"]["ruta_por_defecto"] == "10.0.0.1"
    assert controlador.gateway.lecturas == 2
    assert controlador.registro.tipos == [
        "solicitud",
        "lectura_previa",
        "propuesta",
        "aprobacion",
        "ejecucion",
        "verificacion",
        "resultado",
    ]


def test_rechazo_no_ejecuta_cambio():
    controlador = ControladorFalso()
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": "sol-rechazo"}}

    salida = grafo.invoke({"instruccion": "Revisá r1"}, config)
    propuesta = salida["__interrupt__"][0].value
    salida = grafo.invoke(
        Command(resume={"aprobacion_id": propuesta["aprobacion_id"], "aprobado": False}),
        config,
    )
    assert "no aprobó" in salida["respuesta"]
    assert "ejecucion" not in controlador.registro.tipos
    assert "verificacion" not in controlador.registro.tipos


def test_estado_ya_correcto_no_propone_cambio():
    controlador = ControladorFalso()
    controlador.gateway.lecturas = 1  # la primera lectura ya trae la ruta
    grafo = construir_grafo(controlador)
    salida = grafo.invoke({"instruccion": "Revisá r1"}, {"configurable": {"thread_id": "sol-ok"}})
    assert "__interrupt__" not in salida
    assert "ya existe" in salida["respuesta"]


def test_registro_jsonl_redacta_secretos(tmp_path: Path):
    from agente.controlador import RegistroSesion

    registro = RegistroSesion("sesion-prueba", tmp_path)
    registro.evento("ejecucion", password="super-secreto", destino="0.0.0.0/0")
    contenido = registro.ruta.read_text(encoding="utf-8")
    assert "super-secreto" not in contenido
    assert "<REDACTED>" in contenido
    assert json.loads(contenido.splitlines()[0])["evento"] == "ejecucion"


def test_tablas_de_rutas_coinciden_con_catalogo():
    from herramientas.configurar_ruta import RUTAS

    for equipo, datos in RUTAS.items():
        assert datos["siguiente_salto"] == RUTAS_AUTORIZADAS[equipo]["siguiente_salto"]
        assert datos["red_conectada"] == RUTAS_AUTORIZADAS[equipo]["red_conectada"]
