-- ============================================================
-- RAID-1 HA System - Database Schema
-- ============================================================

-- Tabla de contenedores registrados
CREATE TABLE IF NOT EXISTS containers (
    id SERIAL PRIMARY KEY,
    container_id VARCHAR(64) UNIQUE,
    name VARCHAR(100) NOT NULL UNIQUE,
    type VARCHAR(20) NOT NULL CHECK (type IN ('linux', 'db')),
    db_role VARCHAR(20) CHECK (db_role IN ('master', 'mirror', 'replica', NULL)),
    status VARCHAR(20) NOT NULL DEFAULT 'creating' 
        CHECK (status IN ('creating', 'running', 'paused', 'stopped', 'removed')),
    ip_address VARCHAR(15),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    build_start TIMESTAMP WITH TIME ZONE,
    build_end TIMESTAMP WITH TIME ZONE,
    build_seconds NUMERIC(10,2),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Tabla de logs del sistema
CREATE TABLE IF NOT EXISTS system_logs (
    id SERIAL PRIMARY KEY,
    container_name VARCHAR(100),
    action VARCHAR(50) NOT NULL,
    details TEXT,
    old_value VARCHAR(100),
    new_value VARCHAR(100),
    performed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Tabla de backups realizados
CREATE TABLE IF NOT EXISTS backups (
    id SERIAL PRIMARY KEY,
    source_db VARCHAR(100) NOT NULL,
    target_db VARCHAR(100) NOT NULL,
    backup_file VARCHAR(255),
    status VARCHAR(20) DEFAULT 'success' CHECK (status IN ('success', 'failed')),
    size_bytes BIGINT,
    duration_seconds NUMERIC(10,2),
    executed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Tabla de cambios de roles DB (para deseable de failover)
CREATE TABLE IF NOT EXISTS db_role_changes (
    id SERIAL PRIMARY KEY,
    trigger_event VARCHAR(50) NOT NULL,
    trigger_container VARCHAR(100),
    old_master VARCHAR(100),
    new_master VARCHAR(100),
    old_mirror VARCHAR(100),
    new_mirror VARCHAR(100),
    changed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    reason TEXT
);

-- Tabla de métricas de nodos Linux (replicación)
CREATE TABLE IF NOT EXISTS linux_sync_events (
    id SERIAL PRIMARY KEY,
    source_node VARCHAR(100) NOT NULL,
    target_node VARCHAR(100) NOT NULL,
    files_copied INTEGER DEFAULT 0,
    size_bytes BIGINT DEFAULT 0,
    duration_seconds NUMERIC(10,2),
    status VARCHAR(20) DEFAULT 'success',
    synced_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Insertar registros iniciales de contenedores conocidos
INSERT INTO containers (name, type, db_role, status, build_start, build_end, build_seconds)
VALUES 
  ('db1', 'db', 'master', 'running', NOW() - INTERVAL '5 seconds', NOW(), 5),
  ('db2', 'db', 'mirror', 'running', NOW() - INTERVAL '4 seconds', NOW(), 4)
ON CONFLICT (name) DO NOTHING;

INSERT INTO system_logs (container_name, action, details)
VALUES 
  ('db1', 'created', 'Base de datos principal inicializada'),
  ('db2', 'created', 'Base de datos espejo inicializada');

-- Vista útil para el dashboard
CREATE OR REPLACE VIEW v_container_summary AS
SELECT 
    c.id,
    c.name,
    c.type,
    c.db_role,
    c.status,
    c.ip_address,
    c.created_at,
    c.build_seconds,
    CASE 
        WHEN c.type = 'db' AND c.db_role = 'master' THEN 'DB Master'
        WHEN c.type = 'db' AND c.db_role = 'mirror' THEN 'DB Mirror'
        WHEN c.type = 'db' THEN 'DB Replica'
        ELSE 'Linux Node'
    END AS display_role
FROM containers c
WHERE c.status != 'removed'
ORDER BY c.type DESC, c.db_role ASC NULLS LAST, c.name ASC;

-- Función para registrar log automáticamente
CREATE OR REPLACE FUNCTION log_container_change()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.status != NEW.status THEN
        INSERT INTO system_logs (container_name, action, details, old_value, new_value)
        VALUES (NEW.name, 
                CASE NEW.status
                    WHEN 'paused' THEN 'paused'
                    WHEN 'stopped' THEN 'stopped'
                    WHEN 'removed' THEN 'removed'
                    WHEN 'running' THEN 'resumed'
                    ELSE 'status_change'
                END,
                'Estado cambiado de ' || OLD.status || ' a ' || NEW.status,
                OLD.status, NEW.status);
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.db_role IS DISTINCT FROM NEW.db_role THEN
        INSERT INTO system_logs (container_name, action, details, old_value, new_value)
        VALUES (NEW.name, 'role_change',
                'Rol de DB cambiado de ' || COALESCE(OLD.db_role,'none') || ' a ' || COALESCE(NEW.db_role,'none'),
                OLD.db_role, NEW.db_role);
    END IF;
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_container_changes
    BEFORE UPDATE ON containers
    FOR EACH ROW EXECUTE FUNCTION log_container_change();
