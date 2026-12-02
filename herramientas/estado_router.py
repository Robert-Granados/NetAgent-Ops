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
REGLA_PERMITIR = f"permit ip host {PC1_IP} any"
REGLA_BLOQUEAR = f"deny ip host {PC1_IP} any"
# La ACL se evalúa en orden: una regla de PC1 después de `permit ip any any`
# existe en la configuración pero nunca se alcanza. El parser debe distinguir
# la regla presente de la regla efectiva.
PATRON_ACE_PC1 = re.compile(
    rf"^\s*(?P<secuencia>\d+)\s+(?P<grant>permit|deny)\s+ip\s+host\s+"
    rf"{re.escape(PC1_IP)}\s+any(?:\s+\(.*\))?\s*$",
    re.IGNORECASE,
)
PATRON_ACE_ANY = re.compile(
    r"^\s*(?P<secuencia>\d+)\s+(?P<grant>permit|deny)\s+ip\s+any\s+any"
    r"(?:\s+\(.*\))?\s*$",
    re.IGNORECASE,
)
PATRON_ACCESS_GROUP = re.compile(
    rf"ip access-group {re.escape(ACL_PC1)}\s+(in|out)", re.IGNORECASE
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


def _reglas_acl_pc1(reglas: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Extrae las ACE de PC1 y las ACE comodín `ip any any`, con su secuencia."""
    reglas_pc1: list[tuple[int, str]] = []
    reglas_any: list[tuple[int, str]] = []
    for linea in reglas.splitlines():
        coincidencia = PATRON_ACE_PC1.match(linea)
        if coincidencia:
            reglas_pc1.append(
                (int(coincidencia.group("secuencia")), coincidencia.group("grant").lower())
            )
            continue
        coincidencia = PATRON_ACE_ANY.match(linea)
        if coincidencia:
            reglas_any.append(
                (int(coincidencia.group("secuencia")), coincidencia.group("grant").lower())
            )
    return reglas_pc1, reglas_any


def analizar_acl_pc1(reglas: str, grupos: str) -> dict[str, Any]:
    """Resume la ACL de PC1 para la verificación de T5/T6 (solo lectura).

    `internet_permitido` es el resultado efectivo de la ACL, no la mera
    presencia de una regla: si el `deny` de PC1 quedó después de un
    `permit ip any any`, el tráfico sigue permitido y así se informa.
    """
    reglas_pc1, reglas_any = _reglas_acl_pc1(reglas)
    aplicada = PATRON_ACCESS_GROUP.search(grupos) is not None

    grants_pc1 = {grant for _, grant in reglas_pc1}
    if len(grants_pc1) > 1:
        regla_pc1: str | None = "indeterminado"
    elif reglas_pc1:
        regla_pc1 = min(reglas_pc1)[1]
    else:
        regla_pc1 = None

    secuencia_pc1 = min((secuencia for secuencia, _ in reglas_pc1), default=None)
    secuencia_any = min((secuencia for secuencia, _ in reglas_any), default=None)
    orden_valido = bool(reglas_pc1) and (
        secuencia_any is None or (secuencia_pc1 is not None and secuencia_pc1 < secuencia_any)
    )

    if regla_pc1 == "indeterminado":
        ace: str | None = "indeterminado"
        permitido: bool | None = None
    elif reglas_pc1:
        secuencia, grant = min(reglas_pc1)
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
        ace = None if regla_pc1 != "indeterminado" else "indeterminado"

    return {
        "nombre": ACL_PC1,
        "host": PC1_IP,
        "ace": ace,
        "regla_pc1": regla_pc1,
        "secuencia_pc1": secuencia_pc1,
        "secuencia_catch_all": secuencia_any,
        "orden_valido": orden_valido,
        "aplicada": aplicada,
        "internet_permitido": permitido,
    }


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
            acl = None
            if equipo == "r2":
                reglas = router.send_command(f"show ip access-lists {ACL_PC1}")
                grupos = router.send_command("show running-config | include ip access-group")
                acl = analizar_acl_pc1(reglas, grupos)
        resultado.update(
            ok=True, interfaces=interfaces, ruta_por_defecto=ruta, acl_pc1=acl
        )

    except NetmikoAuthenticationException:
        resultado["errores"].append("El router rechazó las credenciales SSH.")
    except (NetmikoTimeoutException, ReadTimeout):
        resultado["errores"].append("Se agotó el tiempo de espera de la conexión o de la consulta.")
    except (SSHException, OSError):
        resultado["errores"].append("Falló SSH. Revisá la conectividad y la clave en known_hosts.")
    except ValueError as error:
        resultado["errores"].append(str(error))

    print(json.dumps(resultado, ensure_ascii=False))
    return 0 if resultado["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
