# Guion de defensa en video — NetAgent-Ops (P2, Grupo 5)

## Información general

- **Proyecto:** NetAgent-Ops (Proyecto 2).
- **Formato:** video de demostración (defensa).
- **Duración sugerida:** 12 a 15 minutos.
- **Participantes:** 3 personas.
- **Idea central:** el agente entiende una instrucción en lenguaje natural, pero **no ejecuta comandos libres**. Solo puede usar un catálogo cerrado de herramientas. Si hay un cambio en la red, primero propone, pide aprobación humana, ejecuta y luego verifica.

> Nota sobre los casos: en el video se demuestran los **3 casos de uso definidos en P1** (ruta por defecto en r1, creación de VLAN 30, y caso combinado VLAN/ruta) y además se muestran **2 casos de extensión** (permitir/bloquear Internet a PC1 en r2 con ACL). La extensión mantiene la misma arquitectura, la misma topología y el mismo flujo seguro de P1.

---

## Reparto de voces

| Persona | Rol en el video | Tiempo aprox. |
|---|---|---:|
| **Persona 1** | Introducción, fidelidad a P1, arquitectura, código/informe/trazabilidad y Caso 1 | 4-5 min |
| **Persona 2** | Caso 2 y Caso 3 (caso combinado P1 §4.3), mostrando el ciclo completo | 4-5 min |
| **Persona 3** | Casos 4 y 5 (ACL PC1), pruebas/registro final y cierre | 4-5 min |

---

## Antes de grabar (checklist técnico)

Preparar esto antes de iniciar la grabación (no hace falta explicarlo todo en detalle, solo tenerlo listo):

1. GNS3 encendido con la topología de P1 (`r1`, `r2`, `sw1`, `sw2`, GW).
2. Conectividad al laboratorio activa (rutas del host hacia GNS3).
3. Ollama corriendo con el modelo del proyecto:
   ```bash
   ollama serve
   ollama pull qwen3:8b
   ```
4. Entorno Python del proyecto listo:
   ```bash
   cd /home/chupe21/Escritorio/Redes_Programables/NetAgent-Ops
   source .venv/bin/activate
   ```
5. Interfaz web levantada (para la demo visual):
   ```bash
   .venv/bin/python -m interfaz.web
   ```
   Abrir: `http://127.0.0.1:8000`
6. Dejar abierta una terminal para mostrar logs/pruebas cuando haga falta.
7. Tener el estado inicial preparado para cada caso (por ejemplo: r1 sin ruta por defecto antes del Caso 1; VLAN 30 ausente antes del Caso 2; etc.). Esto se hace en consola/SSH como preparación, no como acción del agente.

---

## Persona 1 — Introducción, fidelidad a P1 y Caso 1

### 1.1 Apertura (qué es el proyecto)

**[Pantalla: escritorio con la carpeta del proyecto o la UI en `http://127.0.0.1:8000`]**

**Persona 1 dice:**
> “Hola, somos el Grupo 5 y este video es la defensa del Proyecto 2, NetAgent-Ops. Nuestro sistema es un agente local que recibe instrucciones en lenguaje natural y las convierte en acciones seguras sobre la red del laboratorio. La idea no es que la IA escriba comandos libres, sino que elija solo herramientas permitidas dentro de un catálogo cerrado”.

### 1.2 Fidelidad a P1 (qué no cambió)

**[Pantalla: README o diagrama/topología del proyecto]**

**Persona 1 dice:**
> “Mantenemos fidelidad al Proyecto 1: es el mismo problema, la misma arquitectura y la misma topología de laboratorio. Seguimos trabajando con `r1`, `r2`, `sw1` y `sw2` en GNS3, con el host de control Linux. Lo que hicimos en P2 fue implementar el agente completo: catálogo, validaciones, aprobación humana, ejecución, verificación y registro”.

### 1.3 Qué vamos a entregar/presentar

**[Pantalla: carpeta del proyecto]**

**Persona 1 dice:**
> “En esta entrega mostramos tres cosas: la demostración en vivo de los casos de uso, el código fuente completo y un breve informe de implementación. El código está en el repositorio: los playbooks de Ansible en `ansible/playbooks/`, los scripts Python en `herramientas/` y `agente/`, y scripts de sistema en `configuracion/` y `herramientas/`. El informe está en `informe.md` y también en PDF”.

