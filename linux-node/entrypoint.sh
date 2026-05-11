#!/bin/bash
set -e

BUILD_START=$(date +%s.%N)

echo "[${NODE_NAME}] Iniciando nodo Linux..."
echo "[${NODE_NAME}] Copiando datos del nodo base..."

# Simular copia de datos (replicación RAID-1 de contenido)
sleep 2

echo "[${NODE_NAME}] Registrando en base de datos principal..."
python3 /app/register.py "$BUILD_START"

echo "[${NODE_NAME}] Nodo listo. Entrando en modo keep-alive..."

# Keep-alive: monitorear estado y reportar heartbeat
while true; do
    sleep 30
done
