"""Orquestación LangGraph del ciclo P2: instrucción → lectura → propuesta →
aprobación humana → cambio → verificación → registro.

La pausa se implementa con `interrupt()` + checkpointer; la escritura en IOS
ocurre siempre en un nodo posterior a la reanudación.
"""

from __future__ import annotations

import json
from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import validaciones as val
from .catalogo import HOSTS_AUTORIZADOS, definiciones, verificacion_de
from .controlador import Controlador

__all__ = ["EstadoAgente", "construir_grafo"]

SISTEMA_LECTURA = (
    "Sos NetAgent-Ops, un asistente de operación de red. Solo podés solicitar "
    "herramientas registradas del catálogo. Para diagnosticar routers usá "
    "leer_estado_router; para consultar VLANs en switches usá leer_vlans_switches. "
    "Pedí exactamente UNA herramienta de LECTURA con los argumentos del esquema. "
    "No inventes observaciones, no propongas cambios sin leer antes y no incluyas "
    "credenciales en ningún mensaje. Respondé en español."
)

SISTEMA_CAMBIO = (
    "Recibiste el JSON real de la lectura. Solo podés proponer una herramienta de CAMBIO "
    "del catálogo si la lectura justifica la corrección y los parámetros son válidos: "
    "configurar_ruta_estatica solo después de leer_estado_router; crear_vlan_switches "
    "solo después de leer_vlans_switches. Para permitir o bloquear el acceso a Internet "
    "de un host gestionado (PC1, PC-ADMIN o PC-SRV30) usá permitir_internet_pc1 o "
    "bloquear_internet_pc1, siempre después de leer el estado de r2. El operador debe "
    "aprobar explícitamente; tu respuesta no aprueba nada. Si el estado deseado ya existe "
    "o la lectura falló, no propongas ningún cambio y explicá por qué. Respondé en español."
)

SISTEMA_SEGUNDA_LECTURA = (
    "La instrucción menciona switches y routers: antes de proponer cambios hay que "
    "completar el diagnóstico con la lectura complementaria. Pedí exactamente UNA "
    "herramienta de LECTURA con los argumentos del esquema. No propongas cambios aún, "
    "no inventes datos y no incluyas credenciales. Respondé en español."
)


def _resumir_router(salida: dict[str, Any]) -> str:
    equipo = salida.get("equipo") or "el router"
    ruta = salida.get("ruta_por_defecto") or "sin ruta por defecto"
    interfaces = [i for i in salida.get("interfaces") or [] if isinstance(i, dict)]
    activas = [
        str(i.get("nombre")) + (f" ({i['ip']})" if i.get("ip") else "")
        for i in interfaces
        if i.get("estado") == "up" and i.get("protocolo") == "up"
    ]
    caidas = [
        str(i.get("nombre"))
        for i in interfaces
        if i.get("estado") != "up" or i.get("protocolo") != "up"
    ]
    tramo = f"{equipo}: ruta por defecto {ruta}"
    if activas:
        tramo += "; interfaces activas " + ", ".join(activas)
    if caidas:
        tramo += "; sin enlace " + ", ".join(caidas)
    acls = salida.get("acls")
    if not isinstance(acls, dict) or not acls:
        acl_unica = salida.get("acl_pc1") or {}
        acls = {acl_unica.get("host"): acl_unica} if acl_unica.get("host") else {}
    detalle_acls: list[str] = []
    for acl in acls.values():
        if not isinstance(acl, dict) or not acl.get("host"):
            continue
        alias = acl.get("alias") or acl["host"]
        if acl.get("aplicada") is not True:
            estado = "sin ACL aplicada"
        elif acl.get("internet_permitido") is True:
            estado = "con Internet permitido"
        elif acl.get("internet_permitido") is False:
            estado = "bloqueado hacia Internet"
        else:
            estado = "con reglas contradictorias"
        detalle_acls.append(f"{alias} ({acl['host']}) {estado}")
    if detalle_acls:
        tramo += "; " + "; ".join(detalle_acls)
    return tramo + "."


