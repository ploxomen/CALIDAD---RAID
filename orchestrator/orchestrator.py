#!/usr/bin/env python3
"""
RAID-1 HA Orchestrator
- Monitorea contenedores Docker
- Ejecuta backups cada 2 horas
- Detecta cambios de estado y los registra
- Gestiona failover automático de DBs
- Expone API REST para el dashboard
"""

import os
import time
import threading
import subprocess
import json
import schedule
import docker
import psycopg2
import psycopg2.extras
from datetime import datetime, timezone
from flask import Flask, jsonify, request
from flask_cors import CORS

# ─── Config ────────────────────────────────────────────────
DB_HOST = os.environ.get('DB_HOST', 'db1')
DB_PORT = int(os.environ.get('DB_PORT', 5432))
DB_NAME = os.environ.get('DB_NAME', 'raid_db')
DB_USER = os.environ.get('DB_USER', 'raid_user')
DB_PASS = os.environ.get('DB_PASS', 'raid_pass')

app = Flask(__name__)
CORS(app)

# ─── DB Connection ──────────────────────────────────────────
def get_db():
    """Obtiene conexión a la DB principal activa."""
    # Intentar conectar al master conocido
    hosts_to_try = [DB_HOST, 'db1', 'db2', 'db3']
    for host in hosts_to_try:
        try:
            conn = psycopg2.connect(
                host=host, port=DB_PORT,
                dbname=DB_NAME, user=DB_USER, password=DB_PASS,
                connect_timeout=3
            )
            return conn
        except:
            continue
    raise Exception("No hay DB disponible")

def db_exec(sql, params=None, fetch=False):
    conn = get_db()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql, params)
        result = cur.fetchall() if fetch else None
        conn.commit()
        return result
    finally:
        conn.close()

def log_event(container_name, action, details, old_val=None, new_val=None):
    try:
        db_exec("""
            INSERT INTO system_logs (container_name, action, details, old_value, new_value)
            VALUES (%s, %s, %s, %s, %s)
        """, (container_name, action, details, old_val, new_val))
        print(f"[LOG] {container_name} | {action} | {details}")
    except Exception as e:
        print(f"[LOG ERROR] {e}")

# ─── Docker Monitor ─────────────────────────────────────────
def get_docker_client():
    try:
        return docker.from_env(timeout=10)
    except:
        return None

def get_container_status(dc, name):
    try:
        c = dc.containers.get(name)
        return c.status  # running, paused, exited, etc.
    except docker.errors.NotFound:
        return 'removed'
    except:
        return 'unknown'

def sync_container_states():
    """Sincroniza el estado real de Docker con la DB."""
    dc = get_docker_client()
    if not dc:
        return

    try:
        rows = db_exec("SELECT name, status FROM containers WHERE status != 'removed'", fetch=True)
        if not rows:
            return

        for row in rows:
            name = row['name']
            db_status = row['status']
            docker_status = get_container_status(dc, name)

            # Mapear estado Docker a nuestro esquema
            status_map = {
                'running': 'running',
                'paused': 'paused',
                'exited': 'stopped',
                'dead': 'stopped',
                'removed': 'removed',
                'created': 'creating',
            }
            mapped = status_map.get(docker_status, docker_status)

            if mapped != db_status and mapped != 'unknown':
                db_exec("""
                    UPDATE containers SET status = %s WHERE name = %s
                """, (mapped, name))
                print(f"[SYNC] {name}: {db_status} → {mapped}")

                # Verificar failover si una DB fue pausada/eliminada
                if name.startswith('db') and mapped in ('paused', 'stopped', 'removed'):
                    threading.Thread(target=check_db_failover, args=(name, mapped), daemon=True).start()

    except Exception as e:
        print(f"[SYNC ERROR] {e}")