**[Acción en pantalla: mostrar rápido estas carpetas/archivos]**
- `agente/catalogo.py` (catálogo cerrado de herramientas).
- `agente/gateway.py` (valida y ejecuta de forma controlada).
- `agente/grafo.py` (flujo del agente).
- `ansible/playbooks/` (playbooks).
- `herramientas/estado_router.py` y `herramientas/configurar_ruta.py`.
- `informe.md` / `P2_Informe_Grupo5.pdf`.
- `registros/sesiones/` (trazabilidad).

**Persona 1 dice:**
> “También dejamos disponible la trazabilidad: cada sesión se guarda en `registros/sesiones/` como un archivo JSONL con lo que pasó paso a paso”.

### 1.4 Cómo funciona el ciclo (explicación simple)

**[Pantalla: UI web]**

**Persona 1 dice:**
> “Cada caso sigue el mismo ciclo. Primero hay un disparo, que es la instrucción que escribimos. Después el agente razona y el modelo local elige una herramienta del catálogo. Luego se ejecuta la acción de automatización. Si el cambio toca la red, el sistema pide aprobación humana. Al final se hace una verificación para confirmar que la red quedó en el estado esperado”.

---

### 1.5 CASO 1 (P1): ruta por defecto faltante en r1

**Objetivo:** detectar que r1 no tiene ruta por defecto y configurarla de forma segura.

#### Disparo

**[Pantalla: UI web, campo Instrucción]**

**Persona 1 escribe:**
`Revisá r1 y su ruta por defecto; si no la tiene, agregala vía 10.0.0.1`

**Persona 1 dice:**
> “Este es el Caso 1 de P1. El disparo es esta instrucción en lenguaje natural: le pedimos revisar r1 y, si no tiene ruta por defecto, agregarla por el siguiente salto correcto”.

#### Razonamiento del agente

**[Pantalla: panel Actividad / Consola de la UI]**

**Persona 1 dice:**
> “El agente primero no cambia nada. Razona que antes de tocar la red tiene que leer el estado actual. Por eso invoca la herramienta **T1 `leer_estado_router`** con el equipo `r1`. T1 es de solo lectura y sirve para ver interfaces y ruta por defecto”.
>
> “Cuando la lectura muestra que falta la ruta por defecto, el agente propone un cambio con **T2 `configurar_ruta_estatica`**. Los argumentos son `equipo=r1`, `destino=0.0.0.0/0` y `siguiente_salto=10.0.0.1`. Ese salto no lo inventa: es el que está permitido por el catálogo para r1”.

#### Aprobación humana

**[Pantalla: tarjeta de aprobación en la UI]**

**Persona 1 dice:**
> “Como T2 es una herramienta de cambio, el sistema no la ejecuta solo. Aquí aparece la propuesta y nos pide aprobación. En la interfaz aprobamos con el botón; en la CLI sería escribir `SI`”.

**[Acción: clic en “Aprobar cambio”]**

#### Ejecución

**[Pantalla: Actividad/Consola]**

**Persona 1 dice:**
> “Después de aprobar, el gateway vuelve a validar todo y ejecuta el script asociado a T2. No se ejecutan comandos escritos por el modelo, solo el ejecutable fijo definido en el catálogo”.

#### Verificación posterior

**[Pantalla: resultado final y verificación en la UI]**

**Persona 1 dice:**
> “Al final el agente vuelve a consultar con T1. La verificación muestra que r1 ya tiene la ruta por defecto por `10.0.0.1`. Con eso cerramos el ciclo completo: disparo, razonamiento, ejecución y verificación”.

**[Opcional, si hay tiempo: mostrar repetición rápida]**
> “Si repetimos la misma instrucción, el agente lee el estado y detecta que ya está correcto, así que no propone otro cambio”.

---

## Persona 2 — Caso 2 y Caso 3 (combinado P1)

### 2.1 Transición

**[Pantalla: UI web limpia / nueva sesión]**

**Persona 2 dice:**
> “Ahora vamos a mostrar dos casos de P1 relacionados con switches y VLANs. En ambos se ve lo mismo: primero lectura, después propuesta si hace falta, aprobación humana, ejecución y verificación”.

---

### 2.2 CASO 2 (P1): crear VLAN 30 SERVIDORES en sw1 y sw2

**Objetivo:** comprobar si falta la VLAN 30 y crearla en ambos switches.

