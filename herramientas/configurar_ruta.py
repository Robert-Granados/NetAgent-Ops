"""T2: configura y verifica una ruta por defecto autorizada (r1 o r2).

La lógica de red vive en `configurar_ruta()` para que el agente la invoque sin
la confirmación de la CLI. El script manual mantiene su `input()` de `SI`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from getpass import getpass

from netmiko import ConnectHandler
from netmiko.exceptions import (
    ConfigInvalidException,
    NetmikoAuthenticationException,
    NetmikoTimeoutException,
    ReadTimeout,
)
from paramiko import SSHException

try:  # ejecución directa: python herramientas/configurar_ruta.py
    from estado_router import (
        analizar_interfaces,
        analizar_ruta_por_defecto,
        cargar_entorno,
        mensaje_error_conexion,
        obtener_host,
    )
except ModuleNotFoundError:  # importación como paquete desde las pruebas
    from herramientas.estado_router import (
        analizar_interfaces,
        analizar_ruta_por_defecto,
        cargar_entorno,
        mensaje_error_conexion,
        obtener_host,
    )


DESTINO_PERMITIDO = "0.0.0.0/0"
CONSULTA_CONFIG = "show running-config | include ^ip route 0[.]0[.]0[.]0 +0[.]0[.]0[.]0"
CONSULTA_GUARDADA = "show startup-config | include ^ip route 0[.]0[.]0[.]0 +0[.]0[.]0[.]0"
PATRON_ERROR_IOS = r"(?m)^\s*%"

# Pares aprobados por el laboratorio (espejo de agente/catalogo.py). El gateway
# valida antes de llegar aquí; esta tabla es defensa en profundidad para la CLI.
RUTAS: dict[str, dict[str, object]] = {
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


def _config(equipo: str, destino: str, siguiente_salto: str) -> dict[str, object]:
    if destino != DESTINO_PERMITIDO:
        raise ValueError(f"Solo se autoriza el destino {DESTINO_PERMITIDO}.")
    configuracion = RUTAS.get(equipo)
    if configuracion is None:
        raise ValueError(f"Equipo no autorizado: {equipo!r}. Use r1 o r2.")
    if siguiente_salto != configuracion["siguiente_salto"]:
        raise ValueError(
            f"Para {equipo} el único siguiente salto aprobado es "
            f"{configuracion['siguiente_salto']}."
        )
    return configuracion


def comando_ruta(siguiente_salto: str) -> str:
    return f"ip route 0.0.0.0 0.0.0.0 {siguiente_salto}"


def consultar_ruta(router, siguiente_salto: str) -> bool:
    """Indica si la ruta está instalada. Rechaza configuraciones en conflicto."""
    tabla = router.send_command("show ip route")
    salto_activo = analizar_ruta_por_defecto(tabla)
    configuracion = router.send_command(CONSULTA_CONFIG)
    lineas = [" ".join(linea.split()) for linea in configuracion.splitlines() if linea.strip()]
    patron_activa = re.compile(
        r"(?m)^\s*S\*\s+0\.0\.0\.0/0\s+\[\d+/\d+\]\s+via\s+"
        + re.escape(siguiente_salto)
        + r"(?:\s|,|$)"
    )

    if not lineas and salto_activo is None:
        return False
    if (
        lineas == [comando_ruta(siguiente_salto)]
        and salto_activo == siguiente_salto
        and patron_activa.search(tabla)
    ):
        return True
    raise ValueError("La ruta por defecto existente difiere o su instalación no se pudo confirmar.")


def consultar_ruta_guardada(router, siguiente_salto: str) -> bool:
    """Comprueba que la ruta también esté en la configuración de arranque."""
    guardada = router.send_command(CONSULTA_GUARDADA)
    lineas = [
        " ".join(linea.split()) for linea in guardada.splitlines() if linea.strip()
    ]
    return lineas == [comando_ruta(siguiente_salto)]


def validar_enlaces(router, configuracion: dict[str, object]) -> None:
    interfaces = analizar_interfaces(router.send_command("show ip interface brief"))
    ips_activas = {
        interfaz["ip"]
        for interfaz in interfaces
        if interfaz["estado"] == "up" and interfaz["protocolo"] == "up"
    }
    necesarias = set(configuracion["interfaces"])  # type: ignore[arg-type]
    if not necesarias.issubset(ips_activas):
        raise ValueError(
            "El router debe tener up/up las interfaces "
            + ", ".join(sorted(necesarias))
            + "."
        )

    salto = configuracion["siguiente_salto"]
    ruta_al_salto = router.send_command(f"show ip route {salto}")
    if f"Routing entry for {configuracion['red_conectada']}" not in ruta_al_salto or not re.search(
        r'(?m)^\s*Known via "connected"(?:,|\s|$)', ruta_al_salto
    ):
        raise ValueError(
            f"El siguiente salto {salto} debe estar en la red conectada "
            f"{configuracion['red_conectada']}."
        )


def _credencial(equipo: str) -> tuple[str, str]:
    usuario = os.getenv("NETAGENT_SSH_USERNAME", "netagent")
    clave = os.getenv("NETAGENT_SSH_PASSWORD")
    if not clave and sys.stdin.isatty():
        clave = getpass(f"Contraseña SSH de {equipo}: ")
    if not clave:
        raise ValueError(
            "NETAGENT_SSH_PASSWORD es necesaria para la ejecución no interactiva."
        )
    return usuario, clave


def configurar_ruta(
    equipo: str,
    destino: str,
    siguiente_salto: str,
    *,
    confirmar=None,
) -> dict[str, object]:
    """Ejecuta prelectura, cambio y postverificación.

    `confirmar` es un callable opcional que devuelve bool; la CLI manual lo
    usa para pedir `SI`. El agente no lo pasa: su aprobación ya fue validada
    por el gateway antes de llamar esta función.
    """
    configuracion = _config(equipo, destino, siguiente_salto)
    salto = str(configuracion["siguiente_salto"])
    resultado: dict[str, object] = {
        "ok": False,
        "equipo": equipo,
        "destino": destino,
        "siguiente_salto": siguiente_salto,
        "changed": False,
        "verificada": False,
        "persistida": False,
        "errores": [],
    }
    escribiendo = False

    try:
        cargar_entorno()
        host = obtener_host(equipo)
        usuario, clave = _credencial(equipo)
        with ConnectHandler(
            device_type="cisco_ios",
            host=host,
            username=usuario,
            password=clave,
            ssh_strict=True,
            system_host_keys=True,
        ) as router:
            if not consultar_ruta(router, salto):
                validar_enlaces(router, configuracion)
                if confirmar is not None and not confirmar():
                    raise ValueError("Operación cancelada por el operador.")
                if not consultar_ruta(router, salto):
                    validar_enlaces(router, configuracion)
                    escribiendo = True
                    router.send_config_set(
                        [comando_ruta(salto)], error_pattern=PATRON_ERROR_IOS
                    )
                    resultado["changed"] = True
                    if not consultar_ruta(router, salto):
                        raise ValueError("La lectura posterior indica que la ruta sigue ausente.")
                    salida_guardado = router.send_command("write memory")
                    if "OK" not in salida_guardado.upper():
                        raise ValueError(
                            "Cisco IOS no confirmó el guardado en la configuración de arranque."
                        )
                    if not consultar_ruta_guardada(router, salto):
                        raise ValueError(
                            "La ruta no aparece en startup-config después de guardar."
                        )
                    resultado["persistida"] = True

        resultado.update(ok=True, verificada=True)

    except (EOFError, KeyboardInterrupt):
        resultado["errores"].append("El operador interrumpió la operación.")
    except NetmikoAuthenticationException:
        resultado["errores"].append(f"{equipo} rechazó las credenciales SSH.")
    except (NetmikoTimeoutException, ReadTimeout) as error:
        resultado["errores"].append(mensaje_error_conexion(error))
    except ConfigInvalidException:
        resultado["errores"].append("Cisco IOS rechazó el comando de configuración.")
    except (SSHException, OSError):
        resultado["errores"].append("Falló SSH. Revisá la conectividad y la clave en known_hosts.")
    except ValueError as error:
        resultado["errores"].append(str(error))

    if escribiendo and not resultado["verificada"]:
        resultado["errores"].append("Verificá el estado real con T1 antes de volver a intentar.")
    return resultado


def main() -> int:
    parser = argparse.ArgumentParser(description="Configura la ruta por defecto autorizada.")
    parser.add_argument("--equipo", required=True, choices=("r1", "r2"))
    parser.add_argument("--destino", required=True, choices=(DESTINO_PERMITIDO,))
    parser.add_argument(
        "--siguiente-salto",
        required=True,
        choices=tuple(str(r["siguiente_salto"]) for r in RUTAS.values()),
    )
    parser.add_argument(
        "--aprobado-por-agente",
        action="store_true",
        help="El gateway ya validó la aprobación humana; no pedir confirmación otra vez.",
    )
    args = parser.parse_args()
    try:
        _config(args.equipo, args.destino, args.siguiente_salto)
    except ValueError as error:
        parser.error(str(error))

    def confirmar_interactivo() -> bool:
        print(
            f"{args.equipo} está sin ruta por defecto. Se propone configurar "
            f"{args.destino} vía {args.siguiente_salto}. Escribí SI para aplicar: ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        return input().strip() == "SI"

    salida = configurar_ruta(
        args.equipo,
        args.destino,
        args.siguiente_salto,
        confirmar=None if args.aprobado_por_agente else confirmar_interactivo,
    )
    print(json.dumps(salida, ensure_ascii=False))
    return 0 if salida["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