# ─── Failover Logic ─────────────────────────────────────────
def check_db_failover(affected_db, event):
    """
    Lógica de failover automático:
    - Si master cae → mirror se convierte en master, otro replica pasa a mirror
    - Si mirror cae → otra replica pasa a mirror
    - Solo aplica si hay al menos 3 DBs antes del evento
    """
    time.sleep(2)  # pequeño delay para que el estado se actualice
    try:
        all_dbs = db_exec("""
            SELECT name, db_role, status FROM containers 
            WHERE type = 'db' AND status != 'removed'
            ORDER BY name
        """, fetch=True)

        if not all_dbs:
            return

        active_dbs = [d for d in all_dbs if d['status'] == 'running']
        total_dbs = len(all_dbs)

        print(f"[FAILOVER] Evento: {affected_db} → {event}. DBs activas: {len(active_dbs)}/{total_dbs}")

        # Solo actuar si hay al menos 2 DBs activas restantes
        if len(active_dbs) < 1:
            print("[FAILOVER] Sin DBs activas disponibles.")
            return

        master_active = next((d for d in active_dbs if d['db_role'] == 'master'), None)
        mirror_active = next((d for d in active_dbs if d['db_role'] == 'mirror'), None)
        others = [d for d in active_dbs if d['db_role'] not in ('master', 'mirror')]

        # Caso 1: Master caído, hay mirror activo
        if not master_active and mirror_active:
            old_master = affected_db
            new_master = mirror_active['name']
            new_mirror = others[0]['name'] if others else None

            db_exec("UPDATE containers SET db_role = 'master' WHERE name = %s", (new_master,))
            log_event(new_master, 'role_change',
                      f'Promovido a MASTER por caída de {old_master}', 'mirror', 'master')

            if new_mirror:
                db_exec("UPDATE containers SET db_role = 'mirror' WHERE name = %s", (new_mirror,))
                log_event(new_mirror, 'role_change',
                          f'Promovido a MIRROR por failover', 'replica', 'mirror')

            # Registrar cambio de rol
            db_exec("""
                INSERT INTO db_role_changes 
                (trigger_event, trigger_container, old_master, new_master, old_mirror, new_mirror, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (event, affected_db, old_master, new_master,
                  mirror_active['name'], new_mirror,
                  f'Master {old_master} {event}. Failover automático.'))

            print(f"[FAILOVER] ✅ Nuevo master: {new_master}, nuevo mirror: {new_mirror}")

        # Caso 2: Mirror caído, hay otros disponibles
        elif master_active and not mirror_active and others:
            new_mirror = others[0]['name']
            db_exec("UPDATE containers SET db_role = 'mirror' WHERE name = %s", (new_mirror,))
            log_event(new_mirror, 'role_change',
                      f'Promovido a MIRROR por caída de {affected_db}', 'replica', 'mirror')

            db_exec("""
                INSERT INTO db_role_changes 
                (trigger_event, trigger_container, old_master, new_master, old_mirror, new_mirror, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (event, affected_db, master_active['name'], master_active['name'],
                  affected_db, new_mirror,
                  f'Mirror {affected_db} {event}. Nuevo mirror asignado.'))

            print(f"[FAILOVER] ✅ Nuevo mirror: {new_mirror}")

        # Caso especial: Solo 1 DB activa → se convierte en master
        elif len(active_dbs) == 1 and not master_active:
            sole_db = active_dbs[0]['name']
            db_exec("UPDATE containers SET db_role = 'master' WHERE name = %s", (sole_db,))
            log_event(sole_db, 'role_change',
                      f'Única DB activa, promovida a MASTER automáticamente', None, 'master')

    except Exception as e:
        print(f"[FAILOVER ERROR] {e}")

# ─── Backup Logic ───────────────────────────────────────────
def run_backup():
    """Ejecuta backup del master al mirror y guarda en shared_drive."""
    print("[BACKUP] Iniciando backup programado...")
    start_time = time.time()

    try:
        # Obtener master y mirror actuales
        dbs = db_exec("""
            SELECT name, db_role FROM containers 
            WHERE type = 'db' AND status = 'running' AND db_role IN ('master', 'mirror')
        """, fetch=True)

        if not dbs:
            print("[BACKUP] Sin DBs activas para backup.")
            return

        master = next((d for d in dbs if d['db_role'] == 'master'), None)
        mirror = next((d for d in dbs if d['db_role'] == 'mirror'), None)

        if not master:
            print("[BACKUP] Sin master activo.")
            return

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_file = f"/shared_drive/backup_{master['name']}_{timestamp}.sql"

        # Ejecutar pg_dump desde el master
        dump_cmd = [
            'pg_dump',
            f'--host={master["name"]}',
            f'--port={DB_PORT}',
            f'--username={DB_USER}',
            f'--dbname={DB_NAME}',
            f'--file={backup_file}',
            '--format=plain',
            '--no-password'
        ]

        env = os.environ.copy()
        env['PGPASSWORD'] = DB_PASS

        result = subprocess.run(dump_cmd, env=env, capture_output=True, text=True, timeout=120)
        duration = round(time.time() - start_time, 2)

        if result.returncode == 0:
            size = os.path.getsize(backup_file) if os.path.exists(backup_file) else 0
            db_exec("""
                INSERT INTO backups (source_db, target_db, backup_file, status, size_bytes, duration_seconds)
                VALUES (%s, %s, %s, 'success', %s, %s)
            """, (master['name'], mirror['name'] if mirror else 'none',
                  backup_file, size, duration))

            log_event(master['name'], 'backup',
                      f'Backup exitoso → {backup_file} ({size} bytes, {duration}s)')
            print(f"[BACKUP] ✅ Backup completado: {backup_file} ({duration}s)")

            # Restaurar en mirror si existe
            if mirror:
                restore_cmd = [
                    'psql',
                    f'--host={mirror["name"]}',
                    f'--port={DB_PORT}',
                    f'--username={DB_USER}',
                    f'--dbname={DB_NAME}',
                    f'--file={backup_file}',
                    '--no-password'
                ]
                subprocess.run(restore_cmd, env=env, capture_output=True, timeout=120)
                log_event(mirror['name'], 'backup_restore',
                          f'Restauración desde {backup_file}')
        else:
            db_exec("""
                INSERT INTO backups (source_db, target_db, status, duration_seconds)
                VALUES (%s, %s, 'failed', %s)
            """, (master['name'], mirror['name'] if mirror else 'none', duration))
            log_event(master['name'], 'backup_failed', f'Error: {result.stderr[:200]}')
            print(f"[BACKUP] ❌ Error: {result.stderr}")

    except Exception as e:
        print(f"[BACKUP EXCEPTION] {e}")
        log_event('orchestrator', 'backup_failed', str(e))

# ─── Container Creation API ─────────────────────────────────
@app.route('/api/containers/create', methods=['POST'])
def create_container():
    data = request.json
    ctype = data.get('type', 'linux')  # linux | db
    name = data.get('name')

    if not name:
        return jsonify({'error': 'name requerido'}), 400

    dc = get_docker_client()
    if not dc:
        return jsonify({'error': 'Docker no disponible'}), 500

    build_start = time.time()

    try:
        # Registrar inicio en DB
        db_exec("""
            INSERT INTO containers (name, type, status, build_start)
            VALUES (%s, %s, 'creating', NOW())
            ON CONFLICT (name) DO UPDATE SET status = 'creating', build_start = NOW()
        """, (name, ctype))

        log_event(name, 'creating', f'Iniciando creación de contenedor tipo {ctype}')

        if ctype == 'linux':
            # Crear contenedor Linux clonando datos del linux1
            container = dc.containers.run(
                image='raid1-ha-linux1',
                name=name,
                detach=True,
                network='raid1-ha_raid_net',
                environment={
                    'NODE_NAME': name,
                    'DB_HOST': DB_HOST,
                    'DB_PORT': str(DB_PORT),
                    'DB_NAME': DB_NAME,
                    'DB_USER': DB_USER,
                    'DB_PASS': DB_PASS,
                },
                labels={'raid.role': 'linux'}
            )
        else:
            # Crear contenedor DB
            container = dc.containers.run(
                image='raid1-ha-db1',
                name=name,
                detach=True,
                network='raid1-ha_raid_net',
                environment={
                    'POSTGRES_DB': DB_NAME,
                    'POSTGRES_USER': DB_USER,
                    'POSTGRES_PASSWORD': DB_PASS,
                    'POSTGRES_HOST_AUTH_METHOD': 'trust',
                    'NODE_NAME': name,
                },
                labels={'raid.role': 'db', 'raid.db_role': 'replica'}
            )

        build_end = time.time()
        build_seconds = round(build_end - build_start, 2)

        # Determinar rol para DB nueva
        db_role = None
        if ctype == 'db':
            existing_master = db_exec("""
                SELECT name FROM containers WHERE type='db' AND db_role='master' AND status='running'
            """, fetch=True)
            db_role = 'replica' if existing_master else 'master'

            # Verificar si debe ser mirror
            existing_mirror = db_exec("""
                SELECT name FROM containers WHERE type='db' AND db_role='mirror' AND status='running'
            """, fetch=True)
            if existing_master and not existing_mirror:
                db_role = 'mirror'

        db_exec("""
            UPDATE containers SET 
                container_id = %s,
                status = 'running',
                db_role = %s,
                build_end = NOW(),
                build_seconds = %s
            WHERE name = %s
        """, (container.id[:12], db_role, build_seconds, name))

        log_event(name, 'created',
                  f'Contenedor {ctype} creado exitosamente. Build: {build_seconds}s',
                  'creating', 'running')

        return jsonify({
            'success': True,
            'name': name,
            'type': ctype,
            'db_role': db_role,
            'build_seconds': build_seconds,
            'container_id': container.id[:12]
        })

    except Exception as e:
        build_seconds = round(time.time() - build_start, 2)
        db_exec("UPDATE containers SET status = 'stopped' WHERE name = %s", (name,))
        log_event(name, 'create_failed', str(e))
        return jsonify({'error': str(e)}), 500

@app.route('/api/containers/action', methods=['POST'])
def container_action():
    """Pausar, reanudar o eliminar un contenedor."""
    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({'error': 'JSON inválido'}), 400

    name = data.get('name')
    action = data.get('action')
    
    if not name or not action:
        return jsonify({'error': 'name y action requeridos'}), 400

    dc = get_docker_client()
    if not dc:
        return jsonify({'error': 'Docker no disponible'}), 500

    try:
        container = dc.containers.get(name)

        if action == 'pause':
            container.pause()
            db_exec("UPDATE containers SET status = 'paused' WHERE name = %s", (name,))
            log_event(name, 'paused', f'Contenedor pausado manualmente')

        elif action == 'unpause':
            container.unpause()
            db_exec("UPDATE containers SET status = 'running' WHERE name = %s", (name,))
            log_event(name, 'resumed', f'Contenedor reanudado')

        elif action == 'stop':
            container.stop()
            db_exec("UPDATE containers SET status = 'stopped' WHERE name = %s", (name,))
            log_event(name, 'stopped', f'Contenedor detenido')

        elif action == 'remove':
            try:
                container.stop(timeout=5)
            except:
                pass
            container.remove(force=True)
            db_exec("UPDATE containers SET status = 'removed' WHERE name = %s", (name,))
            log_event(name, 'removed', f'Contenedor eliminado permanentemente')

        # Verificar failover si aplica
        row = db_exec("SELECT type, db_role FROM containers WHERE name = %s", (name,), fetch=True)
        if row and row[0]['type'] == 'db' and action in ('pause', 'stop', 'remove'):
            threading.Thread(target=check_db_failover, args=(name, action), daemon=True).start()

        return jsonify({'success': True, 'name': name, 'action': action})

    except docker.errors.NotFound:
        db_exec("UPDATE containers SET status = 'removed' WHERE name = %s", (name,))
        log_event(name, 'removed', 'Contenedor no encontrado, marcado como eliminado')
        return jsonify({'success': True, 'name': name, 'action': 'removed'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ─── Query API ──────────────────────────────────────────────
@app.route('/api/containers', methods=['GET'])
def get_containers():
    rows = db_exec("""
        SELECT id, name, type, db_role, status, ip_address, 
               created_at, build_seconds, display_role
        FROM v_container_summary
    """, fetch=True)
    return jsonify([dict(r) for r in (rows or [])])

@app.route('/api/containers/all', methods=['GET'])
def get_all_containers():
    """Incluye removidos para historial."""
    rows = db_exec("""
        SELECT id, name, type, db_role, status, ip_address,
               created_at, build_start, build_end, build_seconds, updated_at
        FROM containers
        ORDER BY created_at DESC
    """, fetch=True)
    return jsonify([dict(r) for r in (rows or [])])

@app.route('/api/logs', methods=['GET'])
def get_logs():
    limit = request.args.get('limit', 100)
    rows = db_exec("""
        SELECT id, container_name, action, details, old_value, new_value, performed_at
        FROM system_logs
        ORDER BY performed_at DESC
        LIMIT %s
    """, (limit,), fetch=True)
    return jsonify([dict(r) for r in (rows or [])])

@app.route('/api/backups', methods=['GET'])
def get_backups():
    rows = db_exec("""
        SELECT id, source_db, target_db, backup_file, status, size_bytes, duration_seconds, executed_at
        FROM backups
        ORDER BY executed_at DESC
        LIMIT 50
    """, fetch=True)
    return jsonify([dict(r) for r in (rows or [])])

@app.route('/api/db-roles', methods=['GET'])
def get_db_roles():
    rows = db_exec("""
        SELECT id, trigger_event, trigger_container, old_master, new_master,
               old_mirror, new_mirror, changed_at, reason
        FROM db_role_changes
        ORDER BY changed_at DESC
        LIMIT 30
    """, fetch=True)
    return jsonify([dict(r) for r in (rows or [])])

@app.route('/api/stats', methods=['GET'])
def get_stats():
    containers = db_exec("""
        SELECT 
            COUNT(*) FILTER (WHERE status = 'running') as running,
            COUNT(*) FILTER (WHERE status = 'paused') as paused,
            COUNT(*) FILTER (WHERE status = 'stopped') as stopped,
            COUNT(*) FILTER (WHERE type = 'linux' AND status != 'removed') as linux_count,
            COUNT(*) FILTER (WHERE type = 'db' AND status != 'removed') as db_count
        FROM containers
        WHERE status != 'removed'
    """, fetch=True)

    backups_today = db_exec("""
        SELECT COUNT(*) as count, 
               COUNT(*) FILTER (WHERE status='success') as success
        FROM backups
        WHERE executed_at >= NOW() - INTERVAL '24 hours'
    """, fetch=True)

    return jsonify({
        'containers': dict(containers[0]) if containers else {},
        'backups_today': dict(backups_today[0]) if backups_today else {}
    })

@app.route('/api/backup/run', methods=['POST'])
def trigger_backup():
    threading.Thread(target=run_backup, daemon=True).start()
    return jsonify({'success': True, 'message': 'Backup iniciado'})

@app.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'time': datetime.now().isoformat()})

# ─── Scheduler ──────────────────────────────────────────────
def run_scheduler():
    schedule.every(2).hours.do(run_backup)
    schedule.every(15).seconds.do(sync_container_states)

    while True:
        schedule.run_pending()
        time.sleep(1)

# ─── Main ────────────────────────────────────────────────────
def start_background_services():
    print("🚀 RAID-1 HA Orchestrator iniciando...")

    for i in range(30):
        try:
            db_exec("SELECT 1")
            print("✅ DB conectada")
            break
        except Exception as e:
            print(f"Esperando DB... {i+1}/30: {e}")
            time.sleep(3)

    sync_container_states()

    sched_thread = threading.Thread(target=run_scheduler, daemon=True)
    sched_thread.start()

    log_event(
        'orchestrator',
        'started',
        'Orchestrator RAID-1 HA iniciado correctamente'
    )

start_background_services()