#### Disparo

**[Pantalla: UI web]**

**Persona 2 escribe:**
`Creá la VLAN 30 llamada SERVIDORES en sw1 y sw2`

**Persona 2 dice:**
> “Este es el Caso 2 de P1. El disparo es pedir que se cree la VLAN 30, llamada SERVIDORES, en sw1 y sw2”.

#### Razonamiento del agente

**[Pantalla: Actividad/Consola]**

**Persona 2 dice:**
> “El agente razona que no puede crear una VLAN a ciegas. Primero necesita saber si ya existe. Por eso invoca **T3 `leer_vlans_switches`** con `targets=[sw1,sw2]` y `vlan_id=30`”.
>
> “Si la lectura indica que la VLAN 30 no existe o no está como se espera, el agente propone **T4 `crear_vlan_switches`**. Los argumentos son los switches autorizados, la VLAN 30 y el nombre SERVIDORES. Ese nombre y ese rango también pasan por validación”.

#### Aprobación humana

**[Pantalla: tarjeta de aprobación]**

**Persona 2 dice:**
> “T4 también es un cambio, así que vuelve a aparecer la aprobación humana. Revisamos la propuesta y aprobamos”.

**[Acción: aprobar]**

#### Ejecución

**Persona 2 dice:**
> “La ejecución la hace Ansible con un playbook fijo del catálogo: `crear_vlan.yml`. El agente no arma comandos sueltos. El playbook aplica la configuración de forma controlada”.

#### Verificación posterior

**[Pantalla: resultado final]**

**Persona 2 dice:**
> “Después de ejecutar, el agente vuelve a usar T3 para verificar. El resultado esperado es que la VLAN 30 SERVIDORES exista en sw1 y en sw2. Si repetimos la instrucción, no debería volver a cambiar nada porque ya está en el estado correcto”.

---

### 2.3 CASO 3 (P1 §4.3): caso combinado, VLAN creada pero el servidor no tiene salida

**Objetivo:** diagnosticar un problema que involucra switches y router, y corregir la causa real.

#### Disparo

**[Pantalla: UI web, nueva instrucción]**

**Persona 2 escribe:**
`La VLAN 30 está creada, pero el servidor no tiene salida. Revisá los switches y R2.`

**Persona 2 dice:**
> “Este es el caso combinado de P1. El disparo ya no es una orden directa como ‘creá tal cosa’, sino un problema: la VLAN 30 está creada pero el servidor no tiene salida. Le pedimos al agente revisar switches y R2”.

#### Razonamiento del agente

**[Pantalla: Actividad/Consola]**

**Persona 2 dice:**
> “Aquí se nota mejor el razonamiento. El agente detecta que la instrucción menciona switches y router, entonces hace dos lecturas antes de proponer un cambio”.
>
> “Primero invoca **T3 `leer_vlans_switches`** para confirmar la VLAN 30 en `sw1` y `sw2`. Después invoca **T1 `leer_estado_router`** para revisar `r2`”.
>
> “Con esa evidencia ve que la VLAN sí existe, pero que r2 no tiene ruta por defecto. Por eso no propone crear VLAN otra vez: propone **T2 `configurar_ruta_estatica`** en `r2` con `destino=0.0.0.0/0` y `siguiente_salto=10.1.1.1`, que es el salto autorizado para r2”.

#### Aprobación humana

**[Pantalla: tarjeta de aprobación]**

**Persona 2 dice:**
> “La propuesta de cambio se muestra con operación y argumentos. El operador revisa y aprueba”.

**[Acción: aprobar]**

#### Ejecución

**Persona 2 dice:**
> “El gateway ejecuta T2 sobre r2. Igual que antes, el modelo solo propuso la herramienta; la ejecución real la hace el sistema con validaciones”.

#### Verificación posterior

**[Pantalla: resultado final]**

**Persona 2 dice:**
> “La verificación final vuelve a leer r2 con T1 y confirma que la ruta por defecto quedó configurada por `10.1.1.1`. El caso queda resuelto con evidencia: se revisó VLAN, se revisó router, se aplicó solo el cambio necesario y se verificó el resultado”.

---

## Persona 3 — Casos 4 y 5, trazabilidad y cierre

### 3.1 Transición

**[Pantalla: UI web]**

