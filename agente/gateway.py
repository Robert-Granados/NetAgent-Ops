"""Gateway: única puerta de ejecución del catálogo (P1 capa 3, P2 R3).

Valida la llamada, exige aprobación para cambios, comprueba el preestado leído,
ejecuta solo el archivo asociado de forma fija (sin shell) y valida el JSON.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import validaciones as val
from .aprobaciones import GestorAprobaciones
from .catalogo import ACL_PC1, RUTAS_AUTORIZADAS, Herramienta

RAIZ = Path(__file__).resolve().parents[1]

__all__ = ["ErrorEjecucion", "Gateway"]


class ErrorEjecucion(RuntimeError):
    """Falló la ejecución o el contrato de la herramienta; falla cerrada."""


class Gateway:
    def __init__(
        self,
        aprobaciones: GestorAprobaciones,
        *,
        timeout: int = 120,
        raiz: Path = RAIZ,
    ) -> None:
        self.aprobaciones = aprobaciones
        self.timeout = timeout
        self.raiz = Path(raiz)
        self.duracion_ms = 0

    def ejecutar(
        self,
        nombre: str,
        argumentos: dict[str, Any],
        *,
        operador: str,
        solicitud_id: str,
        decision: dict[str, Any] | None = None,
        preestado: dict[str, Any] | None = None,
        rol: str = "operador",
    ) -> dict[str, Any]:
        ficha, args = val.validar_llamada(nombre, argumentos)
        val.validar_rol(rol, ficha)

        if ficha.tipo == "cambio":
            self._validar_preestado(nombre, args, preestado)
            if not isinstance(decision, dict):
                raise ErrorEjecucion(
                    f"{nombre} es una herramienta de cambio: requiere aprobación humana."
                )
            # Consumir la aprobación ANTES de escribir. Si no coincide, expiró o ya
            # se usó, resolver() falla y no se ejecuta nada.
            self.aprobaciones.resolver(
                decision.get("aprobacion_id"),
                bool(decision.get("aprobado")),
                operacion=nombre,
                argumentos=args,
                operador=operador,
                solicitud_id=solicitud_id,
            )

        tipo, objetivo = ficha.ejecutor.split(":", 1)
        if tipo == "python":
            salida = self._ejecutar_python(objetivo, nombre, args)
        elif tipo == "playbook":
            from .ejecutar_playbook import ejecutar_playbook

            salida = ejecutar_playbook(
                objetivo,
                nombre,
                args,
                raiz=self.raiz,
                timeout=self.timeout,
                preestado=preestado,
            )
        else:
            raise ErrorEjecucion(f"Ejecutor no soportado: {ficha.ejecutor!r}.")

        return val.validar_salida(nombre, salida)

    def _validar_preestado(
        self,
        nombre: str,
        args: dict[str, Any],
        preestado: dict[str, Any] | None,
    ) -> None:
        if not isinstance(preestado, dict) or preestado.get("ok") is not True:
            raise ErrorEjecucion(
                "No hay una lectura previa válida; no se ejecuta el cambio."
            )

        if nombre == "configurar_ruta_estatica":
            if preestado.get("equipo") != args["equipo"]:
                raise ErrorEjecucion("La lectura previa corresponde a otro equipo.")
            actual = preestado.get("ruta_por_defecto")
            if actual == args["siguiente_salto"]:
                raise ErrorEjecucion(
                    "El estado deseado ya existe: no hace falta configurar la ruta."
                )
            if actual is not None:
                raise ErrorEjecucion(
                    f"Existe una ruta por defecto distinta ({actual}); se requiere revisión."
                )
            arriba = {
                i.get("ip")
                for i in preestado.get("interfaces", [])
                if i.get("estado") == "up" and i.get("protocolo") == "up"
            }
            necesarias = set(RUTAS_AUTORIZADAS[args["equipo"]]["interfaces"])
            if not necesarias.issubset(arriba):
                raise ErrorEjecucion(
                    "Las interfaces relevantes no están up/up; no se aplica el cambio."
                )

        elif nombre == "crear_vlan_switches":
            resultados = {r.get("equipo"): r for r in preestado.get("results", [])}
            for destino in args["targets"]:
                resultado = resultados.get(destino)
                if not resultado or resultado.get("ok") is not True:
                    raise ErrorEjecucion(
                        f"No hay lectura previa válida de {destino}; no se aplica el cambio."
                    )
                if resultado.get("existe"):
                    if resultado.get("nombre") != args["vlan_name"]:
                        raise ErrorEjecucion(
                            f"{destino} ya tiene la VLAN {args['vlan_id']} con otro nombre."
                        )
                elif resultado.get("nombre") is not None:
                    raise ErrorEjecucion(f"Lectura de VLAN inconsistente en {destino}.")

        elif nombre in ("permitir_internet_pc1", "bloquear_internet_pc1"):
            if preestado.get("equipo") != args["equipo"]:
                raise ErrorEjecucion("La lectura previa corresponde a otro router.")
            acls = preestado.get("acls") or {}
            acl = acls.get(args["host"])
            if not isinstance(acl, dict):
                acl = preestado.get("acl_pc1") or {}
            if acl.get("nombre") != ACL_PC1 or acl.get("host") != args["host"]:
                raise ErrorEjecucion(
                    "La lectura previa no incluye la ACL del host solicitado en r2."
                )
            if acl.get("ace") == "indeterminado":
                raise ErrorEjecucion(
                    "La ACL tiene reglas contradictorias; se requiere revisión manual."
                )
            deseado = nombre == "permitir_internet_pc1"
            if acl.get("internet_permitido") is deseado:
                raise ErrorEjecucion(
                    "El estado deseado ya existe: no hace falta modificar la ACL."
                )

    def _ejecutar_python(
        self, relativo: str, nombre: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        script = (self.raiz / relativo).resolve()
        if not script.is_file():
            raise ErrorEjecucion(f"No existe el ejecutable asociado: {relativo}.")

        argv = [sys.executable, str(script)]
        if nombre == "leer_estado_router":
            argv += ["--equipo", args["equipo"]]
        elif nombre == "configurar_ruta_estatica":
            argv += [
                "--equipo",
                args["equipo"],
                "--destino",
                args["destino"],
                "--siguiente-salto",
                args["siguiente_salto"],
                # La aprobación ya fue consumida por el gateway; la CLI no debe
                # volver a leer stdin (podría estar agotado tras el `SI`).
                "--aprobado-por-agente",
            ]
        else:
            raise ErrorEjecucion(f"No hay armado de argv para {nombre}.")

        inicio = time.monotonic()
        try:
            proceso = subprocess.run(
                argv,
                cwd=self.raiz,
                env=os.environ.copy(),
                capture_output=True,
                text=True,
                timeout=self.timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ErrorEjecucion(
                f"Se agotó el tiempo de espera ({self.timeout}s) en {nombre}."
            ) from error
        except OSError as error:
            raise ErrorEjecucion(f"No se pudo iniciar {relativo}: {error}.") from error
        self.duracion_ms = round((time.monotonic() - inicio) * 1000)

        if proceso.returncode not in (0, 1):
            raise ErrorEjecucion(
                f"{nombre} terminó con código {proceso.returncode}: "
                f"{proceso.stderr.strip()[:300]}"
            )
        try:
            salida = json.loads(proceso.stdout)
        except json.JSONDecodeError as error:
            raise ErrorEjecucion(
                f"{nombre} no devolvió un único JSON válido en stdout."
            ) from error
        if not isinstance(salida, dict):
            raise ErrorEjecucion(f"{nombre} devolvió un JSON que no es objeto.")
        return salida
