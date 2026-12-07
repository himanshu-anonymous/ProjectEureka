# PROJECT EUREKA — PRODUCTION DEPLOYMENT & OPERATIONS RUNBOOK
**Document Identifier:** `EUREKA-RUNBOOK-2026-001`  
**Date:** 2026-11-03  
**Target Host:** Linux Mint 22.3 (Ubuntu 24.04 noble LTS base)  
**Author:** Lead Backend Architect & Deployment Engineer  
**Security Level:** OPERATIONAL PROCEDURE — RESTRICTED TO AUTHORIZED OPERATORS  

---

## 1. PRE-DEPLOYMENT PRE-FLIGHT CHECKLIST

Before executing commands on the target server, verify that the following requirements are met:

- [ ] Target host is accessible via authorized SSH key (no password authentication).
- [ ] Operating system verified as Linux Mint 22.3 / Ubuntu 24.04 LTS (`lsb_release -a`).
- [ ] Cloudflare Tunnel daemon (`cloudflared`) installed and authenticated.
- [ ] User has `sudo` root administrative privileges.
- [ ] Production secrets file `/etc/eureka/backend.env` prepared in secure offline storage.
- [ ] Pre-deployment database backup strategy verified.

---

## 2. STEP-BY-STEP DEPLOYMENT PROCEDURE

### Step 1 — System User & Directories
Create dedicated unprivileged service account:
```bash
sudo useradd -r -s /bin/false -d /opt/eureka -m eureka
sudo usermod -aG eureka eureka

# Create required application directories
sudo mkdir -p /opt/eureka/backend
sudo mkdir -p /var/log/eureka
sudo mkdir -p /etc/eureka

# Set ownership
sudo chown -R eureka:eureka /opt/eureka
sudo chown -R eureka:eureka /var/log/eureka
sudo chown -R root:eureka /etc/eureka
sudo chmod 750 /var/log/eureka
sudo chmod 750 /etc/eureka
```

### Step 2 — Storage Mounting (Two 1 TB Disks)
> [!CAUTION]
> Execute this step ONLY during the authorized physical server configuration phase. Verify disk serials with `lsblk -o NAME,SIZE,TYPE,MOUNTPOINTS,SERIAL,FSTYPE` before running formatting commands!

1. Format and mount Disk 1 for PostgreSQL 16:
   ```bash
   sudo mkfs.ext4 -L EUREKA_PGDATA /dev/disk/by-id/<DISK1_SERIAL>
   sudo mkdir -p /mnt/data/postgres
   echo "LABEL=EUREKA_PGDATA /mnt/data/postgres ext4 defaults,noatime,nodiratime,commit=60 0 2" | sudo tee -a /etc/fstab
   sudo mount /mnt/data/postgres
   sudo chown -R postgres:postgres /mnt/data/postgres
   sudo chmod 700 /mnt/data/postgres
   ```
2. Format and mount Disk 2 for Backups and WAL:
   ```bash
   sudo mkfs.ext4 -L EUREKA_BACKUPS /dev/disk/by-id/<DISK2_SERIAL>
   sudo mkdir -p /mnt/backups/eureka
   echo "LABEL=EUREKA_BACKUPS /mnt/backups/eureka ext4 defaults,noatime 0 2" | sudo tee -a /etc/fstab
   sudo mount /mnt/backups/eureka
   sudo chown -R postgres:eureka /mnt/backups/eureka
   sudo chmod 770 /mnt/backups/eureka
   ```

### Step 3 — Service Dependencies (PostgreSQL 16, Redis, Neo4j)
1. Install PostgreSQL 16 & Redis:
   ```bash
   sudo apt-get update
   sudo apt-get install -y postgresql-16 postgresql-contrib redis-server curl git libpq5
   ```
2. Initialize and configure PostgreSQL:
   ```bash
   sudo -u postgres psql -c "CREATE USER eureka_user WITH PASSWORD '<STRONG_SECURE_PASSWORD>';"
   sudo -u postgres psql -c "CREATE DATABASE eureka_master OWNER eureka_user;"
   sudo -u postgres psql -d eureka_master -c "CREATE EXTENSION IF NOT EXISTS pg_trgm;"
   sudo -u postgres psql -d eureka_master -c "CREATE EXTENSION IF NOT EXISTS btree_gin;"
   ```
3. Start Redis:
   ```bash
   sudo systemctl enable --now redis-server
   ```

### Step 4 — Application Code & Python Environment
1. Deploy application repository:
   ```bash
   sudo -u eureka git clone -b chore/database-migration-preparation <REPO_URL> /opt/eureka/backend
   cd /opt/eureka/backend
   ```
2. Install `uv` and virtual environment:
   ```bash
   sudo -u eureka curl -LsSf https://astral.sh/uv/install.sh | sh
   sudo -u eureka /opt/eureka/.cargo/bin/uv venv /opt/eureka/backend/.venv --python 3.12
   sudo -u eureka /opt/eureka/.cargo/bin/uv pip install --no-cache -r requirements.txt
   ```

