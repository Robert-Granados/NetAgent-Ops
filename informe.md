# Informe de implementación · NetAgent-Ops · Proyecto 2 · Grupo 5

**ITIEL-13 Redes Programables · UTN Sede San Carlos**
Seidy Oporta Rodríguez · Robert Granados Pérez · Tiffany Alfaro Valverde
Entrega final · III Cuatrimestre 2026 · 8 de diciembre de 2026

## 1. Resumen y alcance verificado

NetAgent-Ops pone en funcionamiento el agente diseñado en el Proyecto 1 (P1). Corre en
un host Linux de control, separado de los equipos de red. El operador escribe un pedido
en español; Ollama interpreta el pedido y devuelve una llamada estructurada a una
herramienta del catálogo. Una capa local (el *gateway*) valida la llamada, pide
aprobación humana cuando hay un cambio, ejecuta un script o playbook fijo y vuelve a
leer el equipo para verificar. Cada paso queda en un archivo de registro JSONL.

**Alcance del P1 comprobado.** Las cuatro herramientas del P1 (T1–T4) están
implementadas y funcionan sobre r1, r2, sw1 y sw2. Los tres casos de uso del P1 se
ejecutaron con equipos reales y se repitieron para comprobar idempotencia:

| Caso P1 | Estado | Registro principal |
|---|---|---|
| 4.1 · ruta por defecto en r1 | Ejecutado y verificado | `20261128T193420Z-40e0912409b4.jsonl` |
| 4.2 · VLAN 30 SERVIDORES | Ejecutado y verificado en ambos switches | `20261128T193707Z-c331b7f0bcb6.jsonl` |
| 4.3 · diagnóstico combinado T3 → T1 → T2 → T1 | Ejecutado y verificado | `20261128T194033Z-c2af3aa65bdf.jsonl` |

La topología, el direccionamiento y el principio de «el LLM no ejecuta nada» se
mantienen. El catálogo se amplió a T5 y T6 para permitir o bloquear el acceso a Internet
de los hosts gestionados; es una extensión justificada en la sección 2.2, no un
reemplazo del catálogo original.

**Estado de la verificación.** Las 47 pruebas automatizadas pasan (`pytest -q tests/`),
la compilación de los módulos no reporta errores y los registros de sesión usados como
evidencia no contienen contraseñas ni claves. La evidencia en vivo cubre los tres casos
del P1 (28/11/2026) y las operaciones de ACL con PC1, PC-ADMIN y PC-SRV30 (28/11 y
7–8/12/2026).

## 2. Arquitectura implementada y diferencias con el P1

### 2.1. Cómo funciona una instrucción

El recorrido es siempre el mismo, tanto en la terminal (CLI) como en la interfaz web
local:

| Paso | Qué ocurre | Dónde está implementado |
|---|---|---|
| 1. Pedido | El operador escribe la instrucción en español y su nombre de operador. | CLI (`agente/main.py`) o web (`interfaz/web.py`) |
| 2. Decisión | Ollama recibe la instrucción y las definiciones de herramientas; devuelve `tool_calls` con nombre y argumentos. No ejecuta nada. | `agente/llm.py` |
| 3. Control | LangGraph ordena lectura → propuesta → aprobación → cambio → verificación. La pausa usa `interrupt()` y un `thread_id`. | `agente/grafo.py` |
| 4. Validación y puerta única | El gateway valida nombre, esquema, rangos, rol y preestado; para un cambio consume una aprobación de un solo uso (5 min). | `agente/gateway.py`, `validaciones.py`, `aprobaciones.py` |
| 5. Ejecución fija | La herramienta se asocia siempre al mismo script o playbook. Los argumentos van como lista y con `shell=False`. | `catalogo.py` + scripts/playbooks |
| 6. Verificación y registro | Se vuelve a leer con T1 o T3 y se escribe un JSONL con solicitud, lectura, propuesta, aprobación, ejecución, verificación y resultado. | `agente/controlador.py`, `registros/sesiones/` |

