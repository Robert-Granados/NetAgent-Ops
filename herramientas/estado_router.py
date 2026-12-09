"""T1: consulta de solo lectura para routers Cisco IOS de NetAgent-Ops."""

import argparse
import json
import os
import re
import sys
from getpass import getpass
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from netmiko import ConnectHandler
from netmiko.exceptions import (
    NetmikoAuthenticationException,
    NetmikoTimeoutException,
    ReadTimeout,
)
from paramiko import SSHException


RAIZ = Path(__file__).resolve().parents[1]
INVENTARIO = RAIZ / "ansible" / "inventory" / "hosts.yml"
ENCABEZADO_INTERFACES = ["Interface", "IP-Address", "OK?", "Method", "Status", "Protocol"]
PATRON_GATEWAY = re.compile(
    r"Gateway of last resort is (\S+) to network 0\.0\.0\.0"
)
# Sincronizado con agente/catalogo.py (T5/T6); T1 solo lee este estado.
PC1_IP = "192.168.10.10"
ACL_PC1 = "NETAGENT_PC1"


def mensaje_error_conexion(error: Exception) -> str:
    """Traduce fallos de Netmiko/Paramiko a un motivo útil para el operador."""
    detalle = str(error).lower()
    if "host key" in detalle or "host key verification" in detalle:
        return (
            "La clave SSH del equipo cambió o no está en known_hosts. "
            "Actualizá ~/.ssh/known_hosts con la clave actual del equipo."
        )
    if isinstance(error, ReadTimeout):
        return "El equipo no respondió a la consulta dentro del tiempo esperado."
    return "Se agotó el tiempo de espera de la conexión SSH."


HOSTS: dict[str, dict[str, Any]] = {
    PC1_IP: {"alias": "PC1", "secuencia": 10},
    "192.168.20.10": {"alias": "PC-ADMIN", "secuencia": 20},
    "192.168.30.10": {"alias": "PC-SRV30", "secuencia": 30},
}
# La ACL se evalúa en orden: una regla de host después de `permit ip any any`
# existe en la configuración pero nunca se alcanza. El parser debe distinguir
# la regla presente de la regla efectiva.
PATRON_ACE_ANY = re.compile(
    r"^\s*(?P<secuencia>\d+)\s+(?P<grant>permit|deny)\s+ip\s+any\s+any"
    r"(?:\s+\(.*\))?\s*$",
    re.IGNORECASE,
)
PATRON_ACCESS_GROUP = re.compile(
    rf"ip access-group {re.escape(ACL_PC1)}\s+(in|out)", re.IGNORECASE
)


def _patron_ace_host(host: str) -> re.Pattern[str]:
    return re.compile(
        rf"^\s*(?P<secuencia>\d+)\s+(?P<grant>permit|deny)\s+ip\s+host\s+"
        rf"{re.escape(host)}\s+any(?:\s+\(.*\))?\s*$",
        re.IGNORECASE,
    )


def cargar_entorno() -> None:
    """Carga `.env` para uso manual de T1/T2 (el agente también lo hace)."""
    load_dotenv(RAIZ / ".env", override=False)
    if not os.getenv("NETAGENT_SSH_PASSWORD") and os.getenv("R1_PASSWORD"):
        os.environ["NETAGENT_SSH_PASSWORD"] = os.environ["R1_PASSWORD"]
    if not os.getenv("NETAGENT_SSH_USERNAME") and os.getenv("R1_USERNAME"):
        os.environ["NETAGENT_SSH_USERNAME"] = os.environ["R1_USERNAME"]


def obtener_host(equipo: str) -> str:
    try:
        with INVENTARIO.open(encoding="utf-8") as archivo:
            inventario = yaml.safe_load(archivo)
        hosts = inventario["all"]["children"]["routers_ios"]["hosts"]
        direccion = hosts[equipo]["ansible_host"]
        if not isinstance(direccion, str):
            raise ValueError("ansible_host debe contener una dirección IPv4")
        return str(IPv4Address(direccion))
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as error:
        raise ValueError(
            f"Revisá ansible/inventory/hosts.yml: el alias {equipo} debe tener "
            "una IPv4 en all.children.routers_ios.hosts."
        ) from error


