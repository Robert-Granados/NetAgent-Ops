# NetAgent-Ops · Proyecto 2 (Grupo 5)

Agente local que interpreta instrucciones en lenguaje natural y actúa sobre la red
**solo** mediante un catálogo cerrado de seis herramientas: T1–T4 del Proyecto 1 y
T5/T6 como extensión para permitir o bloquear el acceso a Internet de los hosts
gestionados (PC1, PC-ADMIN y PC-SRV30) en r2.
Modelo local con Ollama + orquestación LangGraph + host de control Linux.

Se puede operar de **dos formas equivalentes**: la **CLI** de Python y una
**interfaz web local** (FastAPI) que conserva la aprobación humana, la validación
del gateway y el registro JSONL. Ambas usan el mismo grafo y el mismo catálogo.

## Estado actual

Implementación completa de las seis herramientas y de la cadena del agente,
validada con equipos reales (r1, r2, sw1, sw2), incluidos el caso combinado
T3 → T1 → T2 → T1 del P1 §4.3 y los casos T1 → T5/T6 → T1 de la ACL compartida
de hosts. **47 pruebas** automatizadas pasan. Además de la CLI, hay una interfaz web local
para escribir los pedidos y aprobar cambios con botones.

| Capa / archivo | Contenido |
|---|---|
| `agente/catalogo.py` | 6 herramientas con JSON Schema, tipo lectura/cambio, roles y ejecutor fijo |
| `agente/validaciones.py` | rechazo de nombres, campos extra, alias, rangos y pares router/salto |
| `agente/llm.py` | cliente `POST /api/chat` de Ollama y extracción de `tool_calls` |
| `agente/aprobaciones.py` | aprobación vinculada, de un solo uso y con caducidad de 5 min |
| `agente/gateway.py` | valida, exige aprobación, comprueba preestado y ejecuta sin `shell` |
| `agente/controlador.py` | entorno, credenciales, interacción humana y auditoría JSONL |
| `agente/grafo.py` | `interrupt()` de LangGraph: lectura (o T3 + T1 en el caso combinado) → propuesta → aprobación → cambio → verificación |
| `agente/main.py` | CLI; reanuda con `Command(resume=...)` y el mismo `thread_id` |
| `interfaz/web.py` | interfaz web local (FastAPI): consola, sesiones, actividad SSE y aprobación por botones |
| `interfaz/static/index.html` | UI sin build: pedidos, tarjetas de aprobación y panel de sesiones |
| `agente/ejecutar_playbook.py` | adaptador T3–T6: `-e` con JSON, `--limit`, sin salida cruda |
| `herramientas/estado_router.py` | T1 · lectura de interfaces, ruta por defecto y estado de la ACL compartida de hosts en r2 (SSH/Netmiko) |
| `herramientas/configurar_ruta.py` | T2 · lógica extraíble + CLI manual con `SI` (r1 y r2) |
| `herramientas/rutas_laboratorio.sh` | rutas persistentes hacia GNS3 (descubre el GW por DHCP) |
| `configuracion/netagent-rutas.{service,timer}` | reaplicación cada minuto y en cada arranque |
| `ansible/playbooks/leer_vlans.yml` | T3 · prelectura de VLAN por switch y agregado en un JSON |
| `ansible/playbooks/crear_vlan.yml` | T4 · prelectura → validación → creación → verificación |
| `ansible/playbooks/permitir_internet_pc1.yml` | T5 · ACL compartida `NETAGENT_PC1` en r2: permite el host pedido y conserva el estado de los demás, idempotente y verificada |
| `ansible/playbooks/bloquear_internet_pc1.yml` | T6 · ACL compartida `NETAGENT_PC1` en r2: bloquea el host pedido y conserva el estado de los demás, idempotente y verificada |


## Red del laboratorio y rutas desde el host

| Alias | IP de gestión | Acceso |
|---|---|---|
| `r1` | `10.1.1.1` | SSH `netagent` OK |
| `r2` | `192.168.99.1` | SSH `netagent` OK (llaves RSA generadas) |
| `sw1` | `192.168.99.11` | SSH `netagent` OK |
| `sw2` | `192.168.99.12` | SSH `netagent` OK |
| GW | `192.168.122.253` | descubierto por DHCP de `virbr0` |

Las rutas se instalan una vez y se reaplican solas:

