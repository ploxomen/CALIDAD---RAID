#!/bin/bash
# ============================================================
# RAID-1 HA Management Script
# Uso: ./manage.sh [comando] [args]
# ============================================================

COMPOSE="docker compose"
ORCH_URL="http://localhost:4001"  # Si expones el orchestrator

show_help() {
cat << EOF
╔══════════════════════════════════════════════════════════╗
║           RAID-1 HA - Management Script                  ║
╚══════════════════════════════════════════════════════════╝

Uso: ./manage.sh <comando> [argumentos]

COMANDOS PRINCIPALES:
  up              Levantar todo el sistema
  down            Apagar todo el sistema
  status          Ver estado de todos los contenedores
  logs [nombre]   Ver logs de un contenedor (o todos)

CONTENEDORES:
  create-linux <nombre>   Crear nuevo nodo Linux
  create-db <nombre>      Crear nueva base de datos
  pause <nombre>          Pausar un contenedor
  unpause <nombre>        Reanudar un contenedor
  stop <nombre>           Detener un contenedor
  remove <nombre>         Eliminar un contenedor

BASE DE DATOS:
  db-status       Ver estado y roles de las DBs
  backup-now      Ejecutar backup manual
  db-logs         Ver logs de cambios de rol

DASHBOARD:
  open            Abrir el dashboard en el navegador

EOF
}

check_deps() {
  command -v docker >/dev/null 2>&1 || { echo "❌ Docker no instalado"; exit 1; }
  docker compose version >/dev/null 2>&1 || COMPOSE="docker-compose"
}

case "$1" in
  up)
    echo "🚀 Iniciando RAID-1 HA..."
    $COMPOSE up -d --build
    echo ""
    echo "✅ Sistema iniciado"
    echo "🌐 Dashboard: http://localhost:3000"
    ;;

  down)
    echo "🛑 Apagando sistema..."
    $COMPOSE down
    ;;

  status)
    echo "📊 Estado del sistema:"
    $COMPOSE ps
    echo ""
    echo "📋 Contenedores en DB:"
    docker exec db1 psql -U raid_user -d raid_db -c \
      "SELECT name, type, db_role, status, build_seconds FROM containers ORDER BY type, name;" 2>/dev/null || \
      echo "⚠️  DB no disponible"
    ;;

  create-linux)
    NAME=$2
    if [ -z "$NAME" ]; then echo "Uso: ./manage.sh create-linux <nombre>"; exit 1; fi
    echo "🖥️  Creando nodo Linux: $NAME"
    START=$(date +%s%N)
    docker run -d \
      --name "$NAME" \
      --network raid1-ha_raid_net \
      -e NODE_NAME="$NAME" \
      -e DB_HOST=db1 \
      -e DB_PORT=5432 \
      -e DB_NAME=raid_db \
      -e DB_USER=raid_user \
      -e DB_PASS=raid_pass \
      --label raid.role=linux \
      raid1-ha-linux1
    END=$(date +%s%N)
    DIFF=$(( (END - START) / 1000000 ))
    echo "✅ $NAME creado en ${DIFF}ms"
    ;;

  create-db)
    NAME=$2
    if [ -z "$NAME" ]; then echo "Uso: ./manage.sh create-db <nombre>"; exit 1; fi
    echo "🗄️  Creando base de datos: $NAME"
    docker run -d \
      --name "$NAME" \
      --network raid1-ha_raid_net \
      -e POSTGRES_DB=raid_db \
      -e POSTGRES_USER=raid_user \
      -e POSTGRES_PASSWORD=raid_pass \
      -e POSTGRES_HOST_AUTH_METHOD=trust \
      -e NODE_NAME="$NAME" \
      --label raid.role=db \
      raid1-ha-db1
    echo "✅ $NAME creado. El orchestrator detectará y asignará el rol automáticamente."
    ;;

  pause)
    NAME=$2
    if [ -z "$NAME" ]; then echo "Uso: ./manage.sh pause <nombre>"; exit 1; fi
    echo "⏸  Pausando $NAME..."
    docker pause "$NAME"
    docker exec db1 psql -U raid_user -d raid_db -c \
      "UPDATE containers SET status='paused' WHERE name='$NAME';" 2>/dev/null
    echo "✅ $NAME pausado"
    ;;

  unpause)
    NAME=$2
    if [ -z "$NAME" ]; then echo "Uso: ./manage.sh unpause <nombre>"; exit 1; fi
    echo "▶  Reanudando $NAME..."
    docker unpause "$NAME"
    docker exec db1 psql -U raid_user -d raid_db -c \
      "UPDATE containers SET status='running' WHERE name='$NAME';" 2>/dev/null
    echo "✅ $NAME reanudado"
    ;;

  stop)
    NAME=$2
    if [ -z "$NAME" ]; then echo "Uso: ./manage.sh stop <nombre>"; exit 1; fi
    echo "⏹  Deteniendo $NAME..."
    docker stop "$NAME"
    echo "✅ $NAME detenido"
    ;;

  remove)
    NAME=$2
    if [ -z "$NAME" ]; then echo "Uso: ./manage.sh remove <nombre>"; exit 1; fi
    echo "🗑  Eliminando $NAME..."
    docker stop "$NAME" 2>/dev/null; docker rm -f "$NAME" 2>/dev/null
    docker exec db1 psql -U raid_user -d raid_db -c \
      "UPDATE containers SET status='removed' WHERE name='$NAME';
       INSERT INTO system_logs(container_name,action,details) VALUES('$NAME','removed','Eliminado via manage.sh');" 2>/dev/null
    echo "✅ $NAME eliminado"
    ;;

  db-status)
    echo "🗄️  Estado de Bases de Datos:"
    docker exec db1 psql -U raid_user -d raid_db -c \
      "SELECT name, db_role, status FROM containers WHERE type='db' ORDER BY name;" 2>/dev/null || \
      echo "⚠️  DB1 no disponible, intentando DB2..."
      docker exec db2 psql -U raid_user -d raid_db -c \
        "SELECT name, db_role, status FROM containers WHERE type='db' ORDER BY name;" 2>/dev/null
    ;;

  backup-now)
    echo "💾 Ejecutando backup manual..."
    docker exec orchestrator curl -s -X POST http://localhost:4000/api/backup/run 2>/dev/null || \
      echo "⚠️  Orchestrator no disponible"
    ;;

  db-logs)
    echo "🔄 Cambios de rol de DB:"
    docker exec db1 psql -U raid_user -d raid_db -c \
      "SELECT trigger_event, trigger_container, old_master, new_master, old_mirror, new_mirror, changed_at 
       FROM db_role_changes ORDER BY changed_at DESC LIMIT 20;" 2>/dev/null
    ;;

  logs)
    NAME=$2
    if [ -z "$NAME" ]; then
      $COMPOSE logs -f
    else
      docker logs -f "$NAME"
    fi
    ;;

  open)
    URL="http://localhost:3000"
    echo "🌐 Abriendo $URL"
    if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL"
    elif command -v open >/dev/null 2>&1; then open "$URL"
    else echo "Abre manualmente: $URL"
    fi
    ;;

  *)
    show_help
    ;;
esac