def analizar_interfaces(salida: str) -> list[dict[str, str | None]]:
    lineas = [linea.strip() for linea in salida.splitlines() if linea.strip()]
    if not lineas or lineas[0].split() != ENCABEZADO_INTERFACES:
        raise ValueError("La salida de show ip interface brief no tiene el encabezado esperado.")

    interfaces = []
    for linea in lineas[1:]:
        try:
            nombre, direccion, indicador, _metodo, descripcion = linea.split(maxsplit=4)
            estado, protocolo = descripcion.rsplit(maxsplit=1)
            if indicador not in {"YES", "NO"} or protocolo not in {"up", "down"}:
                raise ValueError
            ip = None if direccion == "unassigned" else str(IPv4Address(direccion))
        except ValueError as error:
            raise ValueError(
                "No se pudo interpretar una fila de show ip interface brief."
            ) from error

        interfaces.append(
            {"nombre": nombre, "estado": estado, "protocolo": protocolo, "ip": ip}
        )

    if not interfaces:
        raise ValueError("La consulta no devolvió interfaces.")
    return interfaces


def analizar_ruta_por_defecto(salida: str) -> str | None:
    resumen = [
        linea.strip()
        for linea in salida.splitlines()
        if linea.strip().startswith("Gateway of last resort")
    ]
    if resumen == ["Gateway of last resort is not set"]:
        return None

    coincidencia = PATRON_GATEWAY.fullmatch(resumen[0]) if len(resumen) == 1 else None
    if coincidencia:
        return str(IPv4Address(coincidencia[1]))

    raise ValueError("No se pudo determinar la ruta por defecto a partir de show ip route.")