```bash
sudo install -m 0755 herramientas/rutas_laboratorio.sh /usr/local/bin/netagent-rutas.sh
sudo install -m 0644 configuracion/netagent-rutas.service /etc/systemd/system/
sudo install -m 0644 configuracion/netagent-rutas.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now netagent-rutas.timer

/usr/local/bin/netagent-rutas.sh --check   # sin root, solo muestra las rutas
ip -4 route show | grep -E '10\.1\.1\.1|192\.168\.99\.'
systemctl is-active netagent-rutas.timer
```

El script usa `ip route replace` (idempotente) y toma el siguiente salto del
archivo de DHCP de libvirt, así que no se rompe si la IP del GW cambia.

### VLANs y hosts de prueba

Propósito de cada VLAN según el P1 §5.4. Los switches del proyecto son IOU y sus
puertos se llaman `Ethernet0/x`; el P1 los rotula como `Gi0/x`.

| VLAN | Nombre | Red | Propósito | Gateway en r2 |
|---|---|---|---|---|
| 10 | USUARIOS | `192.168.10.0/24` | Hosts de usuario | `192.168.10.1` (`Fa0/1.10`) |
| 20 | ADMINISTRATIVO | `192.168.20.0/24` | Segmento administrativo | `192.168.20.1` (`Fa0/1.20`) |
| 30 | SERVIDORES | `192.168.30.0/24` | VLAN de demostración que crea el agente (caso 4.2) | `192.168.30.1` (`Fa0/1.30`) |
| 99 | GESTION | `192.168.99.0/24` | Gestión SSH de switches y host de control | `192.168.99.1` (`Fa0/1.99`) |

Hosts conectados o previstos (VPCS estáticos; no tienen SSH, pero T5/T6 los
admite como destino de la ACL por su IP):

| Host | Switch / puerto | VLAN | IP / gateway |
|---|---|---|---|
| PC1 (existente) | SW2 `Ethernet0/2` (access) | 10 | `192.168.10.10/24` / `192.168.10.1` |
| PC-ADMIN | SW1 `Ethernet0/2` (access) | 20 | `192.168.20.10/24` / `192.168.20.1` |
| PC-SRV30 | SW2 `Ethernet0/1` (access) | 30 | `192.168.30.10/24` / `192.168.30.1` |

Los hosts adicionales sirven para el mínimo viable de demostración: permiten probar
salida real por VLAN 20 y por VLAN 30 en el caso 4.3. No se agregan al inventario
de Ansible; el catálogo del agente solo los admite como destino de T5/T6.

**Orden importante:** la VLAN 30 debe estar ausente al inicio del caso 4.2. Si se
conecta `PC-SRV30`, dejar su puerto en `shutdown` (o VLAN 1) hasta que el agente
cree la VLAN 30; recién entonces configurar `switchport access vlan 30`. La ACL
compartida `NETAGENT_PC1` mantiene una ACE por host; la regla final
`permit ip any any` deja pasar a los hosts que no estén bloqueados.

### r2: configuración aplicada en consola

El error inicial de r2 **no** era de rutas: tenía el puerto 22 cerrado. Se aplicó
por consola:

```text
enable
configure terminal
 username netagent privilege 15 secret <contraseña_del_laboratorio>
 ip domain-name netagent.local
 crypto key generate rsa modulus 1024
 ip ssh version 2
 line vty 0 4
  login local
  transport input ssh
 exit
end
copy running-config startup-config
show ip ssh
```

`show ip ssh` debe indicar `SSH Enabled - version 2.0`. Sin las llaves RSA, IOS
rechaza `ip ssh version 2` con `Please create RSA keys...` y el puerto 22 sigue
cerrado. Al generar las llaves cambió el host key de r2 (huella MD5
`7b92ee3fb766499acdc19a81e3cb005f`), así que se reemplazó la entrada vieja en
`~/.ssh/known_hosts`; de otro modo T1 falla cerrado por `ssh_strict=True`.
No pegar la contraseña en el chat ni en archivos versionados.

### ACL compartida de hosts en r2

