"""Catálogo cerrado de herramientas de NetAgent-Ops (P1 §2.2, P2 R2/R3).

Describe las seis operaciones (T1-T6): nombre, descripción para el LLM,
JSON Schema, tipo (lectura/cambio), roles y asociación fija al ejecutable.
T1-T4 son las del P1; T5/T6 amplían el catálogo con la ACL compartida de hosts en r2.
Este módulo no contacta la red: solo define contratos.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "CatalogoError",
    "HerramientaDesconocida",
    "Herramienta",
    "ROUTERS",
    "SWITCHES",
    "ROLES_PERMITIDOS",
    "RUTAS_AUTORIZADAS",
    "VLAN_GESTION",
    "VLANES_RESERVADAS",
    "T1",
    "T2",
    "T3",
    "T4",
    "T5",
    "T6",
    "PC1_IP",
    "ACL_PC1",
    "HOSTS_AUTORIZADOS",
    "SECUENCIA_CATCH_ALL",
    "CATALOGO",
    "obtener",
    "definiciones",
    "es_cambio",
    "verificacion_de",
]


class CatalogoError(ValueError):
    """Error base del catálogo."""


class HerramientaDesconocida(CatalogoError):
    """El modelo pidió una operación que no está registrada."""


ROUTERS: tuple[str, ...] = ("r1", "r2")
SWITCHES: tuple[str, ...] = ("sw1", "sw2")
ROLES_PERMITIDOS: tuple[str, ...] = ("operador", "admin")

# Pares router/siguiente salto permitidos (guía P2 §5.1). La validación de
# correspondencia se hace siempre en validaciones.py, nunca en el modelo.
RUTAS_AUTORIZADAS: dict[str, dict[str, Any]] = {
    "r1": {
        "siguiente_salto": "10.0.0.1",
        "red_conectada": "10.0.0.0/30",
        "interfaces": ("10.0.0.2", "10.1.1.1"),
    },
    "r2": {
        "siguiente_salto": "10.1.1.1",
        "red_conectada": "10.1.1.0/30",
        "interfaces": ("10.1.1.2", "192.168.30.1"),
    },
}

VLAN_GESTION = 99
VLANES_RESERVADAS: frozenset[int] = frozenset({1002, 1003, 1004, 1005})

# T5/T6: hosts gestionados por la ACL compartida del laboratorio (P1 §5.4).
# El modelo solo elige uno de estos hosts y la acción (permitir/bloquear); no
# puede elegir IPs libres, nombres de ACL ni secuencias. La ACL es una sola
# porque Cisco admite un único `ip access-group` por interfaz y dirección:
# cada host conserva su ACE cuando se opera sobre otro.
PC1_IP = "192.168.10.10"
ACL_PC1 = "NETAGENT_PC1"  # nombre histórico; ahora agrupa las ACE de los hosts
HOSTS_AUTORIZADOS: dict[str, dict[str, Any]] = {
    PC1_IP: {"alias": "PC1", "vlan": 10, "secuencia": 10},
    "192.168.20.10": {"alias": "PC-ADMIN", "vlan": 20, "secuencia": 20},
    "192.168.30.10": {"alias": "PC-SRV30", "vlan": 30, "secuencia": 30},
}
SECUENCIA_CATCH_ALL = 100


@dataclass(frozen=True)
class Herramienta:
    """Ficha inmutable de una herramienta del catálogo."""

    nombre: str
    descripcion: str
    parametros: dict[str, Any]
    tipo: str  # "lectura" | "cambio"
    roles: tuple[str, ...]
    ejecutor: str  # asociación fija: "python:<archivo>" o "playbook:<archivo>"
    verificacion: str | None = None  # herramienta de lectura para postverificar

    def definicion_ollama(self) -> dict[str, Any]:
        """Definición `tools` enviada a `POST /api/chat` de Ollama."""
        return {
            "type": "function",
            "function": {
                "name": self.nombre,
                "description": self.descripcion,
                "parameters": self.parametros,
                "strict": True,
            },
        }


_SCHEMA_EQUIPO: dict[str, Any] = {
    "type": "object",
    "properties": {
        "equipo": {
            "type": "string",
            "enum": list(ROUTERS),
            "description": "Alias del inventario aprobado (r1 o r2). No acepta IP ni host libre.",
        }
    },
    "required": ["equipo"],
    "additionalProperties": False,
}

_SCHEMA_RUTA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "equipo": {
            "type": "string",
            "enum": list(ROUTERS),
            "description": "Router autorizado sobre el que se configurará la ruta.",
        },
        "destino": {
            "type": "string",
            "enum": ["0.0.0.0/0"],
            "description": "Red IPv4 en notación prefijo. Alcance del laboratorio: 0.0.0.0/0.",
        },
        "siguiente_salto": {
            "type": "string",
            "enum": ["10.0.0.1", "10.1.1.1"],
            "description": "IPv4 del siguiente salto aprobado. Debe corresponder al equipo (r1→10.0.0.1, r2→10.1.1.1).",
        },
    },
    "required": ["equipo", "destino", "siguiente_salto"],
    "additionalProperties": False,
}

_PROPIEDAD_TARGETS: dict[str, Any] = {
    "type": "array",
    "items": {
        "type": "string",
        "enum": list(SWITCHES),
        "description": "Alias del grupo switches_ios del inventario.",
    },
    "minItems": 1,
    "maxItems": 8,
    "uniqueItems": True,
    "description": "Lista de switches autorizados (sw1, sw2).",
}

_SCHEMA_LEER_VLANS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "targets": _PROPIEDAD_TARGETS,
        "vlan_id": {
            "type": "integer",
            "minimum": 1,
            "maximum": 4094,
            "description": "ID de VLAN a consultar.",
        },
    },
    "required": ["targets", "vlan_id"],
    "additionalProperties": False,
}

_SCHEMA_ACL_PC1: dict[str, Any] = {
    "type": "object",
    "properties": {
        "equipo": {
            "type": "string",
            "enum": ["r2"],
            "description": "Único router con la ACL compartida de hosts: r2.",
        },
        "host": {
            "type": "string",
            "enum": list(HOSTS_AUTORIZADOS),
            "description": (
                "Host gestionado por la ACL. Mapeo de alias: PC1=192.168.10.10, "
                "PC-ADMIN=192.168.20.10, PC-SRV30=192.168.30.10. No acepta otras IPs."
            ),
        },
    },
    "required": ["equipo", "host"],
    "additionalProperties": False,
}

_SCHEMA_CREAR_VLAN: dict[str, Any] = {
    "type": "object",
    "properties": {
        "targets": _PROPIEDAD_TARGETS,
        "vlan_id": {
            "type": "integer",
            "minimum": 2,
            "maximum": 4094,
            "description": "ID de VLAN a crear. Se excluyen 1002-1005 y la VLAN de gestión 99.",
        },
        "vlan_name": {
            "type": "string",
            "pattern": "^[A-Z][A-Z0-9_-]{0,31}$",
            "description": "Nombre en mayúsculas (p. ej. SERVIDORES).",
        },
    },
    "required": ["targets", "vlan_id", "vlan_name"],
    "additionalProperties": False,
}


T1 = Herramienta(
    nombre="leer_estado_router",
    descripcion=(
        "Consulta, en modo solo lectura, las interfaces (estado e IP, incluidas subinterfaces) "
        "y la ruta por defecto de un router Cisco IOS autorizado. Usar para diagnosticar "
        "conectividad antes de recomendar un cambio."
    ),
    parametros=_SCHEMA_EQUIPO,
    tipo="lectura",
    roles=ROLES_PERMITIDOS,
    ejecutor="python:herramientas/estado_router.py",
)

T2 = Herramienta(
    nombre="configurar_ruta_estatica",
    descripcion=(
        "CAMBIO. Configura una ruta IPv4 estática en un router autorizado si aún no existe y "
        "verifica el resultado. Requiere aprobación del operador. Usar solo después de leer el "
        "estado del equipo con leer_estado_router."
    ),
    parametros=_SCHEMA_RUTA,
    tipo="cambio",
    roles=ROLES_PERMITIDOS,
    ejecutor="python:herramientas/configurar_ruta.py",
    verificacion="leer_estado_router",
)

T3 = Herramienta(
    nombre="leer_vlans_switches",
    descripcion=(
        "Consulta, en modo solo lectura, si una VLAN existe y con qué nombre en uno o varios "
        "switches Cisco IOS autorizados. Usar antes de proponer crear una VLAN o para auditar su estado."
    ),
    parametros=_SCHEMA_LEER_VLANS,
    tipo="lectura",
    roles=ROLES_PERMITIDOS,
    ejecutor="playbook:leer_vlans.yml",
)

T4 = Herramienta(
    nombre="crear_vlan_switches",
    descripcion=(
        "CAMBIO. Crea una VLAN con su ID y nombre en los switches indicados si no existe, y "
        "verifica el resultado en cada uno. Requiere aprobación del operador. Usar solo después "
        "de leer el estado con leer_vlans_switches."
    ),
    parametros=_SCHEMA_CREAR_VLAN,
    tipo="cambio",
    roles=ROLES_PERMITIDOS,
    ejecutor="playbook:crear_vlan.yml",
    verificacion="leer_vlans_switches",
)

T5 = Herramienta(
    nombre="permitir_internet_pc1",
    descripcion=(
        "CAMBIO. Permite que un host gestionado salga a Internet: actualiza en r2 la ACL "
        "compartida NETAGENT_PC1 con `permit ip host <host> any` para PC1 "
        "(192.168.10.10), PC-ADMIN (192.168.20.10) o PC-SRV30 (192.168.30.10), sin "
        "alterar las reglas de los demás hosts. Es idempotente y requiere "
        "aprobación del operador. Usar solo después de leer el estado de r2 con leer_estado_router."
    ),
    parametros=_SCHEMA_ACL_PC1,
    tipo="cambio",
    roles=ROLES_PERMITIDOS,
    ejecutor="playbook:permitir_internet_pc1.yml",
    verificacion="leer_estado_router",
)

T6 = Herramienta(
    nombre="bloquear_internet_pc1",
    descripcion=(
        "CAMBIO. Bloquea el acceso a Internet de un host gestionado: actualiza en r2 la "
        "ACL compartida NETAGENT_PC1 con `deny ip host <host> any` para PC1 "
        "(192.168.10.10), PC-ADMIN (192.168.20.10) o PC-SRV30 (192.168.30.10), "
        "manteniendo el `permit ip any any` final para no afectar a los demás. "
        "Es idempotente y requiere aprobación del operador. Usar solo después de leer el "
        "estado de r2 con leer_estado_router."
    ),
    parametros=_SCHEMA_ACL_PC1,
    tipo="cambio",
    roles=ROLES_PERMITIDOS,
    ejecutor="playbook:bloquear_internet_pc1.yml",
    verificacion="leer_estado_router",
)

CATALOGO: dict[str, Herramienta] = {h.nombre: h for h in (T1, T2, T3, T4, T5, T6)}


def obtener(nombre: str) -> Herramienta:
    """Devuelve la ficha de una herramienta registrada o falla cerrada."""
    try:
        return CATALOGO[nombre]
    except (KeyError, TypeError):
        raise HerramientaDesconocida(
            f"Herramienta no registrada en el catálogo: {nombre!r}."
        ) from None


def definiciones(
    nombres: tuple[str, ...] | list[str] | None = None,
    tipos: tuple[str, ...] | list[str] | None = None,
) -> list[dict[str, Any]]:
    """Definiciones `tools` para Ollama, opcionalmente filtradas."""
    seleccionados = list(nombres) if nombres is not None else list(CATALOGO)
    if tipos is not None:
        permitidos = set(tipos)
        seleccionados = [n for n in seleccionados if CATALOGO[n].tipo in permitidos]
    return [CATALOGO[n].definicion_ollama() for n in seleccionados]


def es_cambio(nombre: str) -> bool:
    return obtener(nombre).tipo == "cambio"


def verificacion_de(nombre: str) -> str | None:
    return obtener(nombre).verificacion
