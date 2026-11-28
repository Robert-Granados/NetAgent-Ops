# Informe de implementación · NetAgent-Ops · Proyecto 2 · Grupo 5

## 1. Resumen

Se puso en funcionamiento el agente diseñado en el Proyecto 1 sobre un host Linux
de control (Garuda), fuera de los equipos de red. El sistema interpreta
instrucciones en español con `qwen3:8b` servido por Ollama, elige herramientas
mediante *function calling* y solo actúa sobre la red a través de un catálogo
cerrado de seis herramientas (T1–T6), con validación local, aprobación humana y
verificación posterior. T1–T4 son las del P1; T5/T6 son una extensión para
permitir o bloquear el acceso a Internet de PC1 mediante una ACL en r2.

Se reensayaron los tres casos del P1 con equipos reales (r1, r2, sw1, sw2) el
28/11/2026, incluido el caso combinado del §4.3 (T3 → T1 → T2 → T1), y se
añadieron T1 → T5 → T1 y T1 → T6 → T1. Cada caso se repitió para comprobar
idempotencia. Los 22 registros de sesión están en `registros/sesiones/` y
ninguno contiene credenciales.

## 2. Arquitectura implementada

| Requisito | Implementación |
|---|---|
| R1 · agente funcional | CLI `python -m agente.main`; LangGraph con `interrupt()` y reanudación por `thread_id`; `POST /api/chat` a Ollama con `tools` y `stream: false` |
| R2 · catálogo cerrado | `agente/catalogo.py`: T1–T6 con nombre, descripción para el LLM, JSON Schema estricto, tipo lectura/cambio y ejecutable fijo |
| R3 · acceso solo por catálogo | `agente/validaciones.py` y `agente/gateway.py`; el modelo nunca elige archivos ni comandos; `subprocess.run(..., shell=False)` con argv como lista |
| R4 · SSH real | T1/T2 con Netmiko (`cisco_ios`, `ssh_strict`); T3–T6 con Ansible `network_cli` sobre SSH |
| R5 · confirmación y verificación | `input()` de la CLI + aprobación de un solo uso ligada a operación, argumentos, operador y `solicitud_id` (TTL 5 min); la vuelve a leer con T1 o T3, y T5/T6 se verifican con el campo `acl_pc1` de T1 |
| R6 · consulta previa e idempotencia | El gateway exige preestado válido; rutas idénticas, VLAN existentes y ACL ya en el estado deseado devuelven `changed: false` o no proponen cambio |
| R7 · registro por sesión | Un JSONL por sesión con `solicitud → lectura_previa → propuesta → aprobacion → ejecucion → verificacion → resultado`, marcas de tiempo, `solicitud_id`, operador y duración |
| R8 · secretos fuera de código/prompt | Credenciales en `.env` (ignoreado por Git) o Vault cifrado opcional; redacción antes de escribir registros; claves de host verificadas |

Componentes principales: `agente/grafo.py` (orquestación, incluido el nodo de
lectura complementaria para el caso combinado), `agente/gateway.py` (única puerta
de ejecución), `agente/ejecutar_playbook.py` (adaptador T3–T6),
`herramientas/estado_router.py` y `herramientas/configurar_ruta.py`, y los
playbooks `leer_vlans.yml`, `crear_vlan.yml`, `permitir_internet_pc1.yml` y
`bloquear_internet_pc1.yml`.

## 3. Catálogo final de herramientas

| ID | Nombre | Tipo | Parámetros | Ejecutable | Salida |
|---|---|---|---|---|---|
| T1 | `leer_estado_router` | Lectura | `equipo` ∈ {r1, r2} | `herramientas/estado_router.py` | interfaces + `ruta_por_defecto` |
| T2 | `configurar_ruta_estatica` | Cambio | `equipo`, `destino` = `0.0.0.0/0`, `siguiente_salto` ∈ {10.0.0.1, 10.1.1.1} | `herramientas/configurar_ruta.py` | `changed`, `verificada` |
| T3 | `leer_vlans_switches` | Lectura | `targets` ⊆ {sw1, sw2}, `vlan_id` 1–4094 | `ansible/playbooks/leer_vlans.yml` | `results` por switch con `existe`/`nombre` |
| T4 | `crear_vlan_switches` | Cambio | `targets`, `vlan_id` 2–4094, `vlan_name` `^[A-Z][A-Z0-9_-]{0,31}$` | `ansible/playbooks/crear_vlan.yml` | `results` por switch con `changed`/`verificada` |
| T5 | `permitir_internet_pc1` | Cambio | `equipo` = `r2`, `host` = `192.168.10.10` | `ansible/playbooks/permitir_internet_pc1.yml` | `changed`, `verificada`, ACL `NETAGENT_PC1` |
| T6 | `bloquear_internet_pc1` | Cambio | `equipo` = `r2`, `host` = `192.168.10.10` | `ansible/playbooks/bloquear_internet_pc1.yml` | `changed`, `verificada`, ACL `NETAGENT_PC1` |