**Persona 3 dice:**
> “Para completar la demo, mostramos dos casos más sobre la misma topología y el mismo flujo. Estos casos son una extensión del catálogo para controlar el acceso a Internet de PC1 en r2 mediante una ACL. No cambian la arquitectura: siguen usando lectura previa, aprobación humana, ejecución controlada y verificación”.

---

### 3.2 CASO 4 (extensión): permitir Internet a PC1 en r2

**Objetivo:** permitir que PC1 salga a Internet.

#### Disparo

**[Pantalla: UI web]**

**Persona 3 escribe:**
`Dale acceso a Internet a PC1 en r2`

**Persona 3 dice:**
> “El disparo es una instrucción simple: dar acceso a Internet a PC1 en r2”.

#### Razonamiento del agente

**[Pantalla: Actividad/Consola]**

**Persona 3 dice:**
> “El agente primero invoca **T1 `leer_estado_router`** en `r2`, porque necesita ver el estado actual de la ACL. No puede decidir un cambio sin esa lectura”.
>
> “Si la lectura muestra que PC1 no está permitida, propone **T5 `permitir_internet_pc1`** con `equipo=r2` y `host=192.168.10.10`. El host sale de una lista autorizada; el modelo no puede inventar otra IP”.

#### Aprobación humana

**[Pantalla: tarjeta de aprobación]**

**Persona 3 dice:**
> “Como es un cambio, aparece la propuesta y pedimos aprobación”.

**[Acción: aprobar]**

#### Ejecución

**Persona 3 dice:**
> “Se ejecuta el playbook fijo `permitir_internet_pc1.yml` a través del gateway. El playbook aplica la ACL compartida y conserva las reglas de los otros hosts administrados”.

#### Verificación posterior

**[Pantalla: resultado final]**

**Persona 3 dice:**
> “La verificación final lee nuevamente r2 con T1 y confirma que la ACL quedó en el estado esperado para PC1. O sea, el acceso a Internet de PC1 quedó permitido”.

---

### 3.3 CASO 5 (extensión): bloquear Internet a PC1 en r2

**Objetivo:** bloquear que PC1 salga a Internet.

#### Disparo

**[Pantalla: UI web]**

**Persona 3 escribe:**
`Bloqueá el acceso a Internet de PC1 en r2`

**Persona 3 dice:**
> “Ahora hacemos el caso inverso. El disparo es pedir que se bloquee el acceso a Internet de PC1 en r2”.

#### Razonamiento del agente

**[Pantalla: Actividad/Consola]**

**Persona 3 dice:**
> “Otra vez el agente empieza con **T1 `leer_estado_router`** en `r2` para conocer el estado real. Si ve que PC1 está permitida, propone **T6 `bloquear_internet_pc1`** con `equipo=r2` y `host=192.168.10.10`”.
>
> “Elige T6 y no T5 porque la intención del pedido es bloquear, y la lectura previa muestra que el estado actual es el contrario”.

#### Aprobación humana

**[Pantalla: tarjeta de aprobación]**

**Persona 3 dice:**
> “Revisamos la propuesta y aprobamos el cambio”.

**[Acción: aprobar]**

#### Ejecución

**Persona 3 dice:**
> “Se ejecuta el playbook fijo `bloquear_internet_pc1.yml`. La ACL se aplica de forma controlada y se guarda la configuración para que persista”.

#### Verificación posterior

**[Pantalla: resultado final]**

**Persona 3 dice:**
> “La verificación final vuelve a leer r2 con T1 y confirma que PC1 quedó bloqueada. Con esto demostramos también el cambio inverso sobre el mismo recurso”.

---

## Persona 3 — Trazabilidad, pruebas y cierre

### 3.4 Registro / trazabilidad de la sesión

**[Pantalla: terminal o carpeta `registros/sesiones/`]**

**Persona 3 dice:**
> “Cada ejecución queda registrada. Los logs de sesión están en `registros/sesiones/` en formato JSONL. Ahí se puede ver el ciclo completo: solicitud, lectura previa, propuesta, aprobación, ejecución, verificación y resultado”.

**[Acción sugerida en terminal]**
```bash
ls -lt registros/sesiones | head
```

**[Luego abrir o mostrar el último registro, por ejemplo:]**
```bash
tail -n 20 registros/sesiones/<archivo-de-la-sesion>.jsonl
```