La arquitectura de cinco capas del P1 se conserva: interfaz, agente de IA,
catálogo/gateway, ejecución y activos de red. Las credenciales viven en `.env` (fuera de
Git) o, opcionalmente, en un Vault; nunca se envían al modelo ni al registro. Un error de
lectura, una aprobación vencida o una verificación que no coincide detienen el flujo: el
sistema informa fallo o estado incierto y nunca declara éxito.

### 2.2. Diferencias con el P1 y su justificación

| Tema | P1 | Implementación P2 | Justificación |
|---|---|---|---|
| Herramientas | Catálogo cerrado de 4 (T1–T4). | T1–T4 sin cambios + T5/T6 para permitir/bloquear Internet a PC1, PC-ADMIN y PC-SRV30. | Extensión pedida en la guía de trabajo: demuestra el mismo ciclo sobre control de acceso. Mantiene el catálogo cerrado, reutiliza T1 para verificar y no altera las cuatro herramientas del P1. |
| Alcance de T2 | Cualquier red IPv4/prefijo y salto en una red conectada. | Solo destino `0.0.0.0/0` y pares fijos r1→10.0.0.1, r2→10.1.1.1. | Cubre los casos 4.1 y 4.3 del P1 y evita que el modelo inyecte rutas arbitrarias. Es una reducción de alcance deliberada y documentada en el catálogo. |
| Secretos | Ansible Vault cifrado como mecanismo principal. | `.env` protegido y fuera de Git; Vault disponible como opción. | R8 admite variables de entorno. No hay credenciales en código, prompt, registros ni ZIP; el Vault se entrega como plantilla vacía. |
| Host de control | Ubuntu 22.04 en 192.168.99.10. | Distribucion Linux de cada integrante; rutas a la topología por `virbr0` y temporizador systemd. | No se contó con la VM Ubuntu separada. El agente sigue fuera de los equipos de red; la IP del gateway DHCP se descubre y las rutas se reaplican solas. |
| Switches | Cisco IOSvL2, puertos Gi0/x. | IOU, puertos Ethernet0/x. | Es la imagen disponible en el laboratorio. VLAN, trunks y direccionamiento son los del P1; solo cambia el nombre de los puertos. |
| Interfaz | CLI o chat web. | CLI + interfaz web local en `127.0.0.1:8000`. | El P1 ya preveía una interfaz web. La web usa el mismo Controlador, grafo y gateway; no es una segunda vía de ejecución. |
| Modelo | Qwen3 8B, con 4B como alternativa. | `qwen3:8b` principal; `qwen3:4b` en sesiones posteriores con menos recursos. | El P1 preveía el fallback. Si el modelo responde en prosa, hay un reintento estructurado y la validación local sigue siendo la que autoriza. |
| VLAN 30 | El agente crea la VLAN, no asigna puertos de acceso. | Igual: T4 solo crea ID y nombre; los puertos y trunks se preparan aparte. | Se respeta el límite del P1 para no ampliar el catálogo a configuración de puertos. |

## 3. Catálogo final de herramientas

Todas las herramientas tienen nombre público, descripción para el modelo, JSON Schema
estricto (`additionalProperties: false`), tipo lectura o cambio y un ejecutable fijo.
Solo las de cambio piden aprobación. Las salidas son un único objeto JSON normalizado.

| ID | Nombre | Tipo | Parámetros validados | Ejecuta | Verifica |
|---|---|---|---|---|---|
| T1 | `leer_estado_router` | Lectura | `equipo` ∈ {r1, r2} | `herramientas/estado_router.py` | — |
| T2 | `configurar_ruta_estatica` | Cambio | `equipo`, `destino` = 0.0.0.0/0, `siguiente_salto` según el par del router | `herramientas/configurar_ruta.py` | T1 |
| T3 | `leer_vlans_switches` | Lectura | `targets` ⊆ {sw1, sw2} (1–8), `vlan_id` 1–4094 | `ansible/playbooks/leer_vlans.yml` | — |
| T4 | `crear_vlan_switches` | Cambio | `targets`, `vlan_id` 2–4094 (sin 1002–1005 ni 99), `vlan_name` `^[A-Z][A-Z0-9_-]{0,31}$` | `ansible/playbooks/crear_vlan.yml` | T3 |
| T5 | `permitir_internet_pc1` | Cambio | `equipo` = r2, `host` ∈ {192.168.10.10, 192.168.20.10, 192.168.30.10} | `ansible/playbooks/permitir_internet_pc1.yml` | T1 |
| T6 | `bloquear_internet_pc1` | Cambio | Igual que T5 | `ansible/playbooks/bloquear_internet_pc1.yml` | T1 |