Los pares router/siguiente salto están fijados en `RUTAS_AUTORIZADAS`
(r1 → 10.0.0.1, r2 → 10.1.1.1), con validación de la red conectada y de las
interfaces `up/up` antes de escribir. Ansible solo devuelve al modelo el JSON
normalizado escrito en `resultado_path`; la salida cruda del playbook queda fuera
del prompt. T5/T6 comparten el esquema: el router, el host y el nombre de la ACL
son constantes del catálogo (`r2`, `192.168.10.10`, `NETAGENT_PC1`), así que el
modelo solo decide entre permitir y bloquear. La ACL se aplica en
`FastEthernet0/0 out` (hacia R1); la regla `permit ip any any` garantiza que
bloquear a PC1 no afecte a las otras VLAN.

## 4. Instalación y ejecución

```bash
python -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
.venv/bin/ansible-galaxy collection install -r ansible/requirements.yml
ollama serve                      # otra terminal
ollama pull qwen3:8b
cp .env.example .env              # completar credenciales SSH fuera del repo
python -m agente.main --operador seidy "Revisá r1 y su ruta por defecto"
python -m agente.main --operador seidy "Creá la VLAN 30 llamada SERVIDORES en sw1 y sw2"
python -m agente.main --operador seidy "La VLAN 30 está creada, pero el servidor no tiene salida. Revisá los switches y R2."
python -m agente.main --operador seidy "Dale acceso a Internet a PC1 en r2"
python -m agente.main --operador seidy "Bloqueá el acceso a Internet de PC1 en r2"
```

Las rutas hacia la topología se instalan con `herramientas/rutas_laboratorio.sh`
y se reaplican con `configuracion/netagent-rutas.timer` (cada 60 s y en cada
arranque) mediante `ip route replace`. El gateway DHCP de `virbr0` se descubre
automáticamente.

## 5. Topología y conectividad

| Alias | Gestión SSH | Estado |
|---|---|---|
| r1 | 10.1.1.1 | OK (`netagent`) |
| r2 | 192.168.99.1 | OK (`netagent`, SSHv2 tras generar llaves RSA) |
| sw1 | 192.168.99.11 | OK (`netagent`) |
| sw2 | 192.168.99.12 | OK (`netagent`) |

Desde el host de control: `10.1.1.1/32` y `192.168.99.0/24` vía
`192.168.122.253` dev `virbr0`; temporizador `active`/`enabled`. r2 cambió su
host key al generar las llaves y se actualizó `~/.ssh/known_hosts` (huella MD5
`7b92ee3fb766499acdc19a81e3cb005f`). Sin eso, T1 fallaba cerrado por
`ssh_strict=True`. PC1 es `192.168.10.10/24` en la VLAN 10; gateway
`192.168.10.1` en `FastEthernet0/1.10`. La interfaz WAN de r2 es
`FastEthernet0/0` (`10.1.1.2/30`), donde se aplica la ACL en dirección `out`.

## 6. Evidencia de los casos de uso

Todos los fragmentos proceden de `registros/sesiones/`; se omiten campos no
pertinentes. El digest del modelo fue
`500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`.

### Caso 1 · r1 sin ruta por defecto

`registros/sesiones/20261128T193420Z-40e0912409b4.jsonl`

```text
solicitud       herramienta=leer_estado_router argumentos={"equipo":"r1"}
lectura_previa  ok=true ruta_por_defecto=null
propuesta       configurar_ruta_estatica {"destino":"0.0.0.0/0","equipo":"r1","siguiente_salto":"10.0.0.1"}
aprobacion      aprobado=true
ejecucion       changed=true verificada=true
verificacion    leer_estado_router ruta_por_defecto="10.0.0.1"
resultado       "Cambio aplicado y verificado en r1: ruta por defecto vía 10.0.0.1."
```

