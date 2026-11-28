"""Flujo T3/T4 del grafo con LLM y gateway simulados (sin red)."""

from __future__ import annotations

from typing import Any

from langgraph.types import Command

from agente.aprobaciones import GestorAprobaciones
from agente.grafo import construir_grafo
from agente.llm import LlamadaHerramienta

ARG_T3 = {"targets": ["sw1", "sw2"], "vlan_id": 40}
ARG_T4 = {"targets": ["sw1", "sw2"], "vlan_id": 40, "vlan_name": "ALMACENAMIENTO"}


class LLMFalso:
    modelo = "qwen3:8b-falso"

    def __init__(self, propone_cambio: bool = True) -> None:
        self.llamadas_script = [
            LlamadaHerramienta("leer_vlans_switches", ARG_T3)
        ]
        if propone_cambio:
            self.llamadas_script.append(LlamadaHerramienta("crear_vlan_switches", ARG_T4))

    def chat(self, mensajes, herramientas=None, opciones=None):
        assert herramientas
        return {"message": {"content": "", "tool_calls": []}}

    def llamadas(self, respuesta):
        return [self.llamadas_script.pop(0)] if self.llamadas_script else []

    @staticmethod
    def texto(respuesta):
        return ""


class RegistroFalso:
    def __init__(self) -> None:
        self.eventos: list[str] = []

    def evento(self, tipo: str, **datos: Any) -> None:
        self.eventos.append(tipo)


class GatewayFalso:
    def __init__(self) -> None:
        self.duracion_ms = 5
        self.lecturas = 0

    def ejecutar(self, nombre, argumentos, **kwargs):
        if nombre == "leer_vlans_switches":
            self.lecturas += 1
            existe = self.lecturas > 1
            nombre_vlan = "ALMACENAMIENTO" if existe else None
            return {
                "ok": True,
                "operation": "leer_vlans",
                "vlan_id": argumentos["vlan_id"],
                "results": [
                    {
                        "equipo": switch,
                        "ok": True,
                        "existe": existe,
                        "nombre": nombre_vlan,
                    }
                    for switch in argumentos["targets"]
                ],
                "errores": [],
            }
        return {
            "ok": True,
            "operation": "crear_vlan",
            "vlan_id": argumentos["vlan_id"],
            "vlan_name": argumentos["vlan_name"],
            "results": [
                {"equipo": switch, "ok": True, "changed": True, "verificada": True}
                for switch in argumentos["targets"]
            ],
            "errores": [],
        }


class ControladorFalso:
    def __init__(self, propone_cambio: bool = True) -> None:
        self.operador = "seidy"
        self.solicitud_id = "sol-vlan-prueba"
        self.llm = LLMFalso(propone_cambio)
        self.registro = RegistroFalso()
        self.aprobaciones = GestorAprobaciones()
        self.gateway = GatewayFalso()


def test_caso_vlan_completo_con_aprobacion():
    controlador = ControladorFalso()
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    salida = grafo.invoke({"instruccion": "Creá la VLAN 40 en los switches"}, config)
    propuesta = salida["__interrupt__"][0].value
    assert propuesta["operacion"] == "crear_vlan_switches"
    assert propuesta["argumentos"] == ARG_T4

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
    assert "ALMACENAMIENTO" in salida["respuesta"]
    assert controlador.gateway.lecturas == 2
    assert controlador.registro.eventos == [
        "solicitud",
        "lectura_previa",
        "propuesta",
        "aprobacion",
        "ejecucion",
        "verificacion",
        "resultado",
    ]


def test_vlan_ya_presente_no_propone_cambio():
    controlador = ControladorFalso()  # el modelo propone el cambio igual
    controlador.gateway.lecturas = 1  # pero la lectura ya trae la VLAN creada
    grafo = construir_grafo(controlador)
    salida = grafo.invoke(
        {"instruccion": "Revisá la VLAN 40"},
        {"configurable": {"thread_id": "sol-vlan-ok"}},
    )
    assert "__interrupt__" not in salida
    assert "ya existe" in salida["respuesta"]