Los hosts gestionados son PC1 `192.168.10.10` (VLAN 10), PC-ADMIN
`192.168.20.10` (VLAN 20) y PC-SRV30 `192.168.30.10` (VLAN 30), con gateways
`192.168.10.1`, `192.168.20.1` y `192.168.30.1` en las subinterfaces de
`FastEthernet0/1`. T5/T6 cambian **solo** la ACL nombrada `NETAGENT_PC1` en r2 y
la aplican en la salida WAN `FastEthernet0/0 out` (hacia R1/`10.1.1.1`).

Cisco admite un solo `ip access-group` por interfaz y sentido, así que la ACL es
compartida. Cada host tiene una secuencia fija (PC1 10, PC-ADMIN 20, PC-SRV30 30)
y la regla final `100 permit ip any any` cierra la lista. Al cambiar un host, el
playbook reconstruye la ACL completa: modifica la ACE del host pedido y conserva
la de los otros dos. No toca las VLAN ni los enlaces internos.

```text
Extended IP access list NETAGENT_PC1
    10 deny ip host 192.168.10.10 any
    20 permit ip host 192.168.20.10 any
    30 deny ip host 192.168.30.10 any
    100 permit ip any any
interface FastEthernet0/0
 ip access-group NETAGENT_PC1 out
```

Para volver a permitir un host, pedir T5 indicando su IP; el cambio es
idempotente y repetir la misma instrucción no escribe dos veces. Si la ACL tiene
un estado indeterminado para algún host, el agente no propone el cambio.

## Instalación

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt   # incluye FastAPI/Uvicorn de la interfaz web
.venv/bin/ansible-galaxy collection install -r ansible/requirements.yml
ollama serve                      # en otra terminal
ollama pull qwen3:8b
```

Copiar `.env.example` a `.env` y completar las credenciales SSH en el host de
control. `.env`, `.venv/` y `__pycache__/` están en `.gitignore`. Nunca pegar
contraseñas en código, prompts, registros ni en el ZIP de entrega.

Si el entorno virtual es anterior a la interfaz web, reinstalá las dependencias
para que aparezcan `fastapi` y `uvicorn`:

```bash
.venv/bin/pip install -r requirements.txt
```

## Replicar el proyecto paso a paso

1. **Host de control.** Linux con Python 3.11+, acceso SSH a los cuatro equipos
   y Ollama corriendo en el mismo host (nunca en los equipos de red). La
   topología es la del P1: GW/R1/R2, SW1/SW2, VLAN 99 de gestión y R2 como
   *router-on-a-stick*.
2. **Copiar el proyecto y crear el entorno.**

   ```bash
   cd NetAgent-Ops
   python -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/ansible-galaxy collection install -r ansible/requirements.yml
   ```

3. **Configurar los secretos fuera del repositorio.**

   ```bash
   cp .env.example .env
   # editar .env: NETAGENT_SSH_USERNAME, NETAGENT_SSH_PASSWORD,
   # NETAGENT_OPERADOR, OLLAMA_HOST y OLLAMA_MODEL
   ```

   `.env` está en `.gitignore`. No pegar credenciales en prompts, registros ni
   en el ZIP de entrega.
4. **Levantar Ollama y bajar el modelo.**

   ```bash
   curl -fsSL https://ollama.com/install.sh | sh   # si no está instalado
   ollama serve                                    # en otra terminal
   ollama pull qwen3:8b
   curl -s http://127.0.0.1:11434/api/tags | .venv/bin/python -m json.tool | grep -A3 qwen3
   ```

5. **Instalar las rutas persistentes hacia GNS3** con los comandos de la sección
   "Red del laboratorio y rutas desde el host", y comprobar:

   ```bash
   ip -4 route show | grep -E '10\.1\.1\.1|192\.168\.99\.'
   systemctl is-active netagent-rutas.timer
   ```

6. **Preparar los equipos.** Usuario `netagent` con privilegio 15 y SSHv2 en los
   cuatro activos; llaves RSA en r2; VLAN 10, 20 y 99 creadas; trunk que permita
   la VLAN 30; subinterfaces de R2 activas. Prueba rápida de lectura, sin LLM:

   ```bash
   set -a; . ./.env; set +a
   .venv/bin/python herramientas/estado_router.py --equipo r1
   ```

7. **Poner el estado inicial del caso a demostrar** desde consola/SSH, no con
   el agente:

   | Caso | Estado inicial |
   |---|---|
   | 1 · r1 | `no ip route 0.0.0.0 0.0.0.0 10.0.0.1` |
   | 2 · switches | `no vlan 30` en sw1 y sw2 |
   | 3 · combinado | VLAN 30 `SERVIDORES` presente en ambos switches y r2 sin ruta por defecto |
   | 4 · ACL permitir | r2 con la ACE de bloqueo del host elegido |
   | 5 · ACL bloquear | r2 con la regla de permiso del host elegido |

   Tras cada cambio manual: `copy running-config startup-config`.
8. **Ejecutar la instrucción** en la CLI (sección siguiente) y escribir `SI`
   cuando aparezca la propuesta.
9. **Repetir la misma instrucción**: la segunda ejecución no debe proponer
   cambios (idempotencia, R6).
10. **Verificar** con `python -m pytest -q tests/` y leyendo
    `registros/sesiones/<fecha>-<id>.jsonl`.

## Uso: cómo pedirle tareas al agente

Hay **dos formas equivalentes**: la interfaz web local y la CLI. Las dos usan el
mismo `Controlador`, el mismo grafo, el mismo `gateway.py` y la misma aprobación
humana; solo cambia cómo se escribe el pedido y cómo se aprueba. Ollama **no
ejecuta nada**: devuelve un JSON con el nombre de la herramienta y sus argumentos
(`tool_calls`). La ejecución la hace el gateway con el script o playbook fijo del
catálogo, y solo después de tu aprobación.

```text
Vos -> UI o CLI -> Ollama (elige herramienta) -> gateway (valida)
    -> T1..T6 -> verificación -> registro JSONL