Reglas que hacen pequeño y seguro el catálogo:

- **Listas cerradas.** El modelo elige entre alias y valores enumerados; no puede pedir
  IPs libres, nombres de ACL ni comandos. **T2** exige que las interfaces relevantes
  estén up/up y que no exista una ruta por defecto distinta. **T4** exige que la VLAN no
  exista con otro nombre y guarda la configuración. **T5/T6** solo tocan la ACL
  compartida `NETAGENT_PC1` en r2: secuencias 10 (PC1), 20 (PC-ADMIN), 30 (PC-SRV30) y
  100 `permit ip any any`; al cambiar un host se conservan las reglas de los otros dos.
  La ACL se aplica en `FastEthernet0/0 out`.
- **Salida controlada.** Ansible solo devuelve al modelo el JSON escrito en
  `resultado_path`; la salida cruda del playbook no entra al prompt. Los scripts Python
  emiten un único JSON por stdout y los mensajes de depuración van a stderr.

## 4. Instalación y ejecución

### 4.1. Requisitos

Host Linux (probado en Garuda) con Python 3.11 o superior. Topología del P1 en GNS3: GW,
r1, r2, sw1 y sw2, con VLAN 10, 20 y 99 creadas, trunks que permitan la 30 y
subinterfaces de r2 activas. Usuario `netagent` con privilegio 15 y SSHv2 en los cuatro
equipos; en r2 hay que generar las llaves RSA y actualizar `known_hosts` (sin eso T1
falla cerrado). Ollama en el mismo host de control. Para `qwen3:8b` se recomiendan 16 GB
de RAM disponibles.

### 4.2. Instalación

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
ansible-galaxy collection install -r ansible/requirements.yml
ollama serve                         # en otra terminal
ollama pull qwen3:8b
cp .env.example .env                 # editar usuario/contraseña SSH, operador y modelo
```

Las credenciales se completan solo en `.env`; ese archivo está en `.gitignore`.

Las rutas hacia los equipos de GNS3 se instalan una vez y se reaplican solas cada minuto
y en cada arranque. El script descubre el gateway de `virbr0` por DHCP y usa
`ip route replace`, así que no se rompe si cambia la IP del gateway:

```bash
sudo install -m 0755 herramientas/rutas_laboratorio.sh /usr/local/bin/netagent-rutas.sh
sudo install -m 0644 configuracion/netagent-rutas.service configuracion/netagent-rutas.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now netagent-rutas.timer
/usr/local/bin/netagent-rutas.sh --check      # comprobación sin root
```

### 4.3. Ejecución

Antes de cada caso se deja el estado inicial desde la consola del equipo, no con el
agente: caso 1, r1 sin `ip route 0.0.0.0 0.0.0.0 10.0.0.1`; caso 2, VLAN 30 ausente en
ambos switches; caso 3, VLAN 30 presente y r2 sin ruta por defecto; casos 4 y 5, la ACL
del host en el estado contrario al pedido. Después se ejecuta la instrucción y se aprueba
con `SI` (CLI) o con el botón **Aprobar cambio** (web).

```bash
.venv/bin/python -m agente.main --operador seidy "Revisá r1 y su ruta por defecto; si no la tiene, agregala vía 10.0.0.1"