def _reglas_acl_host(reglas: str, host: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Extrae las ACE del host y las ACE comodín `ip any any`, con su secuencia."""
    patron_host = _patron_ace_host(host)
    reglas_host: list[tuple[int, str]] = []
    reglas_any: list[tuple[int, str]] = []
    for linea in reglas.splitlines():
        coincidencia = patron_host.match(linea)
        if coincidencia:
            reglas_host.append(
                (int(coincidencia.group("secuencia")), coincidencia.group("grant").lower())
            )
            continue
        coincidencia = PATRON_ACE_ANY.match(linea)
        if coincidencia:
            reglas_any.append(
                (int(coincidencia.group("secuencia")), coincidencia.group("grant").lower())
            )
    return reglas_host, reglas_any


def analizar_acl_host(reglas: str, grupos: str, host: str) -> dict[str, Any]:
    """Resume la ACL compartida para un host (verificación de T5/T6).

    `internet_permitido` es el resultado efectivo de la ACL para ese host, no la
    mera presencia de una regla: si su `deny` quedó después de un
    `permit ip any any`, el tráfico sigue permitido y así se informa.
    """
    reglas_host, reglas_any = _reglas_acl_host(reglas, host)
    aplicada = PATRON_ACCESS_GROUP.search(grupos) is not None

    grants_host = {grant for _, grant in reglas_host}
    if len(grants_host) > 1:
        regla_host: str | None = "indeterminado"
    elif reglas_host:
        regla_host = min(reglas_host)[1]
    else:
        regla_host = None

    secuencia_host = min((secuencia for secuencia, _ in reglas_host), default=None)
    secuencia_any = min((secuencia for secuencia, _ in reglas_any), default=None)
    orden_valido = bool(reglas_host) and (
        secuencia_any is None or (secuencia_host is not None and secuencia_host < secuencia_any)
    )

    if regla_host == "indeterminado":
        ace: str | None = "indeterminado"
        permitido: bool | None = None
    elif reglas_host:
        secuencia, grant = min(reglas_host)
        anteriores = [regla for regla in reglas_any if regla[0] < secuencia]
        efectiva = min(anteriores)[1] if anteriores else grant
        ace = efectiva
        permitido = efectiva == "permit"
    elif reglas_any:
        _, grant = min(reglas_any)
        ace = grant
        permitido = grant == "permit"
    else:
        # Sin ACE que coincida, la ACL aplicada cae en el deny implícito.
        ace = None
        permitido = None if aplicada is False else False

    if not aplicada:
        # Sin `ip access-group`, la ACL no filtra nada.
        permitido = True
        ace = None if regla_host != "indeterminado" else "indeterminado"

    return {
        "nombre": ACL_PC1,
        "host": host,
        "alias": HOSTS.get(host, {}).get("alias"),
        "ace": ace,
        "regla_pc1": regla_host,
        "secuencia_pc1": secuencia_host,
        "secuencia_catch_all": secuencia_any,
        "orden_valido": orden_valido,
        "aplicada": aplicada,
        "internet_permitido": permitido,
    }


def analizar_acl_pc1(reglas: str, grupos: str) -> dict[str, Any]:
    """Compatibilidad: resume la ACL para PC1."""
    return analizar_acl_host(reglas, grupos, PC1_IP)


def analizar_acls_hosts(reglas: str, grupos: str) -> dict[str, dict[str, Any]]:
    """Resume la ACL compartida para todos los hosts gestionados."""
    return {host: analizar_acl_host(reglas, grupos, host) for host in HOSTS}


def main() -> int:
    parser = argparse.ArgumentParser(description="Consulta el estado de un router del laboratorio.")
    parser.add_argument("--equipo", required=True, choices=("r1", "r2"))
    equipo = parser.parse_args().equipo

    resultado = {
        "ok": False,
        "equipo": equipo,
        "plataforma": "cisco_ios",
        "interfaces": [],
        "ruta_por_defecto": None,
        "acl_pc1": None,
        "acls": {},
        "errores": [],
    }

    try:
        cargar_entorno()
        host = obtener_host(equipo)
        usuario = os.getenv("NETAGENT_SSH_USERNAME", "netagent")
        clave = os.getenv("NETAGENT_SSH_PASSWORD")
        if not clave and sys.stdin.isatty():
            clave = getpass(f"Contraseña SSH de {equipo}: ")
        if not clave:
            raise ValueError("NETAGENT_SSH_PASSWORD es necesaria para la ejecución no interactiva.")

        with ConnectHandler(
            device_type="cisco_ios",
            host=host,
            username=usuario,
            password=clave,
            ssh_strict=True,
            system_host_keys=True,
        ) as router:
            interfaces = analizar_interfaces(router.send_command("show ip interface brief"))
            ruta = analizar_ruta_por_defecto(router.send_command("show ip route"))
            acls: dict[str, dict[str, Any]] = {}
            acl = None
            if equipo == "r2":
                reglas = router.send_command(f"show ip access-lists {ACL_PC1}")
                grupos = router.send_command("show running-config | include ip access-group")
                acls = analizar_acls_hosts(reglas, grupos)
                acl = acls.get(PC1_IP)
        resultado.update(
            ok=True,
            interfaces=interfaces,
            ruta_por_defecto=ruta,
            acl_pc1=acl,
            acls=acls,
        )

    except NetmikoAuthenticationException:
        resultado["errores"].append("El router rechazó las credenciales SSH.")
    except (NetmikoTimeoutException, ReadTimeout) as error:
        resultado["errores"].append(mensaje_error_conexion(error))
    except (SSHException, OSError):
        resultado["errores"].append("Falló SSH. Revisá la conectividad y la clave en known_hosts.")
    except ValueError as error:
        resultado["errores"].append(str(error))

    print(json.dumps(resultado, ensure_ascii=False))
    return 0 if resultado["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
