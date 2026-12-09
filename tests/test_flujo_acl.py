"""T5/T6: lectura de r2 -> propuesta de ACL -> aprobación -> verificación."""

from __future__ import annotations

from typing import Any

from langgraph.types import Command

from agente.aprobaciones import GestorAprobaciones
from agente.catalogo import HOSTS_AUTORIZADOS
from agente.grafo import construir_grafo
from agente.llm import LlamadaHerramienta

ARG_T1 = {"equipo": "r2"}
ARG_ACL = {"equipo": "r2", "host": "192.168.10.10"}


class LLMFalso:
    modelo = "qwen3:8b-falso"

    def __init__(self, *llamadas: LlamadaHerramienta) -> None:
        self.llamadas_script = list(llamadas)

    def chat(self, mensajes, herramientas=None, opciones=None):
        return {"message": {"content": "", "tool_calls": []}}

    def llamadas(self, respuesta):
        return [self.llamadas_script.pop(0)] if self.llamadas_script else []

    @staticmethod
    def texto(respuesta):
        return ""


class LLMFalsoConRefuerzo(LLMFalso):
    """Simula el caso real: el modelo responde texto y luego usa `tool_calls`."""

    def __init__(self, *llamadas: LlamadaHerramienta) -> None:
        super().__init__(*llamadas)
        self.reforzos = 0

    def chat_reforzado(self, mensajes, herramientas):
        self.reforzos += 1
        return {
            "message": {
                "tool_calls": [
                    {
                        "function": {
                            "name": "permitir_internet_pc1",
                            "arguments": ARG_ACL,
                        }
                    }
                ]
            }
        }

    def llamadas(self, respuesta):
        crudas = (respuesta.get("message") or {}).get("tool_calls") or []
        if crudas:
            funcion = crudas[0]["function"]
            return [LlamadaHerramienta(funcion["name"], funcion["arguments"])]
        return super().llamadas(respuesta)


class RegistroFalso:
    def __init__(self) -> None:
        self.eventos: list[str] = []

    def evento(self, tipo: str, **datos: Any) -> None:
        self.eventos.append(tipo)


class GatewayFalso:
    def __init__(self, permitido: bool, host: str = "192.168.10.10") -> None:
        self.duracion_ms = 4
        self.host = host
        self.estados = {h: True for h in HOSTS_AUTORIZADOS}
        self.estados[host] = permitido
        self.cambios = 0

    def _acls(self) -> dict[str, Any]:
        return {
            h: {
                "nombre": "NETAGENT_PC1",
                "host": h,
                "alias": HOSTS_AUTORIZADOS[h]["alias"],
                "ace": "permit" if self.estados[h] else "deny",
                "aplicada": True,
                "internet_permitido": self.estados[h],
            }
            for h in HOSTS_AUTORIZADOS
        }

    def estado_router(self) -> dict[str, Any]:
        acls = self._acls()
        return {
            "ok": True,
            "equipo": "r2",
            "plataforma": "cisco_ios",
            "interfaces": [
                {"nombre": "Fa0/0", "estado": "up", "protocolo": "up", "ip": "10.1.1.2"},
                {
                    "nombre": "Fa0/1.10",
                    "estado": "up",
                    "protocolo": "up",
                    "ip": "192.168.10.1",
                },
            ],
            "ruta_por_defecto": "10.1.1.1",
            "acl_pc1": acls["192.168.10.10"],
            "acls": acls,
            "errores": [],
        }

    def ejecutar(self, nombre, argumentos, **kwargs):
        if nombre == "leer_estado_router":
            return self.estado_router()
        self.cambios += 1
        host = argumentos["host"]
        self.estados[host] = nombre == "permitir_internet_pc1"
        return {
            "ok": True,
            "operation": nombre,
            "equipo": "r2",
            "acl": "NETAGENT_PC1",
            "host": host,
            "acls": self._acls(),
            "changed": True,
            "verificada": True,
            "results": [
                {"equipo": "r2", "ok": True, "changed": True, "verificada": True}
            ],
            "errores": [],
        }


