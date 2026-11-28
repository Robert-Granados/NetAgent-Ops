#!/usr/bin/env bash
# Rutas estáticas del laboratorio NetAgent-Ops desde el host de control (Garuda)
# hacia los equipos GNS3 detrás de virbr0.
#
# El siguiente salto se descubre del DHCP de libvirt (hostname "GW"), porque la
# IP del gateway puede cambiar si se recrea la VM. Se usa `ip route replace`
# para que el temporizador sea idempotente y corrija rutas viejas.
#
# Instalación (una sola vez, con sudo):
#   sudo install -m 0755 herramientas/rutas_laboratorio.sh /usr/local/bin/netagent-rutas.sh
#   sudo install -m 0644 configuracion/netagent-rutas.service /etc/systemd/system/
#   sudo install -m 0644 configuracion/netagent-rutas.timer /etc/systemd/system/
#   sudo systemctl daemon-reload
#   sudo systemctl enable --now netagent-rutas.timer
#
# Prueba sin escribir rutas:
#   herramientas/rutas_laboratorio.sh --check

set -euo pipefail

ESTADO_DHCP="${ESTADO_DHCP:-/var/lib/libvirt/dnsmasq/virbr0.status}"
INTERFAZ="${INTERFAZ:-virbr0}"
RUTA_R1="10.1.1.1/32"
RUTA_SWITCHES="192.168.99.0/24"

if [[ ! -r "$ESTADO_DHCP" ]]; then
    echo "No se puede leer $ESTADO_DHCP (¿libvirtd activo?)" >&2
    exit 1
fi

GW=$(jq -r '.[] | select(.hostname == "GW") | ."ip-address"' "$ESTADO_DHCP" | head -n 1)
if [[ -z "$GW" || "$GW" == "null" ]]; then
    echo "No se encontró el host 'GW' en el DHCP de libvirt." >&2
    exit 1
fi

if [[ "${1:-}" == "--check" ]]; then
    echo "GW descubierto: $GW"
    echo "ip route replace $RUTA_R1 via $GW dev $INTERFAZ"
    echo "ip route replace $RUTA_SWITCHES via $GW dev $INTERFAZ"
    exit 0
fi

if ! ip link show dev "$INTERFAZ" >/dev/null 2>&1; then
    echo "La interfaz $INTERFAZ no existe todavía." >&2
    exit 1
fi

ip route replace "$RUTA_R1" via "$GW" dev "$INTERFAZ"
ip route replace "$RUTA_SWITCHES" via "$GW" dev "$INTERFAZ"
