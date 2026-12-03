FROM postgres:16-alpine

COPY scripts/ /usr/local/bin/
RUN chmod +x /usr/local/bin/backup.sh /usr/local/bin/restore.sh /usr/local/bin/prune.sh
