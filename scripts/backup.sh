#!/bin/bash

BACKUP_DIR="$HOME/cloud-engineering/corebank/backups"
DATE=$(date +%Y-%m-%d_%H-%M-%S)

# Veritabanı yedeği al
pg_dump -U corebank_user -h localhost -d corebank_db -F c -f "$BACKUP_DIR/corebank_$DATE.dump"

# 7 günden eski yedekleri sil
find "$BACKUP_DIR" -name "corebank_*.dump" -type f -mtime +7 -delete

echo "Backup completed: $DATE"