### Step 5 — Production Environment Configuration
Install `/etc/eureka/backend.env`:
```bash
sudo install -m 600 -o eureka -g eureka /path/to/secured/backend.env /etc/eureka/backend.env
```
Ensure key variables are populated (names only):
- `ENVIRONMENT=production`
- `DATABASE_URL=postgresql+asyncpg://eureka_user:<PASSWORD>@127.0.0.1:5432/eureka_master`
- `NEO4J_URI=bolt://127.0.0.1:7687`
- `REDIS_URL=redis://127.0.0.1:6379/0`
- `JWT_SECRET_KEY=<32-BYTE-HEX>`
- `ALLOW_SQLITE_FALLBACK=False`

### Step 6 — Database Migration Execution
Apply all migrations to head:
```bash
sudo -u eureka -i bash << 'EOF'
cd /opt/eureka/backend
set -a
source /etc/eureka/backend.env
set +a
export PYTHONPATH=/opt/eureka/backend/src:/opt/eureka/backend
/opt/eureka/backend/.venv/bin/alembic -c alembic.ini upgrade head
EOF
```

### Step 7 — Systemd Service Installation & Activation
1. Copy systemd units from `/opt/eureka/backend/docs/deployment/systemd/` (or create as specified in `SERVER_DEPLOYMENT_PLAN.md`):
   ```bash
   sudo cp /opt/eureka/backend/docs/deployment/systemd/*.service /etc/systemd/system/
   sudo systemctl daemon-reload
   ```
2. Enable and start all backend services:
   ```bash
   sudo systemctl enable --now eureka-api.service
   sudo systemctl enable --now eureka-celery.service
   sudo systemctl enable --now eureka-beat.service
   ```

### Step 8 — Post-Deployment Verification
1. Test API health endpoint:
   ```bash
   curl -s http://127.0.0.1:8000/health | jq .
   ```
   *Expected output:* `status: "healthy"` (or `"degraded"` if external graph is initializing), with `postgresql_16: "online"`.
2. Verify Celery workers are active:
   ```bash
   sudo -u eureka /opt/eureka/backend/.venv/bin/celery -A eureka.core.celery_app status
   ```
3. Test Cloudflare Tunnel routing:
   ```bash
   curl -I https://api.eureka.dgipr.gov.in/health
   ```

---

## 3. ROLLBACK RUNBOOK

### Scenario A — Application Code Rollback (No Schema Change)
1. Stop services:
   ```bash
   sudo systemctl stop eureka-api.service eureka-celery.service eureka-beat.service
   ```
2. Revert Git commit:
   ```bash
   cd /opt/eureka/backend
   sudo -u eureka git checkout <PREVIOUS_KNOWN_GOOD_COMMIT>
   sudo -u eureka /opt/eureka/.cargo/bin/uv pip install --no-cache -r requirements.txt
   ```
3. Restart services:
   ```bash
   sudo systemctl start eureka-api.service eureka-celery.service eureka-beat.service
   ```

### Scenario B — Database Schema Rollback (Safe Zero-Drop Default)
1. Execute safe Alembic downgrade:
   ```bash
   cd /opt/eureka/backend
   source /etc/eureka/backend.env
   /opt/eureka/backend/.venv/bin/alembic -c alembic.ini downgrade -1
   ```
   *Safety Guarantee:* Under EUREKA-DESIGN-2026-004, no tables or columns are dropped without an out-of-band cryptographic token. All pre-existing objects remain preserved.

### Scenario C — Full Disaster Recovery from Backup
1. Stop all services accessing the database:
   ```bash
   sudo systemctl stop eureka-api.service eureka-celery.service eureka-beat.service
   ```
2. Drop corrupted database and recreate:
   ```bash
   sudo -u postgres dropdb eureka_master
   sudo -u postgres createdb -O eureka_user eureka_master
   ```
3. Restore from latest verified dump:
   ```bash
   sudo -u postgres pg_restore -U eureka_user -d eureka_master -v /mnt/backups/eureka/daily/<LATEST_BACKUP>.dump
   ```
4. Restart services:
   ```bash
   sudo systemctl start eureka-api.service eureka-celery.service eureka-beat.service
   ```

---

## 4. TROUBLESHOOTING GUIDE

| Issue | Symptom | Root Cause | Solution |
|---|---|---|---|
| PostgreSQL Connection Refused | `OperationalError: connection to server at localhost:5432 failed` | PostgreSQL service stopped or wrong port | Run `sudo systemctl status postgresql` and verify port in `/etc/eureka/backend.env`. |
| Migration Deadlock | Alembic downgrade hangs during index drop or token reservation | Conflicting DDL lock on active connection | Phase 2.3D fix eliminates this; verify that code is running the latest `migration_ownership.py` with `statement_timeout = 5000ms`. |
| Celery Tasks Not Processing | Tasks remain in Redis queue without completion | Workers not subscribed to queue | Check `eureka-celery.service` logs (`journalctl -u eureka-celery -f`) and verify `-Q` argument includes all 5 queues. |
| Out of Disk Space | `No space left on device` during database writes | System disk full due to unrotated logs or WAL build-up | Verify WAL archiving to `/mnt/backups/eureka` and check logrotate status (`sudo logrotate -v -f /etc/logrotate.d/eureka`). |
| Incompatible Database Dialect | `ValueError: SQLite DATABASE_URL is strictly prohibited in production` | Pydantic safety validator detected invalid URL scheme in production | Update `/etc/eureka/backend.env` with valid `postgresql+asyncpg://` connection string. |
