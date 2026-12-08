"""Gateway: ejecución fija, aprobación obligatoria y salida validada."""

from __future__ import annotations

import json

import pytest

from agente.aprobaciones import AprobacionNoValida, GestorAprobaciones
from agente.gateway import ErrorEjecucion, Gateway, RAIZ
from agente.validaciones import ErrorValidacion

ARG_T2 = {"equipo": "r1", "destino": "0.0.0.0/0", "siguiente_salto": "10.0.0.1"}

PREESTADO = {
    "ok": True,
    "equipo": "r1",
    "plataforma": "cisco_ios",
    "interfaces": [
        {"nombre": "Fa0/0", "estado": "up", "protocolo": "up", "ip": "10.0.0.2"},
        {"nombre": "Fa0/1", "estado": "up", "protocolo": "up", "ip": "10.1.1.1"},
    ],
    "ruta_por_defecto": None,
    "errores": [],
}

SALIDA_T2 = {
    "ok": True,
    "equipo": "r1",
    "destino": "0.0.0.0/0",
    "siguiente_salto": "10.0.0.1",
    "changed": True,
    "verificada": True,
    "errores": [],
}

ARG_T6 = {"equipo": "r2", "host": "192.168.10.10"}
SALIDA_T6 = {
    "ok": True,
    "operation": "bloquear_internet_pc1",
    "equipo": "r2",
    "acl": "NETAGENT_PC1",
    "host": "192.168.10.10",
    "changed": True,
    "verificada": True,
    "results": [{"equipo": "r2", "ok": True, "changed": True, "verificada": True}],
    "errores": [],
}
PREESTADO_R2 = {
    **PREESTADO,
    "equipo": "r2",
    "acl_pc1": {
        "nombre": "NETAGENT_PC1",
        "host": "192.168.10.10",
        "ace": "permit",
        "aplicada": True,
        "internet_permitido": True,
    },
}


class ProcesoFalso:
    def __init__(self, salida: dict, codigo: int = 0) -> None:
        self.returncode = codigo
        self.stdout = json.dumps(salida, ensure_ascii=False)
        self.stderr = ""


def _instalar_proceso(monkeypatch, salida: dict, codigo: int = 0):
    vistos: list[list[str]] = []

    def ejecutar(argv, **kwargs):
        assert kwargs["shell"] is False
        assert isinstance(argv, list)
        assert kwargs["cwd"] == RAIZ
        vistos.append(argv)
        return ProcesoFalso(salida, codigo)

    monkeypatch.setattr("agente.gateway.subprocess.run", ejecutar)
    return vistos


def test_lectura_pasa_y_cambio_exige_aprobacion(monkeypatch):
    argv_vistos = _instalar_proceso(monkeypatch, PREESTADO)
    gestor = GestorAprobaciones()
    gateway = Gateway(gestor)

    lectura = gateway.ejecutar(
        "leer_estado_router", {"equipo": "r1"}, operador="seidy", solicitud_id="sol-1"
    )
    assert lectura["ok"] is True
    assert argv_vistos[-1][1].endswith("estado_router.py")

    with pytest.raises(ErrorEjecucion, match="aprobación"):
        gateway.ejecutar(
            "configurar_ruta_estatica",
            ARG_T2,
            operador="seidy",
            solicitud_id="sol-1",
            preestado=PREESTADO,
        )

    aprobacion = gestor.emitir("configurar_ruta_estatica", ARG_T2, "seidy", "sol-1")
    decision = {"aprobacion_id": aprobacion.id, "aprobado": True}
    argv_cambio = _instalar_proceso(monkeypatch, SALIDA_T2)
    cambio = gateway.ejecutar(
        "configurar_ruta_estatica",
        ARG_T2,
        operador="seidy",
        solicitud_id="sol-1",
        decision=decision,
        preestado=PREESTADO,
    )
    assert cambio["changed"] is True and cambio["verificada"] is True
    assert argv_cambio[-1][1].endswith("configurar_ruta.py")
    assert "--destino" in argv_cambio[-1]
    assert "--aprobado-por-agente" in argv_cambio[-1]

    with pytest.raises(AprobacionNoValida):
        gateway.ejecutar(
            "configurar_ruta_estatica",
            ARG_T2,
            operador="seidy",
            solicitud_id="sol-1",
            decision=decision,
            preestado=PREESTADO,
        )


