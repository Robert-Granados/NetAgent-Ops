"""Servidor web local para operar NetAgent-Ops con una UI elegante.

No ejecuta herramientas directamente: usa Controlador + construir_grafo(),
preservando aprobación humana, validación del gateway y registro JSONL.
"""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from langgraph.types import Command

from agente.controlador import SESIONES, Controlador
from agente.grafo import construir_grafo

RAIZ = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title="NetAgent-Ops UI",
    docs_url=None,
    redoc_url=None,
    telemetry={"tracing": False, "metrics": False, "logs": False},
)
SESIONES_WEB: dict[str, dict[str, Any]] = {}
LOCK = threading.Lock()


def _ahora_evento(tipo: str, datos: dict[str, Any]) -> dict[str, Any]:
    return {"type": tipo, "data": datos}


def _cola_sesion(sesion_id: str) -> asyncio.Queue:
    with LOCK:
        sesion = SESIONES_WEB.get(sesion_id)
        if not sesion:
            raise KeyError(sesion_id)
        return sesion["queue"]


def _emitir(sesion_id: str, tipo: str, datos: dict[str, Any]) -> None:
    try:
        cola = _cola_sesion(sesion_id)
    except KeyError:
        return
    evento = _ahora_evento(tipo, datos)
    try:
        loop = cola._loop  # type: ignore[attr-defined]
        loop.call_soon_threadsafe(cola.put_nowait, evento)
    except Exception:
        try:
            cola.put_nowait(evento)
        except Exception:
            pass


def _resumen_eventos(eventos: list[dict[str, Any]]) -> tuple[str, bool | None, list[str]]:
    """Deriva el estado real de una sesión a partir de sus eventos.

    `errores` vacío no significa éxito: una aprobación vencida o una
    verificación fallida también deben mostrarse como error.
    """
    estado = "pendiente"
    ok: bool | None = None
    errores: list[str] = []
    for ev in eventos:
        nombre = ev.get("evento")
        datos = ev.get("datos") or {}
        if nombre == "error":
            errores.append(str(datos.get("motivo") or "Error de ejecución"))
            estado, ok = "error", False
        elif nombre == "rechazo":
            errores.append(str(datos.get("motivo") or "Llamada rechazada"))
            estado, ok = "error", False
        elif nombre == "resultado":
            errores = [str(e) for e in (datos.get("errores") or [])]
            respuesta = str(datos.get("respuesta") or "")
            if respuesta.startswith("El operador no aprobó"):
                estado, ok = "cancelada", False
            elif errores or respuesta.startswith("No se ejecutó el cambio"):
                estado, ok = "error", False
                if not errores:
                    errores = [respuesta]
            else:
                estado, ok = "completada", True
    return estado, ok, errores


