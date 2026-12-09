"""Validación local y estricta de llamadas y salidas del catálogo (P2 R3).

Toda decisión del LLM se valida aquí antes de tocar la red: nombre registrado,
argumentos exactos, alias del inventario, rangos y pares autorizados. La salida
de cada herramienta también se valida antes de volver al modelo.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from .catalogo import (
    ACL_PC1,
    HOSTS_AUTORIZADOS,
    RUTAS_AUTORIZADAS,
    ROLES_PERMITIDOS,
    ROUTERS,
    SWITCHES,
    VLANES_RESERVADAS,
    VLAN_GESTION,
    Herramienta,
    HerramientaDesconocida,
    obtener,
)

__all__ = [
    "ErrorValidacion",
    "validar_equipo",
    "validar_host",
    "validar_targets",
    "validar_vlan_id",
    "validar_vlan_name",
    "validar_ruta",
    "validar_rol",
    "validar_llamada",
    "validar_salida",
]

PATRON_VLAN_NAME = re.compile(r"^[A-Z][A-Z0-9_-]{0,31}$")


class ErrorValidacion(ValueError):
    """La llamada o la salida no cumple el contrato del catálogo."""


def _es_entero(valor: Any) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


def validar_equipo(equipo: Any) -> str:
    if not isinstance(equipo, str) or equipo not in ROUTERS:
        raise ErrorValidacion(
            f"Equipo no autorizado: {equipo!r}. Use uno de {', '.join(ROUTERS)}."
        )
    return equipo


def validar_host(host: Any) -> str:
    if not isinstance(host, str) or host not in HOSTS_AUTORIZADOS:
        raise ErrorValidacion(
            "Host no autorizado para la ACL: "
            f"{host!r}. Permitidos: {', '.join(HOSTS_AUTORIZADOS)}."
        )
    return host


def _validar_acl_host(acl: Any, contexto: str) -> dict[str, Any]:
    _requerir(acl, ("nombre", "host", "ace", "aplicada", "internet_permitido"), contexto)
    if acl["nombre"] != ACL_PC1 or acl["host"] not in HOSTS_AUTORIZADOS:
        raise ErrorValidacion(f"{contexto}: ACL o host inesperado.")
    if acl["ace"] is not None and acl["ace"] not in ("permit", "deny", "indeterminado"):
        raise ErrorValidacion(f"{contexto}: ace inválido.")
    if not isinstance(acl["aplicada"], bool):
        raise ErrorValidacion(f"{contexto}: aplicada debe ser bool.")
    if acl["internet_permitido"] is not None and not isinstance(
        acl["internet_permitido"], bool
    ):
        raise ErrorValidacion(f"{contexto}: internet_permitido inválido.")
    return acl


def validar_rol(rol: str, herramienta: Herramienta | str) -> None:
    ficha = obtener(herramienta) if isinstance(herramienta, str) else herramienta
    if rol not in ROLES_PERMITIDOS or rol not in ficha.roles:
        raise ErrorValidacion(
            f"El rol {rol!r} no está autorizado para {ficha.nombre}."
        )


def validar_targets(targets: Any) -> list[str]:
    if not isinstance(targets, list) or not 1 <= len(targets) <= 8:
        raise ErrorValidacion("targets debe ser una lista de 1 a 8 elementos.")
    if any(not isinstance(t, str) or t not in SWITCHES for t in targets):
        raise ErrorValidacion(
            f"targets contiene un switch fuera del inventario. Permitidos: {', '.join(SWITCHES)}."
        )
    if len(set(targets)) != len(targets):
        raise ErrorValidacion("targets no puede repetir switches.")
    return list(targets)


def validar_vlan_id(valor: Any, *, crear: bool = False) -> int:
    if not _es_entero(valor):
        raise ErrorValidacion("vlan_id debe ser un entero (no booleano).")
    minimo = 2 if crear else 1
    if not minimo <= valor <= 4094:
        raise ErrorValidacion(f"vlan_id {valor} fuera del rango {minimo}-4094.")
    if valor in VLANES_RESERVADAS:
        raise ErrorValidacion(f"vlan_id {valor} está reservada (1002-1005).")
    if crear and valor == VLAN_GESTION:
        raise ErrorValidacion(
            f"vlan_id {valor} es la VLAN de gestión y no puede ser creada por el agente."
        )
    return valor


def validar_vlan_name(valor: Any) -> str:
    if not isinstance(valor, str) or not PATRON_VLAN_NAME.fullmatch(valor):
        raise ErrorValidacion(
            "vlan_name debe coincidir con ^[A-Z][A-Z0-9_-]{0,31}$ (p. ej. SERVIDORES)."
        )
    return valor


def validar_destino(destino: Any) -> str:
    if not isinstance(destino, str):
        raise ErrorValidacion("destino debe ser una red IPv4 en notación prefijo.")
    try:
        red = ipaddress.ip_network(destino, strict=True)
    except ValueError as error:
        raise ErrorValidacion(f"destino inválido: {destino!r}.") from error
    if red.version != 4 or str(red) != "0.0.0.0/0":
        raise ErrorValidacion(
            "Solo se autoriza el alcance de laboratorio 0.0.0.0/0."
        )
    return str(red)


def validar_ruta(equipo: Any, destino: Any, siguiente_salto: Any) -> dict[str, str]:
    """Valida el par router/siguiente salto y la red conectada asociada."""
    alias = validar_equipo(equipo)
    red = validar_destino(destino)
    if not isinstance(siguiente_salto, str):
        raise ErrorValidacion("siguiente_salto debe ser una IPv4 en formato string.")
    try:
        salto = ipaddress.IPv4Address(siguiente_salto)
    except ipaddress.AddressValueError as error:
        raise ErrorValidacion(f"siguiente_salto inválido: {siguiente_salto!r}.") from error

    autorizado = RUTAS_AUTORIZADAS[alias]
    if str(salto) != autorizado["siguiente_salto"]:
        raise ErrorValidacion(
            f"Para {alias} el único siguiente salto aprobado es "
            f"{autorizado['siguiente_salto']} (se pidió {salto})."
        )
    return {
        "equipo": alias,
        "destino": red,
        "siguiente_salto": str(salto),
        "red_conectada": autorizado["red_conectada"],
    }


def validar_llamada(nombre: Any, argumentos: Any) -> tuple[Herramienta, dict[str, Any]]:
    """Valida una llamada propuesta por el modelo y devuelve argumentos normalizados."""
    if not isinstance(nombre, str):
        raise HerramientaDesconocida(f"Nombre de herramienta inválido: {nombre!r}.")
    ficha = obtener(nombre)

    if not isinstance(argumentos, dict):
        raise ErrorValidacion("Los argumentos de la herramienta deben ser un objeto JSON.")

    propiedades = ficha.parametros["properties"]
    obligatorios = set(ficha.parametros["required"])
    extra = set(argumentos) - set(propiedades)
    if extra:
        raise ErrorValidacion(
            f"Argumentos no permitidos para {nombre}: {sorted(extra)}."
        )
    faltan = obligatorios - set(argumentos)
    if faltan:
        raise ErrorValidacion(
            f"Faltan argumentos obligatorios para {nombre}: {sorted(faltan)}."
        )

    if nombre == "leer_estado_router":
        normalizado = {"equipo": validar_equipo(argumentos["equipo"])}
    elif nombre == "configurar_ruta_estatica":
        ruta = validar_ruta(
            argumentos["equipo"], argumentos["destino"], argumentos["siguiente_salto"]
        )
        normalizado = {
            "equipo": ruta["equipo"],
            "destino": ruta["destino"],
            "siguiente_salto": ruta["siguiente_salto"],
        }
    elif nombre == "leer_vlans_switches":
        normalizado = {
            "targets": validar_targets(argumentos["targets"]),
            "vlan_id": validar_vlan_id(argumentos["vlan_id"]),
        }
    elif nombre == "crear_vlan_switches":
        normalizado = {
            "targets": validar_targets(argumentos["targets"]),
            "vlan_id": validar_vlan_id(argumentos["vlan_id"], crear=True),
            "vlan_name": validar_vlan_name(argumentos["vlan_name"]),
        }
    elif nombre in ("permitir_internet_pc1", "bloquear_internet_pc1"):
        if argumentos["equipo"] != "r2":
            raise ErrorValidacion(
                f"Solo se autoriza la ACL de hosts en r2 (se pidió {argumentos['equipo']!r})."
            )
        normalizado = {"equipo": "r2", "host": validar_host(argumentos["host"])}
    else:  # falla cerrada ante futuras altas del catálogo sin validación explícita
        raise HerramientaDesconocida(f"No hay validación definida para {nombre}.")

    return ficha, normalizado


def _requerir(obj: Any, claves: tuple[str, ...], contexto: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise ErrorValidacion(f"{contexto} debe ser un objeto JSON.")
    faltan = set(claves) - set(obj)
    if faltan:
        raise ErrorValidacion(f"{contexto} sin campos obligatorios: {sorted(faltan)}.")
    return obj


def validar_salida(nombre: str, salida: Any) -> dict[str, Any]:
    """Comprueba el contrato JSON de la salida antes de entregarla al modelo."""
    obj = _requerir(salida, ("ok", "errores"), f"Salida de {nombre}")
    if not isinstance(obj["ok"], bool) or not isinstance(obj["errores"], list):
        raise ErrorValidacion(f"Salida de {nombre}: ok debe ser bool y errores una lista.")

    if nombre == "leer_estado_router":
        _requerir(obj, ("equipo", "plataforma", "interfaces", "ruta_por_defecto"), nombre)
        if obj["equipo"] not in ROUTERS or not isinstance(obj["interfaces"], list):
            raise ErrorValidacion(f"Salida de {nombre}: equipo o interfaces inválidos.")
        for interfaz in obj["interfaces"]:
            _requerir(interfaz, ("nombre", "estado", "protocolo", "ip"), "interfaz")
            if not all(isinstance(interfaz[k], str) for k in ("nombre", "estado", "protocolo")):
                raise ErrorValidacion(f"Salida de {nombre}: interfaz con campos inválidos.")
        ruta = obj["ruta_por_defecto"]
        if ruta is not None and not isinstance(ruta, str):
            raise ErrorValidacion(f"Salida de {nombre}: ruta_por_defecto inválida.")
        acl = obj.get("acl_pc1")
        if acl is not None:
            _validar_acl_host(acl, f"Salida de {nombre}: acl_pc1")
        acls = obj.get("acls")
        if acls is not None:
            if not isinstance(acls, dict):
                raise ErrorValidacion(f"Salida de {nombre}: acls debe ser un objeto.")
            for host, entrada in acls.items():
                if host not in HOSTS_AUTORIZADOS:
                    raise ErrorValidacion(
                        f"Salida de {nombre}: host no autorizado en acls ({host!r})."
                    )
                _validar_acl_host(entrada, f"Salida de {nombre}: acls[{host}]")

    elif nombre == "configurar_ruta_estatica":
        _requerir(obj, ("equipo", "destino", "siguiente_salto", "changed", "verificada"), nombre)
        if not isinstance(obj["changed"], bool) or not isinstance(obj["verificada"], bool):
            raise ErrorValidacion(f"Salida de {nombre}: changed y verificada deben ser bool.")

    elif nombre == "leer_vlans_switches":
        _requerir(obj, ("operation", "vlan_id", "results"), nombre)
        if obj["operation"] != "leer_vlans" or not isinstance(obj["results"], list):
            raise ErrorValidacion(f"Salida de {nombre}: operation o results inválidos.")
        for resultado in obj["results"]:
            _requerir(resultado, ("equipo", "ok", "existe", "nombre"), "resultado")
            if resultado["equipo"] not in SWITCHES or not isinstance(resultado["existe"], bool):
                raise ErrorValidacion(f"Salida de {nombre}: resultado de switch inválido.")

    elif nombre == "crear_vlan_switches":
        _requerir(obj, ("operation", "vlan_id", "vlan_name", "results"), nombre)
        if obj["operation"] != "crear_vlan" or not isinstance(obj["results"], list):
            raise ErrorValidacion(f"Salida de {nombre}: operation o results inválidos.")
        for resultado in obj["results"]:
            _requerir(resultado, ("equipo", "ok", "changed", "verificada"), "resultado")
            if resultado["equipo"] not in SWITCHES:
                raise ErrorValidacion(f"Salida de {nombre}: equipo de switch inválido.")
            for clave in ("ok", "changed", "verificada"):
                if not isinstance(resultado[clave], bool):
                    raise ErrorValidacion(f"Salida de {nombre}: {clave} debe ser bool.")

    elif nombre in ("permitir_internet_pc1", "bloquear_internet_pc1"):
        _requerir(
            obj,
            ("operation", "equipo", "acl", "host", "changed", "verificada", "results"),
            nombre,
        )
        if (
            obj["operation"] != nombre
            or obj["equipo"] != "r2"
            or obj["acl"] != ACL_PC1
            or obj["host"] not in HOSTS_AUTORIZADOS
            or not isinstance(obj["results"], list)
        ):
            raise ErrorValidacion(f"Salida de {nombre}: operación o destino inesperado.")
        for clave in ("changed", "verificada"):
            if not isinstance(obj[clave], bool):
                raise ErrorValidacion(f"Salida de {nombre}: {clave} debe ser bool.")
        for resultado in obj["results"]:
            _requerir(resultado, ("equipo", "ok", "changed", "verificada"), "resultado")
            if resultado["equipo"] != "r2":
                raise ErrorValidacion(f"Salida de {nombre}: equipo de resultado inválido.")
            for clave in ("ok", "changed", "verificada"):
                if not isinstance(resultado[clave], bool):
                    raise ErrorValidacion(f"Salida de {nombre}: {clave} debe ser bool.")

    else:
        raise HerramientaDesconocida(f"No hay validación de salida para {nombre}.")

    return obj