def test_cambio_bloqueado_si_el_preestado_no_es_valido(monkeypatch):
    _instalar_proceso(monkeypatch, SALIDA_T2)
    gateway = Gateway(GestorAprobaciones())
    aprobacion = gateway.aprobaciones.emitir(
        "configurar_ruta_estatica", ARG_T2, "seidy", "sol-2"
    )
    decision = {"aprobacion_id": aprobacion.id, "aprobado": True}

    with pytest.raises(ErrorEjecucion, match="previa"):
        gateway.ejecutar(
            "configurar_ruta_estatica",
            ARG_T2,
            operador="seidy",
            solicitud_id="sol-2",
            decision=decision,
        )

    preestado_ya_correcto = {**PREESTADO, "ruta_por_defecto": "10.0.0.1"}
    with pytest.raises(ErrorEjecucion, match="ya existe"):
        gateway.ejecutar(
            "configurar_ruta_estatica",
            ARG_T2,
            operador="seidy",
            solicitud_id="sol-2",
            decision=decision,
            preestado=preestado_ya_correcto,
        )


def test_acl_exige_preestado_y_rechaza_estado_ya_deseado(monkeypatch):
    vistos: list[dict] = []

    def ejecutar_playbook_falso(archivo, nombre, argumentos, **kwargs):
        vistos.append({"archivo": archivo, "nombre": nombre, "argumentos": argumentos})
        return SALIDA_T6

    monkeypatch.setattr(
        "agente.ejecutar_playbook.ejecutar_playbook", ejecutar_playbook_falso
    )
    gateway = Gateway(GestorAprobaciones())
    aprobacion = gateway.aprobaciones.emitir(
        "bloquear_internet_pc1", ARG_T6, "seidy", "sol-acl"
    )
    decision = {"aprobacion_id": aprobacion.id, "aprobado": True}

    with pytest.raises(ErrorEjecucion, match="previa"):
        gateway.ejecutar(
            "bloquear_internet_pc1",
            ARG_T6,
            operador="seidy",
            solicitud_id="sol-acl",
            decision=decision,
        )

    ya_bloqueado = {
        **PREESTADO_R2,
        "acl_pc1": {**PREESTADO_R2["acl_pc1"], "internet_permitido": False, "ace": "deny"},
    }
    with pytest.raises(ErrorEjecucion, match="ya existe"):
        gateway.ejecutar(
            "bloquear_internet_pc1",
            ARG_T6,
            operador="seidy",
            solicitud_id="sol-acl",
            decision=decision,
            preestado=ya_bloqueado,
        )

    cambio = gateway.ejecutar(
        "bloquear_internet_pc1",
        ARG_T6,
        operador="seidy",
        solicitud_id="sol-acl",
        decision=decision,
        preestado=PREESTADO_R2,
    )
    assert cambio["changed"] is True
    assert vistos == [
        {
            "archivo": "bloquear_internet_pc1.yml",
            "nombre": "bloquear_internet_pc1",
            "argumentos": ARG_T6,
        }
    ]


def test_gateway_rechaza_salida_incompleta(monkeypatch):
    _instalar_proceso(monkeypatch, {"ok": True, "errores": []})
    gateway = Gateway(GestorAprobaciones())
    with pytest.raises(ErrorValidacion):
        gateway.ejecutar(
            "leer_estado_router", {"equipo": "r1"}, operador="seidy", solicitud_id="sol-3"
        )


def test_fallo_de_red_se_devuelve_como_ok_false(monkeypatch):
    salida = {**PREESTADO, "ok": False, "errores": ["Se agotó el tiempo de espera."]}
    _instalar_proceso(monkeypatch, salida, codigo=1)
    gateway = Gateway(GestorAprobaciones())
    resultado = gateway.ejecutar(
        "leer_estado_router", {"equipo": "r1"}, operador="seidy", solicitud_id="sol-4"
    )
    assert resultado["ok"] is False
    assert resultado["errores"]


def test_acl_compartida_conserva_el_estado_de_los_demas_hosts():
    from agente.catalogo import HOSTS_AUTORIZADOS
    from agente.ejecutar_playbook import _construir_aces

    preestado = {
        "ok": True,
        "acls": {
            host: {"ace": "permit", "internet_permitido": True}
            for host in HOSTS_AUTORIZADOS
        },
    }
    preestado["acls"]["192.168.10.10"] = {
        "ace": "deny",
        "internet_permitido": False,
    }

    aces = _construir_aces("bloquear_internet_pc1", "192.168.20.10", preestado)
    grants = {
        ace["source"]["host"]: ace["grant"]
        for ace in aces
        if "host" in ace["source"]
    }
    assert grants == {
        "192.168.10.10": "deny",
        "192.168.20.10": "deny",
        "192.168.30.10": "permit",
    }
    assert aces[-1]["sequence"] == 100
    assert aces[-1]["grant"] == "permit"
