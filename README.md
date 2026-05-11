# RAID-1 HA — Sistema de Alta Disponibilidad con Docker

Sistema completo que simula un RAID-1 con alta disponibilidad usando contenedores Docker, PostgreSQL y un dashboard web en tiempo real.

## 🏗 Arquitectura

```
┌─────────────────────────────────────────────────────────┐
│                    RAID-1 HA SYSTEM                     │
│                                                         │
│  ┌──────────┐   ┌──────────┐   ┌──────────────────┐   │
│  │  linux1  │   │  linux2  │   │   linux3..N      │   │
│  │ 172.20.0 │   │ 172.20.0 │   │  (dinámicos)     │   │
│  │   .20    │   │   .21    │   │                  │   │
│  └────┬─────┘   └────┬─────┘   └────┬─────────────┘   │
│       │              │              │                   │
│       └──────────────┴──────────────┘                   │
│                       │  registra en DB                  │
│  ┌────────────────────▼────────────────────────────┐    │
│  │              RAID_NET (172.20.0.0/24)           │    │
│  └────────────────────────────────────────────────-┘    │
│       │                    │              │              │
│  ┌────▼────┐          ┌────▼────┐    ┌───▼──────────┐  │
│  │   db1   │◄─backup─►│   db2   │    │  db3..N      │  │
│  │ MASTER  │          │ MIRROR  │    │  (replicas)  │  │
│  │ :5432   │          │ :5432   │    │              │  │
│  └────┬────┘          └─────────┘    └──────────────┘  │
│       │                                                  │
│  ┌────▼──────────┐   ┌────────────┐                     │
│  │  Orchestrator │   │  Dashboard │                     │
│  │  :4000 (API)  │   │  :3000     │                     │
│  │  - Backups    │   │  - Web UI  │                     │
│  │  - Failover   │   │  - Charts  │                     │
│  │  - Monitoring │   │  - Logs    │                     │
│  └───────────────┘   └────────────┘                     │
│                                                         │
│  ┌─────────────────────────────────────────────────┐   │
│  │            shared_drive (volume)                │   │
│  │            backups SQL archivados               │   │
│  └─────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────┘
```

## 🚀 Inicio Rápido

### Requisitos
- Docker 24+
- Docker Compose v2
- 2GB RAM mínimo

### Levantar el sistema
```bash
chmod +x manage.sh
./manage.sh up
```

El dashboard estará en: **http://localhost:3000**

---

## 📋 Funcionalidades Implementadas

### ✅ Requisitos

| Funcionalidad | Estado |
|---|---|
| Al crear Linux N → registra en DB con tiempos de build | ✅ |
| DB espejo con backups cada 2 horas | ✅ |
| Backup enviado al shared_drive | ✅ |
| Dashboard con estado de cada contenedor | ✅ |
| Pausa/eliminación registrada en DB y visible en dashboard | ✅ |
| Log de todas las operaciones con fecha/hora | ✅ |

### ✅ Deseables (Failover Automático)

| Funcionalidad | Estado |
|---|---|
| Si DB master cae → mirror se promueve a master | ✅ |
| Si hay DB adicional → se asigna como nuevo mirror | ✅ |
| Backup se redirige automáticamente al nuevo master | ✅ |
| Si solo queda 1 DB activa → se convierte en master | ✅ |
| Historial de cambios de rol en DB y dashboard | ✅ |

---

## 🛠 Gestión con manage.sh

```bash
# Ver estado general
./manage.sh status

# Crear contenedores
./manage.sh create-linux linux3
./manage.sh create-db db3

# Controlar contenedores  
./manage.sh pause linux1
./manage.sh unpause linux1
./manage.sh stop db3
./manage.sh remove linux3

# Base de datos
./manage.sh db-status
./manage.sh backup-now
./manage.sh db-logs

# Logs en tiempo real
./manage.sh logs db1
./manage.sh logs          # todos

# Abrir dashboard
./manage.sh open
```

---

## 🗄 Esquema de Base de Datos

### Tablas Principales

**`containers`** — Registro de todos los contenedores
```sql
id, container_id, name, type, db_role, status,
ip_address, created_at, build_start, build_end, build_seconds
```

**`system_logs`** — Log del sistema
```sql
id, container_name, action, details, old_value, new_value, performed_at
```

**`backups`** — Historial de backups
```sql
id, source_db, target_db, backup_file, status, size_bytes, duration_seconds, executed_at
```

**`db_role_changes`** — Cambios de rol automáticos
```sql
id, trigger_event, trigger_container, old_master, new_master, old_mirror, new_mirror, changed_at, reason
```

---

## 🔄 Lógica de Failover

```
Estado inicial:  db1 (master)  db2 (mirror)  db3 (replica)

Escenario 1: db1 se pausa/elimina
→ db2 se promueve a MASTER
→ db3 se promueve a MIRROR
→ Backup ahora corre de db2 → db3

Escenario 2: db2 (mirror) se pausa/elimina
→ db3 se promueve a MIRROR
→ db1 sigue siendo MASTER

Escenario 3: Solo hay 2 DBs y la master cae
→ La mirror restante se convierte en MASTER
→ Sin mirror hasta que se cree una nueva DB
```

---

## 🌐 API REST (Orchestrator :4000)

```
GET  /api/containers       — Lista contenedores activos
GET  /api/containers/all   — Todos (incluye removidos)
GET  /api/logs             — Log del sistema
GET  /api/backups          — Historial de backups
GET  /api/db-roles         — Cambios de rol
GET  /api/stats            — Estadísticas generales
POST /api/containers/create — Crear contenedor
POST /api/containers/action — Pausar/reanudar/eliminar
POST /api/backup/run        — Backup manual
```

---

## 📊 Dashboard

El dashboard en **http://localhost:3000** incluye:

- **Panel de estadísticas** — Activos, pausados, Linux, DBs
- **Gráfico de estado** (donut chart)
- **Gráfico de build times** (bar chart)
- **Grid de contenedores** con estado en tiempo real
- **Panel de creación** con barra de progreso y timer
- **Log completo** con filtros y colores por acción
- **Panel de DBs** con topología y cambios de rol
- **Historial de backups** con tamaños y duración
- **Auto-refresh** cada 15 segundos

---

## ⚙️ Configuración

Variables de entorno en `docker-compose.yml`:

```yaml
DB_HOST: db1
DB_PORT: 5432
DB_NAME: raid_db
DB_USER: raid_user
DB_PASS: raid_pass
```

Para Google Drive compartido, montar el volumen `shared_drive` en una carpeta sincronizada con `rclone` o Google Drive for Desktop.
