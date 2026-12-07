# PROJECT EUREKA — PRODUCTION SERVER DEPLOYMENT PLAN
**Document Identifier:** `EUREKA-DEPLOY-PLAN-2026-001`  
**Date:** 2026-11-03  
**Target Host:** Linux Mint 22.3 (Ubuntu 24.04 noble LTS base)  
**Role:** Lead Backend Architect & Deployment Engineer  
**Status:** DESIGN ONLY — READY FOR CONTROLLED EXECUTION PHASE  

---

## 1. SERVER ARCHITECTURE & CAPACITY OVERVIEW

```mermaid
flowchart TD
    subgraph External Network
        PublicUser["Public Web Clients / DGIPR Users"]
        PublicUser -->|HTTPS :443| CFEdge["Cloudflare Edge Network"]
    end

    subgraph Linux Mint 22.3 Server
        CFTunnel["Cloudflare Tunnel (cloudflared)"]
        CFEdge -->|Encrypted Tunnel Wire| CFTunnel

        subgraph Local Host Loopback :127.0.0.1
            CFTunnel -->|HTTP :8000| Uvicorn["FastAPI (Uvicorn 4 Workers)"]
        end

        subgraph System Services
            Uvicorn -->|Unix Socket / Localhost| PG[("PostgreSQL 16")]
            Uvicorn -->|Bolt :7687| N4J[("Neo4j 5.18 Graph")]
            Uvicorn -->|TCP :6379| Redis[("Redis 7 In-Memory")]
            CeleryW["Celery Distributed Workers"] --> Redis
            CeleryB["Celery Beat Periodic Scheduler"] --> Redis
            CeleryW --> PG
            CeleryW --> N4J
        end

        subgraph Storage Architecture
            NVMe["Primary NVMe Root Volume (/opt/eureka)"]
            Disk1["Disk 1: 1 TB Dedicated PG Data (/mnt/data/postgres)"]
            Disk2["Disk 2: 1 TB Dedicated Backups & WAL (/mnt/backups/eureka)"]
        end

        PG --> Disk1
        PG -.->|WAL Archives & pg_dump| Disk2
    end
```

### Hardware & Resource Allocation
- **Operating System:** Linux Mint 22.3 Virginia (Kernel 6.8+, Ubuntu 24.04 LTS base).
- **CPU / Core Management:** 8+ CPU threads. 4 dedicated to Uvicorn async workers, 4 dedicated to Celery task queues.
- **System Memory:** 32 GB RAM (allocated: 8 GB PostgreSQL shared buffers, 4 GB Neo4j heap, 2 GB Redis cache, 10 GB Application workers/ML, 8 GB OS page cache).
- **Physical Disks:**
  - **Primary NVMe (System Disk):** Host OS, system binaries, application code repository (`/opt/eureka`), and Python virtual environment.
  - **Secondary 1 TB Disk (Unmounted in this phase):** Designated for high-IOPS PostgreSQL 16 cluster storage (`/mnt/data/postgres`).
  - **Tertiary 1 TB Disk (Unmounted in this phase):** Designated for continuous WAL archiving, daily database snapshots, and application logs (`/mnt/backups/eureka`).

---

## 2. APPLICATION RUNTIME & PROCESS MANAGEMENT

The backend services will be managed as native systemd units under a dedicated unprivileged system account (`eureka`).

### 1. User & Group Creation
```bash
sudo useradd -r -s /bin/false -d /opt/eureka -m eureka
sudo usermod -aG eureka eureka
```

### 2. Runtime Python Environment
- Python 3.12 managed via `uv` at `/opt/eureka/backend/.venv`.
- Fast, reproducible dependency installation:
  ```bash
  cd /opt/eureka/backend
  uv venv .venv --python 3.12
  uv pip install --no-cache -r requirements.txt
  ```

### 3. Systemd Service Unit: `eureka-api.service`
Location: `/etc/systemd/system/eureka-api.service`
```ini
[Unit]
Description=Project EUREKA FastAPI Application Service
After=network.target postgresql.service redis-server.service
Wants=postgresql.service redis-server.service

[Service]
Type=exec
User=eureka
Group=eureka
WorkingDirectory=/opt/eureka/backend
EnvironmentFile=/etc/eureka/backend.env
Environment=PYTHONPATH=/opt/eureka/backend/src:/opt/eureka/backend
ExecStart=/opt/eureka/backend/.venv/bin/uvicorn eureka.api.main:app \
    --host 127.0.0.1 \
    --port 8000 \
    --workers 4 \
    --lifespan on \
    --access-log \
    --log-config /opt/eureka/backend/logging.conf
Restart=always
RestartSec=5s
LimitNOFILE=65536
StandardOutput=append:/var/log/eureka/api.log
StandardError=append:/var/log/eureka/api-error.log

[Install]
WantedBy=multi-user.target
```