def _resumir_vlans(salida: dict[str, Any]) -> str:
    vlan = salida.get("vlan_id")
    presentes: list[str] = []
    ausentes: list[str] = []
    for resultado in salida.get("results") or []:
        if not isinstance(resultado, dict) or not resultado.get("equipo"):
            continue
        etiqueta = str(resultado["equipo"])
        if resultado.get("nombre"):
            etiqueta += f" ({resultado['nombre']})"
        (presentes if resultado.get("existe") else ausentes).append(etiqueta)
    partes: list[str] = []
    if presentes:
        partes.append(f"VLAN {vlan} presente en " + ", ".join(presentes))
    if ausentes:
        partes.append(f"VLAN {vlan} ausente en " + ", ".join(ausentes))
    return "; ".join(partes) + "." if partes else ""


def _resumir_lecturas(lecturas: list[dict[str, Any]]) -> str:
    """Resumen en español de las lecturas ya ejecutadas.

    Se usa cuando el modelo no devuelve texto publicable (por ejemplo, gastó
    los tokens en el razonamiento y no llegó a responder). El operador ve
    igualmente el estado leído en lugar de un mensaje vacío de contenido.
    """
    partes: list[str] = []
    for item in lecturas:
        salida = item.get("salida") or {}
        if not salida.get("ok"):
            continue
        if item.get("nombre") == "leer_estado_router":
            partes.append(_resumir_router(salida))
        elif item.get("nombre") == "leer_vlans_switches":
            partes.append(_resumir_vlans(salida))
    return " ".join(parte for parte in partes if parte)


class EstadoAgente(TypedDict, total=False):
    instruccion: str
    operador: str
    solicitud_id: str
    mensajes: list[dict[str, Any]]
    herramienta_lectura: str
    llamada_lectura: dict[str, Any]
    lectura_previa: dict[str, Any]
    lecturas: list[dict[str, Any]]
    llamada_cambio: dict[str, Any]
    propuesta: dict[str, Any]
    decision: dict[str, Any]
    ejecucion: dict[str, Any]
    verificacion: dict[str, Any]
    respuesta: str
    errores: list[str]


