#!/usr/bin/env python3
"""
Registro de nodo Linux en la base de datos principal.
Se ejecuta al inicio del contenedor para registrar nombre, tiempos de build, etc.
"""
import os
import sys
import time
import psycopg2
from datetime import datetime

NODE_NAME = os.environ.get('NODE_NAME', 'linux-unknown')
DB_HOST = os.environ.get('DB_HOST', 'db1')
DB_PORT = int(os.environ.get('DB_PORT', 5432))
DB_NAME = os.environ.get('DB_NAME', 'raid_db')
DB_USER = os.environ.get('DB_USER', 'raid_user')
DB_PASS = os.environ.get('DB_PASS', 'raid_pass')

# Leer tiempo de inicio pasado como argumento
build_start_epoch = float(sys.argv[1]) if len(sys.argv) > 1 else time.time()
build_end_epoch = time.time()
build_seconds = round(build_end_epoch - build_start_epoch, 2)

build_start = datetime.fromtimestamp(build_start_epoch)
build_end = datetime.fromtimestamp(build_end_epoch)

print(f"[{NODE_NAME}] Registrando en DB: inicio={build_start}, fin={build_end}, duración={build_seconds}s")

# Reintentos para esperar que la DB esté lista
for attempt in range(20):
    try:
        conn = psycopg2.connect(
            host=DB_HOST,
            port=DB_PORT,
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASS,
            connect_timeout=5
        )
        break
    except Exception as e:
        print(f"[{NODE_NAME}] Intento {attempt+1}/20 - DB no disponible: {e}")
        time.sleep(3)
else:
    print(f"[{NODE_NAME}] ERROR: No se pudo conectar a la DB después de 20 intentos")
    sys.exit(1)

cur = conn.cursor()

# Insertar o actualizar registro del contenedor
cur.execute("""
    INSERT INTO containers (name, type, db_role, status, build_start, build_end, build_seconds)
    VALUES (%s, 'linux', NULL, 'running', %s, %s, %s)
    ON CONFLICT (name) DO UPDATE SET
        status = 'running',
        build_start = EXCLUDED.build_start,
        build_end = EXCLUDED.build_end,
        build_seconds = EXCLUDED.build_seconds,
        updated_at = NOW()
""", (NODE_NAME, build_start, build_end, build_seconds))

# Log de creación
cur.execute("""
    INSERT INTO system_logs (container_name, action, details)
    VALUES (%s, 'created', %s)
""", (NODE_NAME, f'Nodo Linux creado. Build: {build_seconds}s. Datos copiados desde imagen base.'))

conn.commit()
cur.close()
conn.close()

print(f"[{NODE_NAME}] ✅ Registrado exitosamente en la DB principal.")
