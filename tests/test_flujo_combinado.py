"""Caso combinado del P1 §4.3: T3 (switches) → T1 (R2) → T2 → T1."""

from __future__ import annotations

from typing import Any

from langgraph.types import Command

from agente.aprobaciones import GestorAprobaciones
from agente.grafo import construir_grafo
from agente.llm import LlamadaHerramienta

INSTRUCCION = (
    "La VLAN 30 está creada, pero el servidor no tiene salida. Revisá los switches y R2."
)
ARG_T3 = {"targets": ["sw1", "sw2"], "vlan_id": 30}
ARG_T1 = {"equipo": "r2"}
ARG_T2 = {"equipo": "r2", "destino": "0.0.0.0/0", "siguiente_salto": "10.1.1.1"}


class LLMFalso:
    modelo = "qwen3:8b-falso"

    def __init__(self) -> None:
        self.llamadas_script = [
            LlamadaHerramienta("leer_vlans_switches", ARG_T3),
            LlamadaHerramienta("leer_estado_router", ARG_T1),
            LlamadaHerramienta("configurar_ruta_estatica", ARG_T2),
        ]
        self.herramientas_pedidas: list[list[str]] = []

    def chat(self, mensajes, herramientas=None, opciones=None):
        assert herramientas
        self.herramientas_pedidas.append(
            [h["function"]["name"] for h in herramientas]
        )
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
        self.lecturas_router = 0
        self.lecturas_vlan = 0
        self.cambio_ejecutado = False

    def ejecutar(self, nombre, argumentos, **kwargs):
        if nombre == "leer_vlans_switches":
            self.lecturas_vlan += 1
            return {
                "ok": True,
                "operation": "leer_vlans",
                "vlan_id": argumentos["vlan_id"],
                "results": [
                    {"equipo": sw, "ok": True, "existe": True, "nombre": "SERVIDORES"}
                    for sw in argumentos["targets"]
                ],
                "errores": [],
            }
        if nombre == "leer_estado_router":
            self.lecturas_router += 1
            ruta = "10.1.1.1" if self.cambio_ejecutado else None
            return {
                "ok": True,
                "equipo": argumentos["equipo"],
                "plataforma": "cisco_ios",
                "interfaces": [
                    {
                        "nombre": "FastEthernet0/0",
                        "estado": "up",
                        "protocolo": "up",
                        "ip": "10.1.1.2",
                    },
                    {
                        "nombre": "FastEthernet0/1.30",
                        "estado": "up",
                        "protocolo": "up",
                        "ip": "192.168.30.1",
                    },
                ],
                "ruta_por_defecto": ruta,
                "errores": [],
            }
        self.cambio_ejecutado = True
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
    def __init__(self) -> None:
        self.operador = "seidy"
        self.solicitud_id = "sol-combinado"
        self.llm = LLMFalso()
        self.registro = RegistroFalso()
        self.aprobaciones = GestorAprobaciones()
        self.gateway = GatewayFalso()


def test_caso_combinado_lee_switches_y_router_antes_del_cambio():
    controlador = ControladorFalso()
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    salida = grafo.invoke({"instruccion": INSTRUCCION}, config)
    propuesta = salida["__interrupt__"][0].value
    assert propuesta["operacion"] == "configurar_ruta_estatica"
    assert propuesta["argumentos"] == ARG_T2
    assert propuesta["resumen_lectura"]["switches"] == {
        "sw1": {"existe": True, "nombre": "SERVIDORES"},
        "sw2": {"existe": True, "nombre": "SERVIDORES"},
    }
    assert controlador.llm.herramientas_pedidas[1] == ["leer_estado_router"]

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
    assert "Comprobación previa" in salida["respuesta"]
    assert "SERVIDORES" in salida["respuesta"]
    assert controlador.gateway.lecturas_vlan == 1
    assert controlador.gateway.lecturas_router == 2
    assert controlador.registro.eventos == [
        "solicitud",
        "lectura_previa",
        "solicitud",
        "lectura_previa",
        "propuesta",
        "aprobacion",
        "ejecucion",
        "verificacion",
        "resultado",
    ]