# Interfaz web local (opcional, mismas reglas y mismo registro)
.venv/bin/python -m interfaz.web        # abrir http://127.0.0.1:8000
```

La aprobación de la web equivale a escribir `SI`; un campo `aprobado` generado por el
modelo no cuenta. Para comprobar el estado del proyecto:

```bash
.venv/bin/python -m pytest -q tests/                                  # 47 pruebas
.venv/bin/python -m compileall -q agente herramientas interfaz
```

Los registros quedan en `registros/sesiones/<fecha>-<id>.jsonl`.

## 5. Evidencia de los casos de uso

Cada caso incluye un fragmento abreviado del registro real (se omiten marcas de tiempo,
interfaces no relevantes y campos repetidos) y una captura representativa de la salida del
agente. El archivo completo de cada sesión está en `registros/sesiones/`. Las sesiones del
28/11 usaron `qwen3:8b`; las del 7–8/12 usaron `qwen3:8b` y `qwen3:4b`.

### Caso 1 · r1 sin ruta por defecto

```text
archivo: 20261128T193420Z-40e0912409b4.jsonl
solicitud      leer_estado_router {"equipo":"r1"}
lectura_previa ok=true, ruta_por_defecto=null
propuesta      configurar_ruta_estatica {"equipo":"r1","destino":"0.0.0.0/0","siguiente_salto":"10.0.0.1"}
aprobacion     aprobado=true
ejecucion      ok=true, changed=true, verificada=true
verificacion   ruta_por_defecto="10.0.0.1"
resultado      "Cambio aplicado y verificado en r1: ruta por defecto vía 10.0.0.1."
```

![Caso 1 · captura de la salida real](evidencia/caso1_evi1.png)

*Caso 1 · captura de la salida real.*

Repetición: `20261128T195841Z-9b8cab7c20ca.jsonl` → la lectura ya devuelve `10.0.0.1` y
no se propone cambio.

### Caso 2 · VLAN 30 SERVIDORES en sw1 y sw2

```text
archivo: 20261128T193707Z-c331b7f0bcb6.jsonl
solicitud      leer_vlans_switches {"targets":["sw1","sw2"],"vlan_id":30}
lectura_previa sw1: existe=false · sw2: existe=false
propuesta      crear_vlan_switches {"targets":["sw1","sw2"],"vlan_id":30,"vlan_name":"SERVIDORES"}
aprobacion     aprobado=true
ejecucion      sw1 changed=true verificada=true · sw2 changed=true verificada=true
verificacion   sw1 y sw2 existe=true nombre="SERVIDORES"
resultado      "Cambio aplicado y verificado en sw1, sw2: VLAN 30 (SERVIDORES)."
```

![Caso 2 · captura de la salida real](evidencia/caso2_evi1.png)

*Caso 2 · captura de la salida real.*

Repetición: `20261128T194523Z-de3326c1b344.jsonl` → la VLAN ya existe en ambos switches;
sin propuesta.

### Caso 3 · VLAN creada pero sin salida (T3 → T1 → T2 → T1)

```text
archivo: 20261128T194033Z-c2af3aa65bdf.jsonl
solicitud      leer_vlans_switches {"targets":["sw1","sw2"],"vlan_id":30}
lectura_previa sw1 y sw2 existe=true nombre="SERVIDORES"
solicitud      leer_estado_router {"equipo":"r2"}
lectura_previa r2 ok=true, ruta_por_defecto=null
propuesta      configurar_ruta_estatica {"equipo":"r2","destino":"0.0.0.0/0","siguiente_salto":"10.1.1.1"}
aprobacion     aprobado=true · verificacion ruta_por_defecto="10.1.1.1"
resultado      "Cambio aplicado y verificado en r2: ruta por defecto vía 10.1.1.1."
```

![Caso 3 · captura de la salida real](evidencia/caso3_evi1.png)

*Caso 3 · captura de la salida real.*

Repetición: `20261128T195438Z-a4d7243bba5d.jsonl` → VLAN y ruta ya correctas; no se
propone cambio.

### Caso 4 · permitir Internet a un host (T5)

```text
archivo: 20261128T212836Z-1391b9ae61fe.jsonl · PC1
lectura_previa acl NETAGENT_PC1: ace="deny", internet_permitido=false
propuesta      permitir_internet_pc1 {"equipo":"r2","host":"192.168.10.10"}
aprobacion     aprobado=true
ejecucion      ok=true, changed=true, verificada=true
verificacion   acl NETAGENT_PC1: ace="permit", internet_permitido=true
resultado      "Cambio aplicado y verificado en r2: ACL NETAGENT_PC1 permite a PC1."
```

![Caso 4 · captura de la salida real](evidencia/caso4_evi1.png)

*Caso 4 · captura de la salida real.*

La regla de PC1 se verificó con T1; la repetición `20261128T213112Z-3b5ccda6203d.jsonl`
no propuso cambios.

La versión multi-host se probó en vivo con bloqueos: PC-ADMIN
(`20261208T065807Z-e0fb57927741.jsonl`) y PC-SRV30
(`20261208T070254Z-afda106272b4.jsonl`). La verificación final de esta última muestra las
tres ACE conviviendo: PC1 `internet_permitido=true`, PC-ADMIN `=false` y PC-SRV30
`=false`. El permiso en vivo se demostró con PC1; la validación de los tres destinos está
cubierta por las pruebas del catálogo.

### Caso 5 · bloquear Internet a un host (T6)

```text
archivo: 20261128T213343Z-c223ad8c55e9.jsonl · PC1
lectura_previa acl NETAGENT_PC1: ace="permit", internet_permitido=true
propuesta      bloquear_internet_pc1 {"equipo":"r2","host":"192.168.10.10"}
aprobacion     aprobado=true
ejecucion      ok=true, changed=true, verificada=true
verificacion   acl NETAGENT_PC1: ace="deny", internet_permitido=false
resultado      "Cambio aplicado y verificado en r2: ACL NETAGENT_PC1 bloquea a PC1."
```

![Caso 5 · captura de la salida real](evidencia/caso5_evi1.png)

*Caso 5 · captura de la salida real.*

Repetición: `20261128T213609Z-7d1e70ae9aac.jsonl` → estado ya aplicado; sin propuesta.

Ensayos multi-host del 8/12: PC-ADMIN (192.168.20.10) y PC-SRV30 (192.168.30.10) se
bloquearon con `changed=true` y `persistida=true`. La lectura posterior mostró que el
bloqueo de un host no cambió el estado de los otros dos.

### Fallo controlado conservado para auditoría

El intento `20261128T211452Z-7e40d4181c1b.jsonl` falló antes de escribir en r2: Ansible
terminó con código 2 y el agente informó «No se ejecutó el cambio». Se corrigió el
problema y el reintento exitoso quedó en `20261128T213343Z-c223ad8c55e9.jsonl`. El
registro del fallo se conserva: el agente no declaró éxito ni dejó configuración parcial.

## 6. Verificación final, límites y conclusión

Los requisitos R1–R8 se cumplen con la implementación descrita: agente con *function
calling* en un host Linux (R1), catálogo de seis herramientas con scripts y playbooks
(R2), ejecución solo por catálogo (R3), SSH real con Netmiko y Ansible (R4), aprobación y
verificación posterior (R5), consulta previa e idempotencia (R6), un JSONL por sesión
(R7) y secretos fuera de código y prompt (R8). Las 47 pruebas automatizadas pasan y la
compilación de los módulos no reporta errores; los registros revisados no contienen
contraseñas ni claves.

**Límites que conviene declarar en la defensa.** La verificación de T5/T6 comprueba el
estado de la ACL, no una navegación real a Internet; la salida de extremo a extremo
depende de GW y del NAT del laboratorio. El permiso multi-host en vivo solo se demostró
con PC1; PC-ADMIN y PC-SRV30 tienen evidencia en vivo de bloqueo y validación
automatizada de esos destinos en el catálogo. La interfaz web escucha solo en
`127.0.0.1` y no agrega autenticación de red: no debe exponerse en `0.0.0.0`. Todo el
alcance es de laboratorio; no se autoriza su uso en una red productiva.

**Conclusión.** El P1 quedó implementado y demostrado en los tres casos previstos, con la
arquitectura de cinco capas y el catálogo T1–T4 intactos. Las diferencias son acotadas y
están justificadas: T5/T6, T2 limitado a la ruta por defecto, `.env` en lugar de Vault y
el host de control junto a GNS3. El informe, el código y los registros permiten reproducir
cada caso.