def _listar_sesiones(limit: int = 30) -> list[dict[str, Any]]:
    archivos = sorted(SESIONES.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    items = []
    for ruta in archivos[:limit]:
        resumen: dict[str, Any] = {
            "id": ruta.stem,
            "ruta": str(ruta),
            "mtime": ruta.stat().st_mtime,
        }
        eventos: list[dict[str, Any]] = []
        try:
            for linea in ruta.read_text(encoding="utf-8").splitlines():
                ev = json.loads(linea)
                eventos.append(ev)
                if ev.get("evento") == "solicitud":
                    resumen["instruccion"] = ev.get("datos", {}).get("instruccion")
                if ev.get("evento") == "resultado":
                    resumen["respuesta"] = ev.get("datos", {}).get("respuesta")
        except Exception:
            pass
        estado, ok, errores = _resumen_eventos(eventos)
        resumen["estado"] = estado
        resumen["ok"] = ok
        resumen["errores"] = errores
        items.append(resumen)
    return items


def _leer_sesion(sesion_id: str) -> list[dict[str, Any]]:
    ruta = SESIONES / f"{sesion_id}.jsonl"
    if not ruta.is_file():
        raise FileNotFoundError(sesion_id)
    eventos = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if linea.strip():
            eventos.append(json.loads(linea))
    return eventos


def _ejecutar_grafo(sesion_id: str, entrada: Any, config: dict[str, Any]) -> None:
    with LOCK:
        sesion = SESIONES_WEB.get(sesion_id)
    if not sesion:
        return
    controlador: Controlador = sesion["controlador"]
    grafo = sesion["grafo"]
    try:
        controlador.emitir("estado", estado="pensando")
        salida = grafo.invoke(entrada, config)
        if "__interrupt__" in salida:
            propuesta = salida["__interrupt__"][0].value
            with LOCK:
                SESIONES_WEB[sesion_id]["pending"] = propuesta
                SESIONES_WEB[sesion_id]["status"] = "waiting_approval"
            _emitir(sesion_id, "propuesta", {"propuesta": propuesta})
            return

        with LOCK:
            SESIONES_WEB[sesion_id]["status"] = "done"
            SESIONES_WEB[sesion_id]["last"] = salida
        respuesta = salida.get("respuesta", "Operación finalizada sin respuesta.")
        errores = [str(e) for e in (salida.get("errores") or [])]
        ejecucion = salida.get("ejecucion") or {}
        verificacion = salida.get("verificacion") or {}
        if ejecucion.get("cancelado"):
            estado = "cancelada"
        elif (
            errores
            or ejecucion.get("ok") is False
            or verificacion.get("ok") is False
            or str(respuesta).startswith("No se ejecutó el cambio")
        ):
            estado = "error"
            if not errores and str(respuesta).startswith("No se ejecutó el cambio"):
                errores = [respuesta]
        else:
            estado = "ok"
        _emitir(
            sesion_id,
            "final",
            {
                "estado": estado,
                "respuesta": respuesta,
                "errores": errores,
                "verificacion": salida.get("verificacion"),
                "registro": str(controlador.registro.ruta),
                "sesion_registro": controlador.sesion_id,
            },
        )
    except Exception as e:
        with LOCK:
            SESIONES_WEB[sesion_id]["status"] = "error"
        _emitir(sesion_id, "error", {"motivo": str(e)})
        _emitir(
            sesion_id,
            "final",
            {
                "respuesta": f"Error de sesión: {e}",
                "errores": [str(e)],
                "verificacion": None,
                "registro": str(controlador.registro.ruta),
                "sesion_registro": controlador.sesion_id,
            },
        )


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/health")
async def health() -> dict[str, Any]:
    """Sonda liviana para monitores locales; no toca la red ni el registro."""
    return {"ok": True, "servicio": "netagent-ops-ui"}


@app.get("/api/sessions")
async def api_sessions() -> list[dict[str, Any]]:
    return _listar_sesiones()


@app.get("/api/sessions/{sesion_id}")
async def api_session(sesion_id: str) -> list[dict[str, Any]]:
    try:
        return _leer_sesion(sesion_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Sesión no encontrada")


@app.post("/api/chat")
async def api_chat(request: Request) -> dict[str, Any]:
    body = await request.json()
    instruccion = str(body.get("instruccion", "")).strip()
    operador = str(body.get("operador", "tiffany")).strip() or "tiffany"
    if not instruccion:
        raise HTTPException(status_code=400, detail="instruccion vacía")

    sesion_id = uuid.uuid4().hex[:12]
    cola: asyncio.Queue = asyncio.Queue()
    cola._loop = asyncio.get_running_loop()  # type: ignore[attr-defined]

    def observador(tipo: str, datos: dict[str, Any]) -> None:
        _emitir(sesion_id, tipo, datos)

    try:
        controlador = Controlador(operador=operador, observador=observador)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    grafo = construir_grafo(controlador)
    config = {"configurable": {"thread_id": controlador.solicitud_id}}

    with LOCK:
        SESIONES_WEB[sesion_id] = {
            "id": sesion_id,
            "controlador": controlador,
            "grafo": grafo,
            "config": config,
            "queue": cola,
            "status": "running",
            "pending": None,
            "last": None,
        }

    hilo = threading.Thread(
        target=_ejecutar_grafo,
        args=(
            sesion_id,
            {
                "instruccion": instruccion,
                "operador": controlador.operador,
                "solicitud_id": controlador.solicitud_id,
            },
            config,
        ),
        daemon=True,
    )
    with LOCK:
        SESIONES_WEB[sesion_id]["thread"] = hilo
    hilo.start()

    return {
        "session_id": sesion_id,
        "registro": str(controlador.registro.ruta),
        "sesion_registro": controlador.sesion_id,
    }


@app.get("/api/events/{sesion_id}")
async def api_events(sesion_id: str) -> StreamingResponse:
    try:
        cola = _cola_sesion(sesion_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Sesión web no encontrada")

    async def gen():
        yield "event: ready\ndata: {}\n\n"
        while True:
            try:
                evento = await asyncio.wait_for(cola.get(), timeout=15)
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                with LOCK:
                    sesion = SESIONES_WEB.get(sesion_id)
                    status = sesion["status"] if sesion else "gone"
                if status in {"done", "error", "gone"}:
                    break
                continue
            tipo = evento["type"]
            data = json.dumps(evento["data"], ensure_ascii=False, default=str)
            yield f"event: {tipo}\ndata: {data}\n\n"
            if tipo == "final":
                break

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/approve/{sesion_id}")
async def api_approve(sesion_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    aprobado = bool(body.get("aprobado"))
    with LOCK:
        sesion = SESIONES_WEB.get(sesion_id)
    if not sesion:
        raise HTTPException(status_code=404, detail="Sesión no encontrada")
    propuesta = sesion.get("pending")
    if not propuesta or sesion.get("status") != "waiting_approval":
        raise HTTPException(status_code=409, detail="No hay aprobación pendiente")

    decision = {
        "aprobacion_id": propuesta.get("aprobacion_id"),
        "aprobado": aprobado,
        "operador": sesion["controlador"].operador,
    }
    with LOCK:
        sesion["pending"] = None
        sesion["status"] = "running"

    _emitir(sesion_id, "estado", {"estado": "reanudando", "aprobado": aprobado})
    hilo = threading.Thread(
        target=_ejecutar_grafo,
        args=(sesion_id, Command(resume=decision), sesion["config"]),
        daemon=True,
    )
    hilo.start()
    return {"ok": True}


def main() -> None:
    import uvicorn

    uvicorn.run("interfaz.web:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