### 4. Systemd Service Unit: `eureka-celery.service`
Location: `/etc/systemd/system/eureka-celery.service`
```ini
[Unit]
Description=Project EUREKA Distributed Celery Workers
After=network.target redis-server.service postgresql.service
Wants=redis-server.service

[Service]
Type=exec
User=eureka
Group=eureka
WorkingDirectory=/opt/eureka/backend
EnvironmentFile=/etc/eureka/backend.env
Environment=PYTHONPATH=/opt/eureka/backend/src:/opt/eureka/backend
ExecStart=/opt/eureka/backend/.venv/bin/celery -A eureka.core.celery_app worker \
    --loglevel=INFO \
    --concurrency=4 \
    -Q default,quad_ingestion,irf_binding,processor,outbox \
    -n eureka_worker_1@%%h
Restart=always
RestartSec=10s
LimitNOFILE=65536
StandardOutput=append:/var/log/eureka/celery.log
StandardError=append:/var/log/eureka/celery-error.log

[Install]
WantedBy=multi-user.target
```

### 5. Systemd Service Unit: `eureka-beat.service`
Location: `/etc/systemd/system/eureka-beat.service`
```ini
[Unit]
Description=Project EUREKA Celery Periodic Scheduler (Beat)
After=network.target redis-server.service eureka-celery.service
Wants=redis-server.service

[Service]
Type=exec
User=eureka
Group=eureka
WorkingDirectory=/opt/eureka/backend
EnvironmentFile=/etc/eureka/backend.env
Environment=PYTHONPATH=/opt/eureka/backend/src:/opt/eureka/backend
ExecStart=/opt/eureka/backend/.venv/bin/celery -A eureka.core.celery_app beat \
    --loglevel=INFO \
    --schedule=/opt/eureka/celerybeat-schedule.db
Restart=always
RestartSec=10s
StandardOutput=append:/var/log/eureka/celery-beat.log
StandardError=append:/var/log/eureka/celery-beat-error.log

[Install]
WantedBy=multi-user.target
```

---

## 3. POSTGRESQL 16 DEPLOYMENT & TUNING

### Configuration Guidelines (`postgresql.conf`)
- `shared_buffers = 8GB` (25% of 32 GB RAM)
- `work_mem = 64MB`
- `maintenance_work_mem = 2GB`
- `effective_cache_size = 20GB`
- `max_connections = 150`
- `checkpoint_completion_target = 0.9`
- `wal_buffers = 64MB`
- `default_statistics_target = 100`
- `random_page_cost = 1.1` (optimized for NVMe / solid state)
- `effective_io_concurrency = 200`
- `wal_level = replica`
- `archive_mode = on`
- `archive_command = 'test ! -f /mnt/backups/eureka/wal/%f && cp %p /mnt/backups/eureka/wal/%f'`

### Authentication & Access Control (`pg_hba.conf`)
- Strict local socket or loopback access only:
  ```
  # TYPE  DATABASE        USER            ADDRESS                 METHOD
  local   all             postgres                                peer
  local   eureka_master   eureka_user                             scram-sha-256
  host    eureka_master   eureka_user     127.0.0.1/32            scram-sha-256
  host    eureka_master   eureka_user     ::1/128                 scram-sha-256
  ```

---

## 4. STORAGE LAYOUT & THE TWO 1 TB UNMOUNTED DISKS

> [!IMPORTANT]
> The two additional 1 TB physical disks are currently unmounted. They must **never** be formatted, partitioned, or mounted during planning or code verification. The following layout represents the target architecture for the authorized server provisioning phase.

### Target Partitioning & Mount Plan
1. **Disk 1 (Dedicated Database IOPS):**
   - Device: `/dev/disk/by-id/...` (or designated device node)
   - Filesystem: `ext4` with `noatime,nodiratime,commit=60`
   - Mount Point: `/mnt/data/postgres`
   - Purpose: PostgreSQL 16 cluster data directory (`PGDATA=/mnt/data/postgres/16/main`). Isolates write-heavy database I/O from operating system operations.
