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

from .catalogo import ACL_PC1

__all__ = ["ErrorAdaptador", "ejecutar_playbook"]

PLAYBOOKS = {
    "leer_vlans_switches": "leer_vlans.yml",
    "crear_vlan_switches": "crear_vlan.yml",
    "permitir_internet_pc1": "permitir_internet_pc1.yml",
    "bloquear_internet_pc1": "bloquear_internet_pc1.yml",
}


class ErrorAdaptador(RuntimeError):
    """El playbook no produjo un JSON válido y completo."""


def ejecutar_playbook(
    archivo: str,
    nombre: str,
    argumentos: dict[str, Any],
    *,
    raiz: Path,
    timeout: int = 180,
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
            variables.update(host=argumentos["host"], acl=ACL_PC1)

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