Repetición: `20261128T195841Z-9b8cab7c20ca.jsonl` → la ruta ya existía y no se
propuso cambio.

### Caso 2 · crear VLAN 30 SERVIDORES en sw1 y sw2

`registros/sesiones/20261128T193707Z-c331b7f0bcb6.jsonl`

```text
solicitud       herramienta=leer_vlans_switches argumentos={"targets":["sw1","sw2"],"vlan_id":30}
lectura_previa  sw1={existe:false,nombre:null} sw2={existe:false,nombre:null}
propuesta       crear_vlan_switches {"targets":["sw1","sw2"],"vlan_id":30,"vlan_name":"SERVIDORES"}
aprobacion      aprobado=true
ejecucion       sw1={changed:true,verificada:true} sw2={changed:true,verificada:true}
verificacion    sw1={existe:true,nombre:"SERVIDORES"} sw2={existe:true,nombre:"SERVIDORES"}
resultado       "Cambio aplicado y verificado en sw1, sw2: VLAN 30 (SERVIDORES)."
```

Repetición: `20261128T194523Z-de3326c1b344.jsonl` → la VLAN ya estaba en ambos
switches y no se propuso cambio.

### Caso 3 · diagnóstico combinado: VLAN creada sin salida

`registros/sesiones/20261128T194033Z-c2af3aa65bdf.jsonl`

```text
solicitud       "La VLAN 30 está creada, pero el servidor no tiene salida. Revisá los switches y R2."
lectura_previa  leer_vlans_switches → sw1={existe:true,nombre:"SERVIDORES"} sw2={existe:true,nombre:"SERVIDORES"}
solicitud       leer_estado_router argumentos={"equipo":"r2"}
lectura_previa  r2 ok=true ruta_por_defecto=null
propuesta       configurar_ruta_estatica {"destino":"0.0.0.0/0","equipo":"r2","siguiente_salto":"10.1.1.1"}
                motivo="Lectura de switches completada; el router no tiene ruta por defecto."
aprobacion      aprobado=true
ejecucion       changed=true verificada=true
verificacion    leer_estado_router ruta_por_defecto="10.1.1.1"
resultado       "Cambio aplicado y verificado en r2: ruta por defecto vía 10.1.1.1.
                 Comprobación previa: VLAN 30 (SERVIDORES) presente en sw1, sw2."
```

Repetición: `20261128T195438Z-a4d7243bba5d.jsonl` → VLAN y ruta ya correctas,
sin cambio.

### Caso 4 · permitir Internet de PC1 en r2 (T5)

`registros/sesiones/20261128T212836Z-1391b9ae61fe.jsonl`

```text
solicitud       herramienta=leer_estado_router argumentos={"equipo":"r2"}
lectura_previa  acl_pc1={nombre:"NETAGENT_PC1",ace:null,aplicada:false,internet_permitido:null}
propuesta       permitir_internet_pc1 {"equipo":"r2","host":"192.168.10.10"}
aprobacion      aprobado=true
ejecucion       changed=true verificada=true
verificacion    leer_estado_router acl_pc1.internet_permitido=true
resultado       "Cambio aplicado y verificado en r2: ACL NETAGENT_PC1 permite a PC1 (192.168.10.10)."
```

Repetición: `20261128T213112Z-3b5ccda6203d.jsonl` → la regla ya estaba aplicada
y no se propuso cambio.

### Caso 5 · bloquear Internet de PC1 en r2 (T6)

`registros/sesiones/20261128T213343Z-c223ad8c55e9.jsonl`

```text
solicitud       herramienta=leer_estado_router argumentos={"equipo":"r2"}
lectura_previa  acl_pc1={nombre:"NETAGENT_PC1",ace:"permit",aplicada:true,internet_permitido:true}
propuesta       bloquear_internet_pc1 {"equipo":"r2","host":"192.168.10.10"}
aprobacion      aprobado=true
ejecucion       changed=true verificada=true
verificacion    leer_estado_router acl_pc1.internet_permitido=false
resultado       "Cambio aplicado y verificado en r2: ACL NETAGENT_PC1 bloquea a PC1 (192.168.10.10)."
```

Repetición: `20261128T213609Z-7d1e70ae9aac.jsonl` → estado deseado ya aplicado,
sin cambio. Configuración final comprobada en r2:

```text
Extended IP access list NETAGENT_PC1
    10 deny ip host 192.168.10.10 any
    20 permit ip any any
interface FastEthernet0/0
 ip access-group NETAGENT_PC1 out
```

### Fallos conservados como auditoría

- `20261124T190704Z-3d9de3f73e84.jsonl`: doble confirmación (la CLI de T2 volvía
  a pedir `SI`); se corrigió con `--aprobado-por-agente`.
- `20261128T194911Z-e94e83ffe449.jsonl`: tiempo de espera del modelo en la
  evaluación; la reintención inmediata terminó sin cambios y se registró en
  `20261128T195438Z-a4d7243bba5d.jsonl`. No se escribió en la red.
- `20261128T211452Z-7e40d4181c1b.jsonl`: T6 propuesto y aprobado, pero Ansible
  falló por autenticación en `routers_ios` antes de escribir; se corrigió el
  inventario para usar las mismas variables de entorno que el grupo de switches.
  El reintento exitoso está en `20261128T213343Z-c223ad8c55e9.jsonl`.
- `20261128T212218Z-bd30770d31f0.jsonl`: el modelo respondió en prosa en vez de
  `tool_calls`; se agregó un único reintento estructurado en `agente/llm.py`.

## 7. Desviaciones justificadas respecto del P1

- **Rutas relativas.** El P1 proponía `/opt/netagent/...`; la implementación usa
  rutas relativas al repositorio para que el agente arranque sin instalación
  privilegiada. Las asociaciones herramienta → ejecutable siguen siendo fijas.
- **Alcance de T2.** `destino` se limita a `0.0.0.0/0` y el siguiente salto a un
  par cerrado por router, según la guía del laboratorio (§5.1). Cubre los tres
  casos del P1 y evita rutas arbitrarias generadas por el modelo.
- **Secretos.** El P1 sugería Ansible Vault cifrado; se usa `.env` en el host de
  control con Vault opcional. R8 admite variables de entorno, y el inventario
  cifra opcionalmente con `vault_usuario`/`vault_password`. No hay secretos en
  el repositorio ni en los entregables. `ansible/group_vars/all/vault.yml` se
  entrega vacío como plantilla: el laboratorio usa `.env`, sin cifrar.
- **Extensión T5/T6.** El P2 exige al menos cuatro herramientas y dos playbooks;
  se mantienen T1–T4 intactos y se agregan dos cambios de ACL como extensión,
  con verificación reutilizando T1 y campo opcional `acl_pc1`. No hay un
  playbook de lectura nuevo.
- **Lectura complementaria.** Para cumplir el caso §4.3 se agregó el nodo
  `interpretar_segunda`: el modelo pide T3 y T1 en una misma sesión antes de
  proponer T2, y la propuesta correlaciona ambas lecturas.
- **Entorno.** El host es Garuda con GNS3 sobre `virbr0`, no el Ubuntu
  `192.168.99.10` del P1; por eso las rutas persistentes se resuelven por DHCP
  y se reaplican con un temporizador systemd.
- **Ensayo histórico.** El 24/11 se usó VLAN 40 `ALMACENAMIENTO` para probar T4;
  el reensayo final usa la VLAN 30 `SERVIDORES` definida en el P1.

## 8. Seguridad y verificación

- Argumentos como lista, `shell=False`, alias y rangos validados antes de ejecutar;
  las lecturas fallidas y las aprobaciones vencidas detienen el flujo.
- Si la verificación posterior no coincide, se informa estado incierto y nunca
  éxito. No hay reintentos automáticos de escritura.
- Los 22 registros fueron inspeccionados: no aparecen contraseñas, claves ni
  tokens. `.env`, `.venv/` y PDFs de insumos quedan fuera del ZIP.
- Verificación automatizada: **37 pruebas** (`pytest`), `compileall` OK y
  `ansible-playbook --syntax-check` OK para los cuatro playbooks.

## 9. Conclusión

Los requisitos R1–R8 están cubiertos y los tres casos del P1 funcionan con
equipos reales, incluida la secuencia combinada del caso 3. La extensión T5/T6
también fue ensayada en r2 y deja el acceso de PC1 bloqueado de forma
idempotente y verificada. El informe, el código, los registros y el ZIP de
entrega (`P2_Final_Grupo5.zip`) conforman la entrega final.
