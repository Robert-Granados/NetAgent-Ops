"""Contratos del catálogo, validaciones y aprobaciones (sin tocar la red)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from agente.aprobaciones import (
    AprobacionDenegada,
    AprobacionExpirada,
    AprobacionNoValida,
    GestorAprobaciones,
)
from agente.catalogo import CATALOGO, definiciones
from agente.llm import ClienteOllama, ErrorLLM
from agente.validaciones import ErrorValidacion, validar_llamada, validar_salida


def test_catalogo_cierra_seis_herramientas():
    assert set(CATALOGO) == {
        "leer_estado_router",
        "configurar_ruta_estatica",
        "leer_vlans_switches",
        "crear_vlan_switches",
        "permitir_internet_pc1",
        "bloquear_internet_pc1",
    }
    definiciones_llm = definiciones()
    assert len(definiciones_llm) == 6
    for definicion in definiciones_llm:
        funcion = definicion["function"]
        assert definicion["type"] == "function"
        assert funcion["parameters"]["additionalProperties"] is False
        assert funcion["name"] in CATALOGO
    assert {h.tipo for h in CATALOGO.values()} == {"lectura", "cambio"}


@pytest.mark.parametrize(
    "nombre, argumentos",
    [
        ("leer_estado_router", {"equipo": "r9"}),
        ("leer_estado_router", {"equipo": "10.1.1.1"}),
        ("leer_estado_router", {"equipo": "r1", "debug": True}),
        ("configurar_ruta_estatica", {"equipo": "r1", "destino": "0.0.0.0/0", "siguiente_salto": "10.1.1.1"}),
        ("configurar_ruta_estatica", {"equipo": "r2", "destino": "192.168.10.0/24", "siguiente_salto": "10.1.1.1"}),
        ("leer_vlans_switches", {"targets": ["sw1", "sw1"], "vlan_id": 30}),
        ("leer_vlans_switches", {"targets": ["r1"], "vlan_id": 30}),
        ("crear_vlan_switches", {"targets": ["sw1"], "vlan_id": 99, "vlan_name": "GESTION"}),
        ("crear_vlan_switches", {"targets": ["sw1"], "vlan_id": 1003, "vlan_name": "RESERVADA"}),
        ("crear_vlan_switches", {"targets": ["sw1"], "vlan_id": 30, "vlan_name": "servidores"}),
        ("permitir_internet_pc1", {"equipo": "r1", "host": "192.168.10.10"}),
        ("bloquear_internet_pc1", {"equipo": "r2", "host": "192.168.10.11"}),
        ("permitir_internet_pc1", {"equipo": "r2", "host": "192.168.10.10", "acl": "OTRA"}),
    ],
)
def test_llamadas_invalidas_se_rechazan(nombre, argumentos):
    with pytest.raises(ErrorValidacion):
        validar_llamada(nombre, argumentos)


def test_llamadas_validas_se_normalizan():
    ficha, args = validar_llamada(
        "configurar_ruta_estatica",
        {"equipo": "r2", "destino": "0.0.0.0/0", "siguiente_salto": "10.1.1.1"},
    )
    assert ficha.tipo == "cambio"
    assert args == {"equipo": "r2", "destino": "0.0.0.0/0", "siguiente_salto": "10.1.1.1"}

    _, args_vlan = validar_llamada(
        "crear_vlan_switches",
        {"targets": ["sw1", "sw2"], "vlan_id": 30, "vlan_name": "SERVIDORES"},
    )
    assert args_vlan["vlan_id"] == 30

    for nombre in ("permitir_internet_pc1", "bloquear_internet_pc1"):
        for host in ("192.168.10.10", "192.168.20.10", "192.168.30.10"):
            _, args_acl = validar_llamada(nombre, {"equipo": "r2", "host": host})
            assert args_acl == {"equipo": "r2", "host": host}


def test_validacion_de_salidas():
    salida_t1 = {
        "ok": True,
        "equipo": "r1",
        "plataforma": "cisco_ios",
        "interfaces": [{"nombre": "Fa0/0", "estado": "up", "protocolo": "up", "ip": "10.0.0.2"}],
        "ruta_por_defecto": None,
        "errores": [],
    }
    assert validar_salida("leer_estado_router", salida_t1) is salida_t1
    with pytest.raises(ErrorValidacion):
        validar_salida("leer_estado_router", {"ok": True, "errores": []})

    salida_t2 = {
        "ok": True,
        "equipo": "r1",
        "destino": "0.0.0.0/0",
        "siguiente_salto": "10.0.0.1",
        "changed": True,
        "verificada": True,
        "errores": [],
    }
    assert validar_salida("configurar_ruta_estatica", salida_t2) is salida_t2
    salida_t2["verificada"] = "true"
    with pytest.raises(ErrorValidacion):
        validar_salida("configurar_ruta_estatica", salida_t2)

    salida_t1_acl = {
        **salida_t1,
        "equipo": "r2",
        "acl_pc1": {
            "nombre": "NETAGENT_PC1",
            "host": "192.168.10.10",
            "ace": "deny",
            "aplicada": True,
            "internet_permitido": False,
        },
    }
    assert validar_salida("leer_estado_router", salida_t1_acl) is salida_t1_acl

    salida_acl = {
        "ok": True,
        "operation": "bloquear_internet_pc1",
        "equipo": "r2",
        "acl": "NETAGENT_PC1",
        "host": "192.168.10.10",
        "changed": True,
        "verificada": True,
        "results": [
            {"equipo": "r2", "ok": True, "changed": True, "verificada": True}
        ],
        "errores": [],
    }
    assert validar_salida("bloquear_internet_pc1", salida_acl) is salida_acl
    salida_acl["host"] = "192.168.10.11"
    with pytest.raises(ErrorValidacion):
        validar_salida("bloquear_internet_pc1", salida_acl)


def test_validacion_de_acl_compartida_para_varios_hosts():
    salida_t1 = {
        "ok": True,
        "equipo": "r2",
        "plataforma": "cisco_ios",
        "interfaces": [],
        "ruta_por_defecto": None,
        "acl_pc1": {
            "nombre": "NETAGENT_PC1",
            "host": "192.168.10.10",
            "ace": "deny",
            "aplicada": True,
            "internet_permitido": False,
        },
        "acls": {
            "192.168.10.10": {
                "nombre": "NETAGENT_PC1",
                "host": "192.168.10.10",
                "ace": "deny",
                "aplicada": True,
                "internet_permitido": False,
            },
            "192.168.20.10": {
                "nombre": "NETAGENT_PC1",
                "host": "192.168.20.10",
                "ace": "permit",
                "aplicada": True,
                "internet_permitido": True,
            },
            "192.168.30.10": {
                "nombre": "NETAGENT_PC1",
                "host": "192.168.30.10",
                "ace": None,
                "aplicada": True,
                "internet_permitido": False,
            },
        },
        "errores": [],
    }
    assert validar_salida("leer_estado_router", salida_t1) is salida_t1

    salida_acl = {
        "ok": True,
        "operation": "bloquear_internet_pc1",
        "equipo": "r2",
        "acl": "NETAGENT_PC1",
        "host": "192.168.20.10",
        "changed": True,
        "verificada": True,
        "results": [
            {"equipo": "r2", "ok": True, "changed": True, "verificada": True}
        ],
        "errores": [],
    }
    assert validar_salida("bloquear_internet_pc1", salida_acl) is salida_acl

    salida_t1["acls"]["192.168.40.10"] = salida_t1["acls"]["192.168.20.10"]
    with pytest.raises(ErrorValidacion):
        validar_salida("leer_estado_router", salida_t1)


def test_extraccion_de_tool_calls():
    cliente = ClienteOllama()
    respuesta = {
        "message": {
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "function": {"name": "leer_estado_router", "arguments": {"equipo": "r1"}},
                }
            ],
        }
    }
    llamadas = cliente.llamadas(respuesta)
    assert len(llamadas) == 1
    assert llamadas[0].nombre == "leer_estado_router"
    assert llamadas[0].argumentos == {"equipo": "r1"}

    respuesta["message"]["tool_calls"][0]["function"]["arguments"] = '{"equipo": "r2"}'
    assert cliente.llamadas(respuesta)[0].argumentos == {"equipo": "r2"}
    with pytest.raises(ErrorLLM):
        cliente.llamadas({"message": {"tool_calls": [{"function": {"name": "x", "arguments": "{"}}]}})


def test_aprobacion_unico_uso_y_vinculacion():
    gestor = GestorAprobaciones()
    aprobacion = gestor.emitir(
        "configurar_ruta_estatica",
        {"equipo": "r1", "destino": "0.0.0.0/0", "siguiente_salto": "10.0.0.1"},
        "seidy",
        "sol-1",
    )
    kwargs = dict(
        operacion="configurar_ruta_estatica",
        argumentos={"siguiente_salto": "10.0.0.1", "equipo": "r1", "destino": "0.0.0.0/0"},
        operador="seidy",
        solicitud_id="sol-1",
    )
    assert gestor.resolver(aprobacion.id, True, **kwargs).decision is True
    with pytest.raises(AprobacionNoValida):
        gestor.resolver(aprobacion.id, True, **kwargs)

    otra = gestor.emitir("configurar_ruta_estatica", kwargs["argumentos"], "seidy", "sol-1")
    with pytest.raises(AprobacionNoValida):
        gestor.resolver(otra.id, True, **{**kwargs, "operador": "otro"})
    with pytest.raises(AprobacionDenegada):
        gestor.resolver(otra.id, False, **kwargs)


def test_aprobacion_caduca():
    momentos = iter(
        [
            datetime.now(timezone.utc),
            datetime.now(timezone.utc) + timedelta(minutes=6),
        ]
    )
    gestor = GestorAprobaciones(reloj=lambda: next(momentos))
    aprobacion = gestor.emitir("crear_vlan_switches", {"vlan_id": 30}, "seidy", "sol-2")
    with pytest.raises(AprobacionExpirada):
        gestor.resolver(
            aprobacion.id,
            True,
            operacion="crear_vlan_switches",
            argumentos={"vlan_id": 30},
            operador="seidy",
            solicitud_id="sol-2",
        )


def test_publicacion_de_aprobacion_no_contiene_secretos():
    gestor = GestorAprobaciones()
    aprobacion = gestor.emitir("leer_estado_router", {"equipo": "r1"}, "seidy", "sol-3")
    publica = json.dumps(aprobacion.publica(), ensure_ascii=False)
    assert "password" not in publica.lower()