def construir_grafo(
    controlador: Controlador,
    *,
    lecturas: tuple[str, ...] = ("leer_estado_router", "leer_vlans_switches"),
    cambios: tuple[str, ...] = (
        "configurar_ruta_estatica",
        "crear_vlan_switches",
        "permitir_internet_pc1",
        "bloquear_internet_pc1",
    ),
    checkpointer: Any = None,
):
    """Compila el grafo con las seis herramientas del catálogo (T1-T6)."""
    registro = controlador.registro
    llm = controlador.llm
    gateway = controlador.gateway

    def interpretar(state: EstadoAgente) -> dict[str, Any]:
        mensajes: list[dict[str, Any]] = [
            {"role": "system", "content": SISTEMA_LECTURA},
            {"role": "user", "content": state["instruccion"]},
        ]
        try:
            respuesta = llm.chat(mensajes, definiciones(nombres=lecturas))
            llamadas = llm.llamadas(respuesta)
        except Exception as error:  # la red no se toca si el modelo falla
            return {
                "mensajes": mensajes,
                "errores": [f"Fallo del modelo: {error}"],
                "respuesta": "No pude interpretar la instrucción; no se ejecutó ninguna herramienta.",
            }
        if not llamadas:
            return {
                "mensajes": mensajes,
                "errores": ["El modelo no devolvió ninguna llamada a herramienta de lectura."],
                "respuesta": llm.texto(respuesta) or "No se seleccionó ninguna herramienta de lectura.",
            }

        llamada = llamadas[0]
        try:
            _, args = val.validar_llamada(llamada.nombre, llamada.argumentos)
        except Exception as error:
            registro.evento(
                "rechazo",
                herramienta=llamada.nombre,
                argumentos=llamada.argumentos,
                motivo=str(error),
            )
            return {
                "mensajes": mensajes,
                "errores": [str(error)],
                "respuesta": f"Llamada rechazada por validación local: {error}",
            }

        registro.evento(
            "solicitud",
            instruccion=state["instruccion"],
            herramienta=llamada.nombre,
            argumentos=args,
            operador=controlador.operador,
            modelo=llm.modelo,
        )
        if hasattr(controlador, "emitir"): controlador.emitir("lectura_inicio", herramienta=llamada.nombre, argumentos=args)
        try:
            salida = gateway.ejecutar(
                llamada.nombre,
                args,
                operador=controlador.operador,
                solicitud_id=controlador.solicitud_id,
            )
        except Exception as error:
            registro.evento("error", herramienta=llamada.nombre, motivo=str(error))
            if hasattr(controlador, "emitir"): controlador.emitir("error", herramienta=llamada.nombre, motivo=str(error))
            return {
                "mensajes": mensajes,
                "errores": [str(error)],
                "respuesta": f"No se pudo ejecutar la lectura: {error}",
            }

        registro.evento(
            "lectura_previa",
            herramienta=llamada.nombre,
            argumentos=args,
            salida=salida,
            duracion_ms=gateway.duracion_ms,
        )
        if hasattr(controlador, "emitir"): controlador.emitir("lectura_ok", herramienta=llamada.nombre, argumentos=args, salida=salida, duracion_ms=gateway.duracion_ms)
        return {
            "mensajes": mensajes
            + [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": llamada.nombre, "arguments": args}}
                    ],
                }
            ],
            "herramienta_lectura": llamada.nombre,
            "llamada_lectura": {"nombre": llamada.nombre, "argumentos": args},
            "lectura_previa": salida,
            "lecturas": [
                {"nombre": llamada.nombre, "argumentos": args, "salida": salida}
            ],
        }

    def necesita_segunda_lectura(state: EstadoAgente) -> bool:
        """Caso combinado del P1 §4.3: completar T3 + T1 antes de proponer cambios."""
        primera = state.get("herramienta_lectura")
        if primera not in lecturas or len(state.get("lecturas", [])) >= 2:
            return False
        instruccion = str(state.get("instruccion", "")).lower()
        menciona_switches = any(
            palabra in instruccion for palabra in ("switch", "vlan", "sw1", "sw2")
        )
        menciona_routers = any(
            palabra in instruccion
            for palabra in ("router", "r1", "r2", "ruta", "salida", "internet")
        )
        return (primera == "leer_vlans_switches" and menciona_routers) or (
            primera == "leer_estado_router" and menciona_switches
        )

    def interpretar_segunda(state: EstadoAgente) -> dict[str, Any]:
        complementaria = (
            "leer_estado_router"
            if state["herramienta_lectura"] == "leer_vlans_switches"
            else "leer_vlans_switches"
        )
        primera = state["lecturas"][0]
        mensajes = state["mensajes"] + [
            {
                "role": "user",
                "content": (
                    f"Lectura ya obtenida ({primera['nombre']}): "
                    f"{json.dumps(primera['salida'], ensure_ascii=False)}. "
                    f"Pedí ahora la lectura complementaria con {complementaria}."
                ),
            },
            {"role": "user", "content": SISTEMA_SEGUNDA_LECTURA},
        ]
        try:
            respuesta = llm.chat(mensajes, definiciones(nombres=(complementaria,)))
            llamadas = llm.llamadas(respuesta)
        except Exception as error:
            registro.evento("error_lectura", herramienta=complementaria, motivo=str(error))
            return {"errores": [f"Fallo en la segunda lectura: {error}"]}
        if not llamadas or llamadas[0].nombre != complementaria:
            registro.evento(
                "rechazo",
                herramienta=llamadas[0].nombre if llamadas else None,
                motivo=f"Se esperaba la lectura complementaria {complementaria}.",
            )
            return {"errores": [f"Se esperaba la lectura complementaria {complementaria}."]}

        llamada = llamadas[0]
        try:
            _, args = val.validar_llamada(llamada.nombre, llamada.argumentos)
        except Exception as error:
            registro.evento(
                "rechazo",
                herramienta=llamada.nombre,
                argumentos=llamada.argumentos,
                motivo=str(error),
            )
            return {"errores": [str(error)]}

        registro.evento(
            "solicitud",
            instruccion=state["instruccion"],
            herramienta=llamada.nombre,
            argumentos=args,
            operador=controlador.operador,
            modelo=llm.modelo,
        )
        if hasattr(controlador, "emitir"): controlador.emitir("lectura_inicio", herramienta=llamada.nombre, argumentos=args)
        try:
            salida = gateway.ejecutar(
                llamada.nombre,
                args,
                operador=controlador.operador,
                solicitud_id=controlador.solicitud_id,
            )
        except Exception as error:
            registro.evento("error", herramienta=llamada.nombre, motivo=str(error))
            if hasattr(controlador, "emitir"): controlador.emitir("error", herramienta=llamada.nombre, motivo=str(error))
            return {"errores": [str(error)]}
        registro.evento(
            "lectura_previa",
            herramienta=llamada.nombre,
            argumentos=args,
            salida=salida,
            duracion_ms=gateway.duracion_ms,
        )
        if hasattr(controlador, "emitir"): controlador.emitir("lectura_ok", herramienta=llamada.nombre, argumentos=args, salida=salida, duracion_ms=gateway.duracion_ms)
        return {
            "mensajes": mensajes
            + [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": llamada.nombre, "arguments": args}}
                    ],
                }
            ],
            "herramienta_lectura": llamada.nombre,
            "llamada_lectura": {"nombre": llamada.nombre, "argumentos": args},
            "lectura_previa": salida,
            "lecturas": state.get("lecturas", [])
            + [{"nombre": llamada.nombre, "argumentos": args, "salida": salida}],
        }

    def evaluar(state: EstadoAgente) -> dict[str, Any]:
        lectura = state["lectura_previa"]
        if not lectura.get("ok"):
            motivos = "; ".join(
                str(e) for e in lectura.get("errores", []) if str(e).strip()
            ) or (
                "la lectura no devolvió datos válidos de los equipos; "
                "revisá conectividad y credenciales SSH"
            )
            return {
                "errores": [f"Lectura fallida: {motivos}"],
                "respuesta": (
                    f"No se pudo diagnosticar el equipo: {motivos.rstrip('.')}. "
                    "No se propuso ningún cambio."
                ),
            }

        lecturas_realizadas = state.get("lecturas") or [
            {
                "nombre": state["herramienta_lectura"],
                "argumentos": state.get("llamada_lectura", {}).get("argumentos", {}),
                "salida": lectura,
            }
        ]
        mensajes = (
            state["mensajes"]
            + [
                {
                    "role": "tool",
                    "content": json.dumps(item["salida"], ensure_ascii=False),
                    "tool_name": item["nombre"],
                }
                for item in lecturas_realizadas
            ]
            + [{"role": "user", "content": SISTEMA_CAMBIO}]
        )
        try:
            respuesta = llm.chat(mensajes, definiciones(nombres=cambios))
            llamadas = llm.llamadas(respuesta)
        except Exception as error:
            return {
                "errores": [f"Fallo del modelo al evaluar: {error}"],
                "respuesta": "No pude evaluar la lectura; no se propuso ningún cambio.",
            }
        if not llamadas:
            resumen_lectura = _resumir_lecturas(lecturas_realizadas)
            # qwen3:8b responde a veces en prosa aunque reciba `tools`; se le
            # pide una sola vez que use la interfaz estructurada. El rechazo
            # sigue siendo conservador si vuelve a fallar.
            if (
                hasattr(llm, "chat_reforzado")
                and any(
                    palabra in str(state.get("instruccion", "")).lower()
                    for palabra in ("permit", "bloque", "acceso", "internet")
                )
            ):
                try:
                    respuesta = llm.chat_reforzado(mensajes, definiciones(nombres=cambios))
                    llamadas = llm.llamadas(respuesta)
                except Exception as error:
                    return {
                        "errores": [f"Fallo del modelo al evaluar: {error}"],
                        "respuesta": "No pude evaluar la lectura; no se propuso ningún cambio.",
                    }
            if not llamadas:
                if texto := llm.texto(respuesta):
                    return {"respuesta": texto}
                if resumen_lectura:
                    return {
                        "respuesta": resumen_lectura + " No se propone ningún cambio."
                    }
                return {
                    "respuesta": "La lectura no justifica un cambio; no se propuso ninguna acción.",
                }

        llamada = llamadas[0]
        try:
            _, args = val.validar_llamada(llamada.nombre, llamada.argumentos)
        except Exception as error:
            registro.evento(
                "rechazo",
                herramienta=llamada.nombre,
                argumentos=llamada.argumentos,
                motivo=str(error),
            )
            return {
                "errores": [str(error)],
                "respuesta": f"Propuesta rechazada por validación local: {error}",
            }

        nombre_cambio = llamada.nombre
        lectura_t1 = any(
            item["nombre"] == "leer_estado_router" and item["salida"].get("ok")
            for item in lecturas_realizadas
        )
        lectura_t3 = any(
            item["nombre"] == "leer_vlans_switches" and item["salida"].get("ok")
            for item in lecturas_realizadas
        )
        herramienta_previa = (
            "leer_vlans_switches"
            if nombre_cambio == "crear_vlan_switches"
            else "leer_estado_router"
        )
        lectura = next(
            (
                item["salida"]
                for item in reversed(lecturas_realizadas)
                if item["nombre"] == herramienta_previa and item["salida"].get("ok")
            ),
            lectura,
        )

        if nombre_cambio == "configurar_ruta_estatica":
            if not lectura_t1 or args.get("equipo") != lectura.get("equipo"):
                return {
                    "errores": ["La propuesta no corresponde a la lectura previa del router."],
                    "respuesta": "La propuesta no corresponde al router diagnosticado; no se continúa.",
                }
            if lectura.get("ruta_por_defecto") == args.get("siguiente_salto"):
                return {
                    "respuesta": "El estado deseado ya existe en el router; no se propone un nuevo cambio.",
                }
            contexto_vlans = [
                item["salida"]
                for item in lecturas_realizadas
                if item["nombre"] == "leer_vlans_switches" and item["salida"].get("ok")
            ]
            motivo = (
                "Lectura de switches completada; el router no tiene ruta por defecto."
                if contexto_vlans
                else "La lectura previa indica ruta por defecto ausente o distinta."
            )
            resumen = {
                "equipo": lectura.get("equipo"),
                "ruta_por_defecto": lectura.get("ruta_por_defecto"),
            }
            for salida_vlans in contexto_vlans:
                resumen["switches"] = {
                    r.get("equipo"): {
                        "existe": r.get("existe"),
                        "nombre": r.get("nombre"),
                    }
                    for r in salida_vlans.get("results", [])
                }
                resumen["vlan_id"] = salida_vlans.get("vlan_id")
        elif nombre_cambio == "crear_vlan_switches":
            if not lectura_t3:
                return {
                    "errores": ["La propuesta requiere una lectura previa de VLANs."],
                    "respuesta": "No hay lectura previa de switches; no se propone el cambio.",
                }
            resultados = lectura.get("results", [])
            consultados = {r.get("equipo") for r in resultados}
            if consultados != set(args["targets"]):
                return {
                    "errores": ["Los switches propuestos no coinciden con los leídos."],
                    "respuesta": "Los switches propuestos no coinciden con la lectura; no se continúa.",
                }
            if all(
                r.get("existe") and r.get("nombre") == args["vlan_name"] for r in resultados
            ):
                return {
                    "respuesta": "La VLAN ya existe con el nombre solicitado en todos los switches; no se propone un cambio.",
                }
            if any(r.get("existe") for r in resultados):
                return {
                    "errores": ["Existe una VLAN con otro nombre en algún switch."],
                    "respuesta": "La VLAN ya existe con otro nombre; se requiere revisión humana, no se propone sobrescribirla.",
                }
            motivo = "La lectura previa indica que la VLAN falta en los switches solicitados."
            resumen = {
                "targets": args["targets"],
                "vlan_id": args["vlan_id"],
                "vlan_name": args["vlan_name"],
            }
        elif nombre_cambio in ("permitir_internet_pc1", "bloquear_internet_pc1"):
            if not lectura_t1 or lectura.get("equipo") != args["equipo"]:
                return {
                    "errores": ["La propuesta no corresponde a la lectura previa de r2."],
                    "respuesta": "La propuesta no corresponde al router diagnosticado; no se continúa.",
                }
            acls = lectura.get("acls") or {}
            acl = acls.get(args["host"])
            if not isinstance(acl, dict):
                acl = lectura.get("acl_pc1") or {}
            if acl.get("host") != args["host"]:
                return {
                    "errores": ["La lectura previa no incluye el host solicitado."],
                    "respuesta": "La lectura previa no incluye el host solicitado; no se continúa.",
                }
            deseado = nombre_cambio == "permitir_internet_pc1"
            if acl.get("ace") == "indeterminado":
                return {
                    "errores": ["La ACL del host tiene reglas contradictorias."],
                    "respuesta": "La ACL requiere revisión manual; no se propone un cambio.",
                }
            if acl.get("internet_permitido") is deseado:
                return {
                    "respuesta": (
                        "El estado deseado ya está aplicado en r2; no se propone un cambio."
                    )
                }
            alias = HOSTS_AUTORIZADOS[args["host"]]["alias"]
            estado_actual = (
                "permitido"
                if acl.get("internet_permitido") is True
                else "bloqueado"
                if acl.get("internet_permitido") is False
                else "sin ACL"
            )
            motivo = (
                f"r2 no tiene la regla que {'permite' if deseado else 'bloquea'} "
                f"el tráfico de {alias} ({args['host']}) hacia Internet."
            )
            resumen = {
                "equipo": lectura.get("equipo"),
                "acl": acl.get("nombre"),
                "host": args["host"],
                "alias": alias,
                "estado_actual": estado_actual,
                "aplicada": acl.get("aplicada"),
            }
        else:  # falla cerrada
            return {
                "errores": [f"Cambio sin evaluación definida: {nombre_cambio}."],
                "respuesta": "No se puede proponer esa operación sin una evaluación registrada.",
            }

        aprobacion = controlador.aprobaciones.emitir(
            nombre_cambio, args, controlador.operador, controlador.solicitud_id
        )
        propuesta = aprobacion.publica()
        propuesta["motivo"] = motivo
        propuesta["resumen_lectura"] = resumen
        registro.evento("propuesta", propuesta=propuesta)
        if hasattr(controlador, "emitir"): controlador.emitir("propuesta", propuesta=propuesta)
        return {
            "llamada_cambio": {"nombre": llamada.nombre, "argumentos": args},
            "lectura_previa": lectura,
            "propuesta": propuesta,
        }

    def nodo_aprobacion(state: EstadoAgente) -> dict[str, Any]:
        decision = interrupt(state["propuesta"])
        if not isinstance(decision, dict) or "aprobado" not in decision:
            decision = {"aprobado": False, "motivo": "decisión inválida"}
        return {"decision": decision}

    def ejecutar_cambio(state: EstadoAgente) -> dict[str, Any]:
        decision = state["decision"]
        propuesta = state["propuesta"]
        registro.evento(
            "aprobacion",
            aprobado=bool(decision.get("aprobado")),
            aprobacion_id=propuesta.get("aprobacion_id"),
            operador=controlador.operador,
        )
        if hasattr(controlador, "emitir"): controlador.emitir("aprobacion", aprobado=bool(decision.get("aprobado")), aprobacion_id=propuesta.get("aprobacion_id"))
        if not decision.get("aprobado"):
            if hasattr(controlador, "emitir"): controlador.emitir("cancelado", respuesta="El operador no aprobó el cambio.")
            return {
                "ejecucion": {"ok": False, "cancelado": True},
                "respuesta": "El operador no aprobó el cambio. No se escribió en el equipo.",
            }

        llamada = state["llamada_cambio"]
        if hasattr(controlador, "emitir"): controlador.emitir("ejecucion_inicio", herramienta=llamada["nombre"], argumentos=llamada["argumentos"])
        try:
            salida = gateway.ejecutar(
                llamada["nombre"],
                llamada["argumentos"],
                operador=controlador.operador,
                solicitud_id=controlador.solicitud_id,
                decision=decision,
                preestado=state["lectura_previa"],
            )
        except Exception as error:
            registro.evento("error", herramienta=llamada["nombre"], motivo=str(error))
            if hasattr(controlador, "emitir"): controlador.emitir("error", herramienta=llamada["nombre"], motivo=str(error))
            return {
                "ejecucion": {"ok": False, "errores": [str(error)]},
                "errores": [str(error)],
                "respuesta": f"No se ejecutó el cambio: {error}",
            }
        registro.evento(
            "ejecucion",
            herramienta=llamada["nombre"],
            argumentos=llamada["argumentos"],
            salida=salida,
            duracion_ms=gateway.duracion_ms,
        )
        if hasattr(controlador, "emitir"): controlador.emitir("ejecucion_ok", herramienta=llamada["nombre"], salida=salida, duracion_ms=gateway.duracion_ms)
        return {"ejecucion": salida}

    def verificar(state: EstadoAgente) -> dict[str, Any]:
        cambio = state["llamada_cambio"]
        nombre = verificacion_de(cambio["nombre"])
        if not nombre:
            return {"respuesta": "El cambio terminó, pero no hay herramienta de verificación definida."}
        if nombre == "leer_estado_router":
            args = {"equipo": cambio["argumentos"]["equipo"]}
        else:
            args = {
                "targets": cambio["argumentos"]["targets"],
                "vlan_id": cambio["argumentos"]["vlan_id"],
            }
        if hasattr(controlador, "emitir"): controlador.emitir("verificacion_inicio", herramienta=nombre, argumentos=args)
        try:
            salida = gateway.ejecutar(
                nombre,
                args,
                operador=controlador.operador,
                solicitud_id=controlador.solicitud_id,
            )
        except Exception as error:
            registro.evento("error", herramienta=nombre, motivo=str(error))
            if hasattr(controlador, "emitir"): controlador.emitir("error", herramienta=nombre, motivo=str(error))
            return {
                "verificacion": {"ok": False, "errores": [str(error)]},
                "errores": [f"La verificación falló: {error}"],
                "respuesta": f"El cambio se ejecutó, pero la verificación falló: {error}",
            }
        registro.evento(
            "verificacion",
            herramienta=nombre,
            argumentos=args,
            salida=salida,
            duracion_ms=gateway.duracion_ms,
        )
        if hasattr(controlador, "emitir"): controlador.emitir("verificacion_ok", herramienta=nombre, salida=salida, duracion_ms=gateway.duracion_ms)

        argumentos = cambio["argumentos"]
        if cambio["nombre"] == "configurar_ruta_estatica":
            esperado = argumentos["siguiente_salto"]
            exito = bool(salida.get("ok")) and salida.get("ruta_por_defecto") == esperado
            detalle = f"ruta por defecto vía {esperado}"
            objetivo = argumentos["equipo"]
        elif cambio["nombre"] == "crear_vlan_switches":
            esperado = argumentos["vlan_name"]
            resultados = salida.get("results", [])
            exito = (
                bool(salida.get("ok"))
                and {r.get("equipo") for r in resultados} == set(argumentos["targets"])
                and all(r.get("nombre") == esperado and r.get("ok") for r in resultados)
            )
            detalle = f"VLAN {argumentos['vlan_id']} ({esperado})"
            objetivo = ", ".join(sorted(argumentos["targets"]))
        elif cambio["nombre"] in ("permitir_internet_pc1", "bloquear_internet_pc1"):
            acls = salida.get("acls") or {}
            acl = acls.get(argumentos["host"])
            if not isinstance(acl, dict):
                acl = salida.get("acl_pc1") or {}
            deseado = cambio["nombre"] == "permitir_internet_pc1"
            exito = (
                bool(salida.get("ok"))
                and acl.get("host") == argumentos["host"]
                and acl.get("aplicada") is True
                and acl.get("internet_permitido") is deseado
            )
            alias = HOSTS_AUTORIZADOS[argumentos["host"]]["alias"]
            detalle = (
                f"ACL {acl.get('nombre')} "
                f"{'permite' if deseado else 'bloquea'} a {alias} ({argumentos['host']})"
            )
            objetivo = "r2"
        else:  # falla cerrada
            return {
                "verificacion": salida,
                "respuesta": "No hay verificación definida para esa operación.",
            }

        if not exito:
            return {
                "verificacion": salida,
                "errores": [
                    "La lectura posterior no confirmó el estado esperado; "
                    "se requiere verificación manual."
                ],
                "respuesta": (
                    "La lectura posterior no confirmó el estado esperado. "
                    "Informe estado incierto y verifique manualmente antes de reintentar."
                ),
            }
        respuesta = f"Cambio aplicado y verificado en {objetivo}: {detalle}."
        comprobaciones = []
        for item in state.get("lecturas", []):
            if item["nombre"] != "leer_vlans_switches" or not item["salida"].get("ok"):
                continue
            resultados_vlans = item["salida"].get("results", [])
            if resultados_vlans and all(
                r.get("ok") and r.get("existe") and r.get("nombre")
                for r in resultados_vlans
            ):
                comprobaciones.append(
                    f"VLAN {item['salida'].get('vlan_id')} "
                    f"({resultados_vlans[0]['nombre']}) presente en "
                    f"{', '.join(r['equipo'] for r in resultados_vlans)}"
                )
        if comprobaciones:
            respuesta += " Comprobación previa: " + "; ".join(comprobaciones) + "."
        return {"verificacion": salida, "respuesta": respuesta}

    def resultado(state: EstadoAgente) -> dict[str, Any]:
        texto = state.get("respuesta") or "Operación finalizada."
        registro.evento(
            "resultado",
            respuesta=texto,
            errores=state.get("errores", []),
            verificacion=state.get("verificacion"),
        )
        if hasattr(controlador, "emitir"): controlador.emitir("resultado", respuesta=texto, errores=state.get("errores", []), verificacion=state.get("verificacion"))
        return {"respuesta": texto}

    grafo = StateGraph(EstadoAgente)
    grafo.add_node("interpretar", interpretar)
    grafo.add_node("interpretar_segunda", interpretar_segunda)
    grafo.add_node("evaluar", evaluar)
    grafo.add_node("aprobacion", nodo_aprobacion)
    grafo.add_node("ejecutar_cambio", ejecutar_cambio)
    grafo.add_node("verificar", verificar)
    grafo.add_node("resultado", resultado)

    grafo.add_edge(START, "interpretar")
    grafo.add_conditional_edges(
        "interpretar",
        lambda s: (
            "interpretar_segunda"
            if s.get("lectura_previa") and necesita_segunda_lectura(s)
            else "evaluar"
            if s.get("lectura_previa")
            else "resultado"
        ),
    )
    grafo.add_edge("interpretar_segunda", "evaluar")
    grafo.add_conditional_edges(
        "evaluar", lambda s: "aprobacion" if s.get("propuesta") else "resultado"
    )
    grafo.add_edge("aprobacion", "ejecutar_cambio")
    grafo.add_conditional_edges(
        "ejecutar_cambio",
        lambda s: "verificar" if s.get("ejecucion", {}).get("ok") else "resultado",
    )
    grafo.add_edge("verificar", "resultado")
    grafo.add_edge("resultado", END)
    return grafo.compile(checkpointer=checkpointer or InMemorySaver())
