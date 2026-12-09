"""Adaptador de T3–T6: invoca el playbook fijo y devuelve su JSON normalizado.

El adaptador (no el LLM) genera las rutas temporales, pasa los parámetros como
JSON en `-e`, limita la ejecución a los alias validados y descarta la salida
cruda de Ansible. Solo el JSON escrito en `resultado_path` vuelve al agente.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .catalogo import ACL_PC1, HOSTS_AUTORIZADOS, SECUENCIA_CATCH_ALL

__all__ = ["ErrorAdaptador", "ejecutar_playbook"]

PLAYBOOKS = {
    "leer_vlans_switches": "leer_vlans.yml",
    "crear_vlan_switches": "crear_vlan.yml",
    "permitir_internet_pc1": "permitir_internet_pc1.yml",
    "bloquear_internet_pc1": "bloquear_internet_pc1.yml",
}


class ErrorAdaptador(RuntimeError):
    """El playbook no produjo un JSON válido y completo."""


def _construir_aces(
    nombre: str,
    host_objetivo: str,
    preestado: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Arma la ACL completa conservando el estado de los demás hosts."""
    if not isinstance(preestado, dict) or preestado.get("ok") is not True:
        raise ErrorAdaptador("La ACL requiere una lectura previa válida.")
    acls = preestado.get("acls")
    if not isinstance(acls, dict):
        raise ErrorAdaptador("La lectura previa no incluye el estado de la ACL.")

    deseados: dict[str, str] = {}
    for host in HOSTS_AUTORIZADOS:
        estado = acls.get(host)
        if not isinstance(estado, dict):
            raise ErrorAdaptador(f"Falta el estado del host {host} en la lectura previa.")
        if estado.get("ace") == "indeterminado":
            raise ErrorAdaptador(f"El estado del host {host} es indeterminado.")
        # Conservar el estado actual; ace es el resultado efectivo de la ACL.
        if estado.get("internet_permitido") is True:
            deseados[host] = "permit"
        elif estado.get("internet_permitido") is False:
            deseados[host] = "deny"
        elif estado.get("ace") in ("permit", "deny"):
            deseados[host] = estado["ace"]
        else:
            deseados[host] = "permit"

    deseados[host_objetivo] = (
        "permit" if nombre == "permitir_internet_pc1" else "deny"
    )

    aces: list[dict[str, Any]] = []
    for host, meta in sorted(
        HOSTS_AUTORIZADOS.items(), key=lambda item: item[1]["secuencia"]
    ):
        aces.append(
            {
                "sequence": meta["secuencia"],
                "grant": deseados[host],
                "protocol": "ip",
                "source": {"host": host},
                "destination": {"any": True},
            }
        )
    aces.append(
        {
            "sequence": SECUENCIA_CATCH_ALL,
            "grant": "permit",
            "protocol": "ip",
            "source": {"any": True},
            "destination": {"any": True},
        }
    )
    return aces


def ejecutar_playbook(
    archivo: str,
    nombre: str,
    argumentos: dict[str, Any],
    *,
    raiz: Path,
    timeout: int = 180,
    preestado: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if PLAYBOOKS.get(nombre) != archivo:
        raise ErrorAdaptador(f"Combinación nombre/playbook no autorizada: {nombre!r}, {archivo!r}.")

    # T3/T4 usan `targets`; T5/T6 actúan sobre el único router autorizado.
    targets = argumentos.get("targets") or [argumentos["equipo"]]
    raiz = Path(raiz)
    inventario = raiz / "ansible" / "inventory" / "hosts.yml"
    playbook = raiz / "ansible" / "playbooks" / archivo
    if not playbook.is_file() or not inventario.is_file():
        raise ErrorAdaptador("No existe el inventario o el playbook asociado.")

    with tempfile.TemporaryDirectory(prefix="netagent-ansible-") as temporal:
        base = Path(temporal)
        fragmentos = base / "fragmentos"
        (fragmentos / "pre").mkdir(parents=True)
        (fragmentos / "post").mkdir(parents=True)
        resultado_path = base / "resultado.json"
        plan_path = base / "plan.json"

        variables: dict[str, Any] = {
            "targets": targets,
            "fragmentos_dir": str(fragmentos),
            "resultado_path": str(resultado_path),
            "plan_path": str(plan_path),
        }
        if "equipo" in argumentos:
            variables["equipo"] = argumentos["equipo"]
        if nombre in ("leer_vlans_switches", "crear_vlan_switches"):
            variables["vlan_id"] = argumentos["vlan_id"]
        if nombre == "crear_vlan_switches":
            variables["vlan_name"] = argumentos["vlan_name"]
        if nombre in ("permitir_internet_pc1", "bloquear_internet_pc1"):
            host = argumentos["host"]
            variables.update(
                host=host,
                acl=ACL_PC1,
                alias_host=HOSTS_AUTORIZADOS[host]["alias"],
                secuencia_objetivo=HOSTS_AUTORIZADOS[host]["secuencia"],
                catch_all_seq=SECUENCIA_CATCH_ALL,
                hosts_autorizados=list(HOSTS_AUTORIZADOS),
                aces=_construir_aces(nombre, host, preestado),
            )

        entorno = os.environ.copy()
        entorno["ANSIBLE_CONFIG"] = str(raiz / "ansible" / "ansible.cfg")
        # Preferir el ansible-playbook del mismo entorno que ejecuta el agente.
        # Si se usa el del sistema, puede fallar el KEX con IOS antiguos.
        ejecutable = shutil.which("ansible-playbook")
        candidato = Path(sys.executable).with_name("ansible-playbook")
        if candidato.is_file() and (
            not ejecutable or Path(ejecutable).resolve() != candidato.resolve()
        ):
            ejecutable = str(candidato)
        if not ejecutable:
            raise ErrorAdaptador("No se encontró ansible-playbook en el PATH.")
        argv = [
            ejecutable,
            "-i",
            str(inventario),
            str(playbook),
            "--limit",
            ",".join([*targets, "localhost"]),
            "-e",
            json.dumps(variables, ensure_ascii=False),
        ]
        archivo_vault = entorno.get("ANSIBLE_VAULT_PASSWORD_FILE")
        if archivo_vault:
            argv += ["--vault-password-file", archivo_vault]

        try:
            proceso = subprocess.run(
                argv,
                cwd=raiz,
                env=entorno,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except FileNotFoundError as error:
            raise ErrorAdaptador("No se encontró ansible-playbook en el PATH.") from error
        except subprocess.TimeoutExpired as error:
            raise ErrorAdaptador(
                f"Ansible superó el tiempo de espera ({timeout}s)."
            ) from error

        if proceso.returncode != 0:
            detalle = (
                f"{proceso.stdout.strip()[-800:]}\n"
                f"{proceso.stderr.strip()[-400:]}"
            ).strip()
            raise ErrorAdaptador(
                f"Ansible terminó con código {proceso.returncode}: {detalle}"
            )
        if not resultado_path.is_file():
            raise ErrorAdaptador("Ansible no escribió el JSON en resultado_path.")

        try:
            salida = json.loads(resultado_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ErrorAdaptador("resultado_path no contiene un JSON válido.") from error

    if not isinstance(salida, dict):
        raise ErrorAdaptador("El JSON del playbook no es un objeto.")
    equipos = [r.get("equipo") for r in salida.get("results", [])]
    if sorted(equipos) != sorted(targets) or len(equipos) != len(set(equipos)):
        raise ErrorAdaptador(
            "El JSON del playbook no cubre exactamente los destinos solicitados."
        )
    return salida
