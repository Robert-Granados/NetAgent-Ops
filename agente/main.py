"""Entrada de terminal de NetAgent-Ops.

Uso:
    python -m agente.main "Revisá el estado de r1"
    python -m agente.main --operador seidy --modelo qwen3:8b "Revisá r1"

La CLI es la única fuente de aprobación humana: reanuda el grafo con
`Command(resume=...)` usando el mismo `thread_id` de la sesión.
"""

from __future__ import annotations

import argparse
import os
import sys

from langgraph.types import Command

from .controlador import Controlador
from .grafo import construir_grafo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agente NetAgent-Ops (P2).")
    parser.add_argument("instruccion", nargs="+", help="Instrucción en lenguaje natural.")
    parser.add_argument(
        "--operador",
        default=os.getenv("NETAGENT_OPERADOR") or "operador",
        help="Identidad del operador que aprueba los cambios.",
    )
    parser.add_argument("--modelo", default=None, help="Etiqueta del modelo de Ollama.")
    args = parser.parse_args(argv)

    instruccion = " ".join(args.instruccion).strip()
    controlador = Controlador(operador=args.operador, modelo=args.modelo)
    grafo = construir_grafo(controlador)
    configuracion = {"configurable": {"thread_id": controlador.solicitud_id}}

    try:
        salida = grafo.invoke(
            {
                "instruccion": instruccion,
                "operador": controlador.operador,
                "solicitud_id": controlador.solicitud_id,
            },
            configuracion,
        )
        if "__interrupt__" in salida:
            propuesta = salida["__interrupt__"][0].value
            decision = controlador.pedir_decision(propuesta)
            salida = grafo.invoke(Command(resume=decision), configuracion)

        print("\n=== RESULTADO ===")
        print(salida.get("respuesta", "Operación finalizada sin respuesta."))
        print(f"\nRegistro de sesión: {controlador.registro.ruta}", file=sys.stderr)
        return 0 if not salida.get("errores") else 1
    finally:
        controlador.cerrar()


if __name__ == "__main__":
    sys.exit(main())