2. **Disk 2 (Dedicated Backups & WAL Archives):**
   - Device: `/dev/disk/by-id/...`
   - Filesystem: `ext4` with `noatime`
   - Mount Point: `/mnt/backups/eureka`
   - Purpose: Continuous WAL archiving, daily automated `pg_dump` logical backups, weekly `pg_basebackup` physical snapshots, and telemetry ledgers.

---

## 5. NETWORK SECURITY & CLOUDFLARE TUNNEL ACCESS

### Firewall Exposure (UFW)
Zero public listening ports will be exposed on public interfaces:
```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
# Allow SSH ONLY from internal management subnet (or via Cloudflare Access)
sudo ufw allow from 10.0.0.0/8 to any port 22 proto tcp
sudo ufw enable
```

### Ingress Architecture: Cloudflare Tunnel (`cloudflared`)
- `cloudflared` daemon runs locally as a system service.
- Ingress rule routes incoming traffic destined for `api.eureka.dgipr.gov.in` directly to `http://127.0.0.1:8000`.
- TLS termination happens on the Cloudflare edge; mutual TLS or authenticated headers can be validated by the API if required.
- Configuration snippet (`/etc/cloudflared/config.yml`):
  ```yaml
  tunnel: <tunnel-uuid>
  credentials-file: /etc/cloudflared/<tunnel-uuid>.json

  ingress:
    - hostname: api.eureka.dgipr.gov.in
      service: http://127.0.0.1:8000
    - service: http_status:404
  ```

---

## 6. ENVIRONMENT & SECRET MANAGEMENT

1. **Permissions:** Secrets reside in `/etc/eureka/backend.env` with ownership `eureka:eureka` and file mode `0600` (`chmod 600`).
2. **Exclusion from Source Control:** Never placed in Git, never committed, never exposed in logs or test output.
3. **Key Material Isolation:** `EUREKA_DOWNGRADE_SIGNING_KEY` is kept in an offline air-gapped vault or key management system (KMS), and provided only as an ephemeral environment override during authorized maintenance windows.

---

## 7. BACKUP STORAGE & RECOVERY DESIGN

### Automated Daily Backup Script (`/opt/eureka/scripts/backup_postgres.sh`)
```bash
#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="/mnt/backups/eureka/daily"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="${BACKUP_DIR}/eureka_master_${TIMESTAMP}.dump"

mkdir -p "${BACKUP_DIR}"
# Custom format with compression (-Fc)
pg_dump -U eureka_user -h 127.0.0.1 -Fc -b -v -f "${BACKUP_FILE}" eureka_master

# Retain 14 days of local daily backups
find "${BACKUP_DIR}" -type f -name "*.dump" -mtime +14 -delete
```

### Recovery Verification Procedure
- Monthly automated restore verification in an isolated container/database (`eureka_restore_test`) to validate backup integrity and RTO/RPO targets.

---

## 8. MONITORING & LOG ROTATION

### Log Directory Setup
```bash
sudo mkdir -p /var/log/eureka
sudo chown -R eureka:eureka /var/log/eureka
sudo chmod 750 /var/log/eureka
```

### Logrotate Configuration (`/etc/logrotate.d/eureka`)
```
/var/log/eureka/*.log {
    daily
    missingok
    rotate 14
    compress
    delaycompress
    notifempty
    create 0640 eureka eureka
    sharedscripts
    postrotate
        systemctl kill -s HUP eureka-api.service >/dev/null 2>&1 || true
    endscript
}
```

---

## 9. DATABASE MIGRATION & ZERO-DROP ROLLBACK PROCEDURE

### Standard Forward Migration
1. Take pre-migration snapshot: `pg_dump -Fc eureka_master > /mnt/backups/eureka/pre_migration.dump`.
2. Stop active workers: `sudo systemctl stop eureka-celery.service eureka-beat.service`.
3. Apply migrations: `alembic -c alembic.ini upgrade head`.
4. Restart application and workers: `sudo systemctl restart eureka-api.service eureka-celery.service eureka-beat.service`.
5. Verify health: `curl -f http://127.0.0.1:8000/health`.

### Standard Rollback Procedure (Zero-Drop)
1. Run rollback: `alembic -c alembic.ini downgrade -1`.
2. Because no out-of-band token is present, the Zero-Drop default policy engages: all domain tables, columns, and indexes remain preserved. Reverted ownership claims reactivate prior claims without data loss.