**Persona 3 dice:**
> “Este registro sirve como evidencia técnica. También muestra que no se guardan secretos en texto plano y que cada decisión quedó trazada”.

### 3.5 Pruebas automatizadas (evidencia rápida)

**[Pantalla: terminal]**

**Persona 3 dice:**
> “Además de la demo en vivo, el proyecto tiene pruebas automatizadas. Por ejemplo, podemos ejecutar:”

```bash
python -m pytest -q tests/
```

**Persona 3 dice:**
> “Esto valida partes importantes del sistema, como el catálogo, las validaciones, el gateway y los flujos de cambio”.

### 3.6 Cierre

**[Pantalla: UI o diapositiva final simple]**

**Persona 3 dice:**
> “Para cerrar: demostramos los casos de uso de P1 y también los casos de extensión manteniendo la misma arquitectura. En todos se cumplió el ciclo completo: disparo, razonamiento del agente, ejecución de la automatización y verificación final. El agente no tuvo acceso libre a la red: solo pudo usar herramientas permitidas, con validación, aprobación humana y trazabilidad. Esa es la base de NetAgent-Ops”.

---

## Guion corto por caso (resumen para tener a mano)

### Caso 1 — P1: ruta por defecto en r1
- **Disparo:** “Revisá r1 y su ruta por defecto; si no la tiene, agregala vía 10.0.0.1”.
- **Razonamiento:** usa T1 para leer r1; si falta ruta, propone T2 con el salto autorizado de r1.
- **Ejecución:** gateway + script Python `configurar_ruta.py` tras aprobación.
- **Verificación:** T1 confirma ruta por defecto `10.0.0.1`.

### Caso 2 — P1: crear VLAN 30 en sw1 y sw2
- **Disparo:** “Creá la VLAN 30 llamada SERVIDORES en sw1 y sw2”.
- **Razonamiento:** usa T3 para consultar VLAN 30; si falta, propone T4.
- **Ejecución:** playbook `crear_vlan.yml` tras aprobación.
- **Verificación:** T3 confirma VLAN 30 SERVIDORES en ambos switches.

### Caso 3 — P1 §4.3: combinado VLAN + r2 sin salida
- **Disparo:** “La VLAN 30 está creada, pero el servidor no tiene salida. Revisá los switches y R2.”.
- **Razonamiento:** usa T3 en sw1/sw2 y T1 en r2; detecta que la VLAN existe pero falta ruta en r2; propone T2 en r2.
- **Ejecución:** script Python `configurar_ruta.py` para r2 tras aprobación.
- **Verificación:** T1 confirma ruta por defecto `10.1.1.1` en r2.

### Caso 4 — Extensión: permitir Internet a PC1
- **Disparo:** “Dale acceso a Internet a PC1 en r2”.
- **Razonamiento:** usa T1 para leer ACL en r2; propone T5 para PC1 (`192.168.10.10`).
- **Ejecución:** playbook `permitir_internet_pc1.yml` tras aprobación.
- **Verificación:** T1 confirma estado permitido para PC1.

### Caso 5 — Extensión: bloquear Internet a PC1
- **Disparo:** “Bloqueá el acceso a Internet de PC1 en r2”.
- **Razonamiento:** usa T1 para leer ACL en r2; propone T6 para PC1 (`192.168.10.10`).
- **Ejecución:** playbook `bloquear_internet_pc1.yml` tras aprobación.
- **Verificación:** T1 confirma estado bloqueado para PC1.

---

## Frases útiles si el jurado/profesor hace preguntas

- **¿La IA puede ejecutar cualquier comando?**  
  “No. El modelo solo elige herramientas del catálogo. El gateway valida argumentos y ejecuta un script/playbook fijo”.

- **¿Qué pasa si no apruebo?**  
  “No se aplica el cambio. La aprobación humana es obligatoria para las herramientas de cambio”.

- **¿Cómo saben que quedó bien?**  
  “Después de cada cambio el agente ejecuta una lectura de verificación y además queda el registro JSONL de la sesión”.

- **¿Dónde está la trazabilidad?**  
  “En `registros/sesiones/`, con un archivo por sesión”.

- **¿Por qué dicen que hay fidelidad a P1?**  
  “Porque mantenemos el mismo problema, la misma topología y la misma arquitectura; P2 implementa el agente y automatiza los casos definidos, agregando controles de seguridad”.