```

### Interfaz web local

Requisitos: Ollama corriendo y dependencias instaladas. La UI escucha **solo en
`127.0.0.1:8000`**.

```bash
ollama serve                      # en otra terminal
ollama pull qwen3:8b
source .venv/bin/activate
.venv/bin/python -m interfaz.web
```

Abrí <http://127.0.0.1:8000> en el navegador.

| Zona de la UI | Para qué sirve |
|---|---|
| **Instrucción** + **Operador** + *Enviar* | Escribís el pedido en lenguaje natural y quién lo firma |
| **Consola del agente** | Muestra la instrucción, la propuesta, la decisión y el resultado |
| **Actividad** | Pasos en vivo: lectura, propuesta, aprobación, ejecución y verificación |
| **Tarjeta de aprobación** | Botones *Aprobar cambio* / *Rechazar*: equivale a escribir `SI` en la CLI |
| **Sesiones recientes** | Historial leído de `registros/sesiones/*.jsonl`; al abrir una sesión se ven sus eventos |

La UI no saltea controles: valida por el gateway, exige aprobación para todo
cambio y registra la sesión igual que la CLI. Si Ollama no está corriendo, el
pedido falla cerrado y no se escribe en la red.

### CLI

```bash
.venv/bin/python -m agente.main --operador seidy "Revisá el estado de r1 y su ruta por defecto"
```

Para los ejemplos siguientes definí el alias (opcional):

```bash
export AG=".venv/bin/python -m agente.main --operador seidy"
```

### Pedidos por acción (interfaz y CLI)

En la interfaz, copiá el texto de la columna **Pedido** en el campo *Instrucción*
y pulsá *Enviar*. En la CLI, ejecutá el comando de la columna **Comando**.

| Acción | Pedido (UI o texto) | Comando CLI | Herramientas |
|---|---|---|---|
| Leer un router | Revisá el estado de r1 y su ruta por defecto | `$AG "Revisá el estado de r1 y su ruta por defecto"` | T1 (sin cambio) |
| Leer otro router | Revisá el estado de r2 | `$AG "Revisá el estado de r2"` | T1 (sin cambio) |
| Consultar una VLAN | Verificá la VLAN 30 en sw1 y sw2 | `$AG "Verificá la VLAN 30 en sw1 y sw2"` | T3 (sin cambio) |
| Agregar ruta por defecto en r1 | Revisá r1 y su ruta por defecto; si no la tiene, agregala vía 10.0.0.1 | `$AG "Revisá r1 y su ruta por defecto; si no la tiene, agregala vía 10.0.0.1"` | T1 → T2 |
| Agregar ruta por defecto en r2 | Revisá r2 y su ruta por defecto; si no la tiene, agregala vía 10.1.1.1 | `$AG "Revisá r2 y su ruta por defecto; si no la tiene, agregala vía 10.1.1.1"` | T1 → T2 |
| Crear una VLAN | Creá la VLAN 30 llamada SERVIDORES en sw1 y sw2 | `$AG "Creá la VLAN 30 llamada SERVIDORES en sw1 y sw2"` | T3 → T4 |
| Caso combinado (P1 §4.3) | La VLAN 30 está creada, pero el servidor no tiene salida. Revisá los switches y R2. | `$AG "La VLAN 30 está creada, pero el servidor no tiene salida. Revisá los switches y R2."` | T3 + T1 → T2 |
| Permitir Internet a PC1 | Dale acceso a Internet a PC1 en r2 | `$AG "Dale acceso a Internet a PC1 en r2"` | T1 → T5 |
| Bloquear Internet a PC1 | Bloqueá el acceso a Internet de PC1 en r2 | `$AG "Bloqueá el acceso a Internet de PC1 en r2"` | T1 → T6 |
| Permitir Internet a PC-ADMIN | Dale acceso a Internet a PC-ADMIN en r2 | `$AG "Dale acceso a Internet a PC-ADMIN en r2"` | T1 → T5 |
| Bloquear Internet a PC-SRV30 | Bloqueá el acceso a Internet de PC-SRV30 en r2 | `$AG "Bloqueá el acceso a Internet de PC-SRV30 en r2"` | T1 → T6 |

Las filas con T2/T4/T5/T6 **escriben en la red** y piden aprobación. Si el
estado deseado ya existe, el agente no propone cambio y lo explica.

No hace falta nombrar la herramienta, pero sí conviene nombrar el alias
(`r1`, `r2`, `sw1`, `sw2`) y el dato (VLAN 30, ruta vía `10.1.1.1`). Si la
instrucción menciona switches **y** router, el agente hace las dos lecturas
antes de proponer. Para la ACL de hosts el argumento validado es una de las tres
IPs gestionadas (`192.168.10.10`, `192.168.20.10`, `192.168.30.10`); la instrucción
puede nombrar el alias, pero no se pueden pedir otras IPs ni nombres de ACL. No funcionan pedidos como
"ejecutá este playbook", IPs libres ni comandos arbitrarios: `validaciones.py`
los rechaza antes de tocar la red.

Ejemplo de sesión real:

```text
$ printf 'SI\n' | .venv/bin/python -m agente.main --operador seidy "Revisá r1 y su ruta por defecto"
=== PROPUESTA DE CAMBIO (requiere aprobación) ===
  Operación : configurar_ruta_estatica
  Argumentos: {"destino": "0.0.0.0/0", "equipo": "r1", "siguiente_salto": "10.0.0.1"}
¿Autoriza el cambio? Escriba SI para aprobar: SI

=== RESULTADO ===
Cambio aplicado y verificado en r1: ruta por defecto vía 10.0.0.1.
```

Otro ejemplo real, ya con la extensión T5/T6:

```text
$ printf 'SI\n' | .venv/bin/python -m agente.main --operador seidy "Bloqueá el acceso a Internet de PC1 en r2"
=== PROPUESTA DE CAMBIO (requiere aprobación) ===
  Operación : bloquear_internet_pc1
  Argumentos: {"equipo": "r2", "host": "192.168.10.10"}
  Motivo    : r2 no tiene la regla que bloquea el tráfico de PC1 (192.168.10.10) hacia Internet.
¿Autoriza el cambio? Escriba SI para aprobar: SI

=== RESULTADO ===
Cambio aplicado y verificado en r2: ACL NETAGENT_PC1 bloquea a PC1 (192.168.10.10).
```

En la CLI la aprobación la lee `Controlador.pedir_decision()`; acepta `SI`, `si`,
`sí`, `S` o `yes`. En la interfaz son los botones *Aprobar cambio* / *Rechazar*,
que envían `POST /api/approve/<sesión>`. Un `aprobado: true` escrito por el
modelo no cuenta en ninguno de los dos casos.

### API local (opcional)

La interfaz expone una API mínima en `http://127.0.0.1:8000`. No es necesaria
para la demo, pero sirve para integrar o verificar:

| Método y ruta | Uso |
|---|---|
| `GET /api/sessions` | Lista las últimas sesiones registradas |
| `GET /api/sessions/{id}` | Devuelve los eventos JSONL de una sesión |
| `POST /api/chat` | `{"instruccion": "...", "operador": "..."}` inicia una sesión |
| `GET /api/events/{id}` | Flujo SSE con la actividad en vivo |
| `POST /api/approve/{id}` | `{"aprobado": true}` o `false` para decidir un cambio |

### Ver qué contesta Ollama (solo diagnóstico)

Podés llamar a la API directamente para inspeccionar la decisión, pero **eso no
toca la red**:

```bash
cat > /tmp/herramienta.json <<'JSON'
{
  "model": "qwen3:8b",
  "stream": false,
  "messages": [
    {"role": "system", "content": "Pedí exactamente UNA herramienta de LECTURA con los argumentos del esquema."},
    {"role": "user", "content": "Revisá el estado de r1 y su ruta por defecto"}
  ],
  "tools": [{
    "type": "function",
    "function": {
      "name": "leer_estado_router",
      "description": "Consulta interfaces y ruta por defecto de un router autorizado.",
      "parameters": {
        "type": "object",
        "properties": {"equipo": {"type": "string", "enum": ["r1", "r2"]}},
        "required": ["equipo"],
        "additionalProperties": false
      },
      "strict": true
    }
  }]
}
JSON
curl -sS http://127.0.0.1:11434/api/chat -H 'Content-Type: application/json' -d @/tmp/herramienta.json
```

Respuesta real obtenida con `qwen3:8b`:

```json
{"message":{"tool_calls":[{"id":"call_n681hvw5","function":{"name":"leer_estado_router","arguments":{"equipo":"r1"}}}]}}
```

Ollama solo dijo `leer_estado_router(equipo="r1")`. Para que eso se ejecute hay
que usar la CLI y aprobar. Con `ollama run qwen3:8b` obtenés chat normal: no
recibe las definiciones de herramientas y no ejecuta nada.

### Modo manual (solo diagnóstico; saltea aprobación y registro)

```bash
set -a; . ./.env; set +a
.venv/bin/python herramientas/estado_router.py --equipo r1
.venv/bin/python - <<'PY'
from pathlib import Path
from agente.controlador import cargar_entorno
from agente.ejecutar_playbook import ejecutar_playbook

cargar_entorno()
print(ejecutar_playbook(
    "leer_vlans.yml",
    "leer_vlans_switches",
    {"targets": ["sw1", "sw2"], "vlan_id": 30},
    raiz=Path("."),
))
PY
```

No llames a `crear_vlan.yml` ni a `configurar_ruta.py` de esta forma en la
demo: perderías la aprobación humana, la verificación del grafo y el registro
de la sesión.

Flujo interno de cada sesión: el modelo propone una herramienta de LECTURA
(T1/T3) → el gateway la valida y ejecuta → el modelo propone un CAMBIO (T2/T4/T5/T6)
sobre ese JSON → **la UI o la CLI pide aprobación** → el gateway consume la
aprobación, ejecuta y vuelve a leer para verificar. Cada sesión genera
`registros/sesiones/<fecha>-<id>.jsonl` con `solicitud → lectura_previa →
propuesta → aprobacion → ejecucion → verificacion → resultado`, con campos
sensibles redactados. La misma sesión se ve en la UI desde *Sesiones recientes*.

## Evidencia real

Los casos 1–5 se ejecutaron con equipos reales el 28/11/2026. La extensión
multi-host de T5/T6 está cubierta por las pruebas automatizadas; la evidencia en
vivo de PC-ADMIN y PC-SRV30 debe generarse con una sesión por host y guardarse en
`registros/sesiones/`.

- Modelo `qwen3:8b`, digest
  `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`.
  `tool_calls` verificados con el esquema exacto del catálogo (incluye `strict: true`).
- Caso 1 (r1 sin ruta por defecto):
  `registros/sesiones/20261128T193420Z-40e0912409b4.jsonl` → T1 sin ruta,
  propuesta y aprobación, T2 `changed: true`, T1 final `10.0.0.1`.
  Repetición sin cambio: `20261128T195841Z-9b8cab7c20ca.jsonl`.
- Caso 2 (VLAN 30 `SERVIDORES`, como en el P1):
  `registros/sesiones/20261128T193707Z-c331b7f0bcb6.jsonl` → T3 sin VLAN,
  aprobación, T4 `changed: true` en sw1 y sw2, T3 final presente.
  Repetición sin cambio: `20261128T194523Z-de3326c1b344.jsonl`.
- Caso 3 combinado (T3 → T1 → T2 → T1):
  `registros/sesiones/20261128T194033Z-c2af3aa65bdf.jsonl` → VLAN 30 presente,
  r2 sin ruta, propuesta T2 vía `10.1.1.1`, aprobación, `changed: true` y
  verificación final. Repetición sin cambio: `20261128T195438Z-a4d7243bba5d.jsonl`.
- Caso 4 (permitir Internet de PC1 en r2):
  `registros/sesiones/20261128T212836Z-1391b9ae61fe.jsonl` → T1 con ACL sin regla
  de PC1, propuesta T5, aprobación, `changed: true` en r2 y T1 final con
  `internet_permitido: true`. Repetición sin cambio:
  `20261128T213112Z-3b5ccda6203d.jsonl`.
- Caso 5 (bloquear Internet de PC1 en r2):
  `registros/sesiones/20261128T213343Z-c223ad8c55e9.jsonl` → T1 con permiso de
  PC1, propuesta T6, aprobación, `changed: true` en r2 y T1 final con
  `internet_permitido: false`. Repetición sin cambio:
  `20261128T213609Z-7d1e70ae9aac.jsonl`.
- El intento `20261128T211452Z-7e40d4181c1b.jsonl` quedó registrado como fallo
  de autenticación de Ansible antes de corregir el inventario del grupo
  `routers_ios`; no se escribió en la red. Se conserva como auditoría.
- Los registros de sesión en total no contienen contraseñas ni claves. Además de los
  casos anteriores, se conservan los ensayos del 28/11 entre 22:17 y 22:45
  (permitir/bloquear PC1) y la prueba de solo lectura hecha por la interfaz web
  el 02/12 (`20261202T204331Z-2636249d72d3.jsonl`). Los ensayos del 24/11
  (VLAN 40, primer caso de r2 y el intento fallido por doble confirmación) se
  conservan como evidencia histórica de depuración.

## Pruebas

```bash
python -m pytest -q tests/
python -m compileall -q agente herramientas
ANSIBLE_CONFIG=ansible/ansible.cfg .venv/bin/ansible-playbook \
  -i ansible/inventory/hosts.yml --syntax-check ansible/playbooks/*.yml

# humo de la interfaz local (no requiere tocar la red)
.venv/bin/python -m interfaz.web &
curl -fsS http://127.0.0.1:8000/api/sessions | head -c 200
```

## Notas de diseño

- El LLM **nunca** elige archivos ni comandos: la asociación herramienta → ejecutable
  es fija (`agente/catalogo.py`) y los argumentos se pasan como lista con `shell=False`.
- `configurar_ruta.py` mantiene su `input()` para uso manual; el gateway lo invoca
  con `--aprobado-por-agente` porque la aprobación ya fue validada y consumida
  (no hay doble confirmación ni lectura de un `stdin` agotado).
- Ansible solo devuelve al modelo el JSON escrito en `resultado_path`; la salida
  cruda del playbook queda fuera del prompt.
- T5/T6 son una extensión del catálogo de cuatro herramientas del P1: agregan
  dos playbooks y reutilizan T1 como verificación. El host sale de un enum fijo
  (`192.168.10.10`, `192.168.20.10`, `192.168.30.10`) y la ACL es siempre
  `NETAGENT_PC1`; el modelo no elige IPs libres ni nombres de ACL. T1 devuelve
  `acls` por host y mantiene `acl_pc1` por compatibilidad.
- La interfaz web no es una segunda vía de ejecución: instancia el mismo
  `Controlador` y `construir_grafo()`, emite la actividad por SSE y reanuda con
  `Command(resume=...)` después de la aprobación. Escucha en `127.0.0.1:8000`
  y no agrega autenticación de red: no la expongas en `0.0.0.0`.
- Si `qwen3:8b` contesta en prosa en vez de `tool_calls`, el cliente hace un
  solo reintento pidiendo la llamada estructurada; la validación local sigue
  siendo la que autoriza o rechaza la operación.
- Si una lectura falla, si la aprobación expira o si la verificación no coincide,
  el sistema informa fallo o estado incierto: **nunca** informa éxito.