class ControladorFalso:
    def __init__(
        self,
        *llamadas: LlamadaHerramienta,
        permitido: bool = False,
        llm=None,
        host: str = "192.168.10.10",
    ) -> None:
        self.operador = "seidy"
        self.solicitud_id = "sol-acl"
        self.llm = llm or LLMFalso(*llamadas)
        self.registro = RegistroFalso()
        self.aprobaciones = GestorAprobaciones()
        self.gateway = GatewayFalso(permitido, host=host)


def test_permitir_internet_pc1_verifica_la_acl():
    controlador = ControladorFalso(
        LlamadaHerramienta("leer_estado_router", ARG_T1),
        LlamadaHerramienta("permitir_internet_pc1", ARG_ACL),
        permitido=False,
    )
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}
    instruccion = "Dale acceso a Internet a PC1 en r2"

    salida = grafo.invoke({"instruccion": instruccion}, config)
    propuesta = salida["__interrupt__"][0].value
    assert propuesta["operacion"] == "permitir_internet_pc1"
    assert propuesta["argumentos"] == ARG_ACL
    assert propuesta["resumen_lectura"]["estado_actual"] == "bloqueado"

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
    assert "NETAGENT_PC1" in salida["respuesta"]
    assert "PC1" in salida["respuesta"]
    assert controlador.gateway.cambios == 1
    assert controlador.registro.eventos == [
        "solicitud",
        "lectura_previa",
        "propuesta",
        "aprobacion",
        "ejecucion",
        "verificacion",
        "resultado",
    ]


def test_bloquear_internet_pc1_verifica_la_acl():
    controlador = ControladorFalso(
        LlamadaHerramienta("leer_estado_router", ARG_T1),
        LlamadaHerramienta("bloquear_internet_pc1", ARG_ACL),
        permitido=True,
    )
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    salida = grafo.invoke(
        {"instruccion": "Bloqueá el acceso a Internet de PC1 en r2"}, config
    )
    propuesta = salida["__interrupt__"][0].value
    assert propuesta["operacion"] == "bloquear_internet_pc1"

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
    assert "bloquea a PC1" in salida["respuesta"]
    assert controlador.gateway.cambios == 1


def test_reintenta_tool_calls_si_el_modelo_respondio_texto():
    llm = LLMFalsoConRefuerzo(LlamadaHerramienta("leer_estado_router", ARG_T1))
    controlador = ControladorFalso(llm=llm, permitido=False)
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    salida = grafo.invoke({"instruccion": "Dale acceso a Internet a PC1"}, config)
    propuesta = salida["__interrupt__"][0].value
    assert propuesta["operacion"] == "permitir_internet_pc1"
    assert llm.reforzos == 1
    assert controlador.gateway.cambios == 0


def test_no_propone_cambio_si_el_estado_ya_es_el_deseado():
    controlador = ControladorFalso(
        LlamadaHerramienta("leer_estado_router", ARG_T1),
        LlamadaHerramienta("permitir_internet_pc1", ARG_ACL),
        permitido=True,
    )
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    salida = grafo.invoke({"instruccion": "Dale acceso a Internet a PC1"}, config)
    assert "__interrupt__" not in salida
    assert "ya está aplicado" in salida["respuesta"]
    assert controlador.gateway.cambios == 0


def test_bloquear_internet_de_pc_admin_verifica_su_host():
    arg_admin = {"equipo": "r2", "host": "192.168.20.10"}
    controlador = ControladorFalso(
        LlamadaHerramienta("leer_estado_router", ARG_T1),
        LlamadaHerramienta("bloquear_internet_pc1", arg_admin),
        permitido=True,
        host="192.168.20.10",
    )
    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    salida = grafo.invoke(
        {"instruccion": "Bloqueá el acceso a Internet de PC-ADMIN en r2"}, config
    )
    propuesta = salida["__interrupt__"][0].value
    assert propuesta["argumentos"] == arg_admin
    assert propuesta["resumen_lectura"]["alias"] == "PC-ADMIN"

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
    assert "PC-ADMIN (192.168.20.10)" in salida["respuesta"]
    assert controlador.gateway.cambios == 1
