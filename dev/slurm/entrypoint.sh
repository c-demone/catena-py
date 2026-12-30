#!/bin/bash
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
# Start munge, slurmctld, slurmd and slurmrestd in one container (or on one
# Linux host). Keys are created on first start and kept in /etc/slurm.
#
#   SLURM_CPUS        CPUs Slurm may hand out (default: 2)
#   SLURM_MEMORY_MB   memory Slurm may hand out (default: 1536)
#   SLURM_REST_PORT   slurmrestd port (default: 6820)
#   CATENA_USER       account jobs run as (default: catena, uid 1000)
#   SLURM_ACCOUNTING  1 (default): run slurmdbd with MariaDB, so sacct and the
#                     REST accounting endpoints work; 0: no database (~150 MB less)
set -euo pipefail

CPUS="${SLURM_CPUS:-2}"
MEMORY_MB="${SLURM_MEMORY_MB:-1536}"
PORT="${SLURM_REST_PORT:-6820}"
USER_NAME="${CATENA_USER:-catena}"
ACCOUNTING="${SLURM_ACCOUNTING:-1}"
HOST="$(hostname -s)"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log() { printf '\033[36m›\033[0m %s\n' "$*"; }

# on any failure, show why before the container exits
on_error() {
  log "startup failed (line $1); last Slurm log lines:"
  tail -n 25 /var/log/slurm/*.log 2>/dev/null || true
}
trap 'on_error $LINENO' ERR

# --- cgroup v2 (Docker Desktop, recent Linux) ----------------------------------
# slurmd's cgroup/v2 plugin needs a writable system.slice and the controllers
# delegated from the container's root cgroup. A cgroup that hands controllers
# to children can't hold processes itself, so move ours into init/ first (the
# same steps docker-in-docker uses). Needs `privileged: true`.
if [ -f /sys/fs/cgroup/cgroup.controllers ] && [ ! -d /sys/fs/cgroup/system.slice ]; then
  mkdir -p /sys/fs/cgroup/init
  xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs 2>/dev/null || true
  sed -e 's/ / +/g' -e 's/^/+/' < /sys/fs/cgroup/cgroup.controllers \
    > /sys/fs/cgroup/cgroup.subtree_control
  mkdir -p /sys/fs/cgroup/system.slice
fi

# --- accounts -----------------------------------------------------------------
id slurm >/dev/null 2>&1 || useradd --system --no-create-home slurm
id slurmrest >/dev/null 2>&1 || useradd --system --no-create-home slurmrest
id "$USER_NAME" >/dev/null 2>&1 || useradd --create-home --uid 1000 --shell /bin/bash "$USER_NAME" 2>/dev/null \
  || useradd --create-home --shell /bin/bash "$USER_NAME"
# the home volume is created by Docker as root: give it to the user, and make
# ~/catena, the work_dir for running catena from outside the container
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
chown "$USER_NAME:$USER_NAME" "$USER_HOME"
runuser -u "$USER_NAME" -- mkdir -p "$USER_HOME/catena"
# people for a team server to run jobs as (catena-enterprise's Compose has the same
# users in Keycloak); each gets ~/catena, the dev profile's work_dir
TEAM_USERS="${TEAM_USERS-alice bob}"
for u in $TEAM_USERS; do
  id "$u" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$u"
  runuser -u "$u" -- mkdir -p "/home/$u/catena" "/home/$u/.ssh"
  chmod 700 "/home/$u/.ssh"
done

# --- keys ---------------------------------------------------------------------
mkdir -p /etc/slurm /var/spool/slurmctld /var/spool/slurmd /var/log/slurm /run/munge
if [ ! -s /etc/munge/munge.key ]; then
  log "creating munge key"
  dd if=/dev/urandom bs=1 count=1024 of=/etc/munge/munge.key status=none
fi
chown munge:munge /etc/munge/munge.key /run/munge && chmod 400 /etc/munge/munge.key
if [ ! -s /etc/slurm/jwt_hs256.key ]; then
  log "creating JWT key"
  dd if=/dev/urandom bs=32 count=1 of=/etc/slurm/jwt_hs256.key status=none
fi
chown slurm:slurm /etc/slurm/jwt_hs256.key && chmod 600 /etc/slurm/jwt_hs256.key

# --- config -------------------------------------------------------------------
if [ "$ACCOUNTING" = "1" ]; then
  ACCT_LINES="AccountingStorageType=accounting_storage/slurmdbd\nAccountingStorageHost=localhost\nJobAcctGatherFrequency=5"
  ACCT_GATHER="jobacct_gather/linux"
  REST_PLUGINS="openapi/slurmctld,openapi/slurmdbd"
else
  ACCT_LINES="# no accounting database (SLURM_ACCOUNTING=0)"
  ACCT_GATHER="jobacct_gather/none"
  REST_PLUGINS="openapi/slurmctld"
fi
sed -e "s/@HOST@/${HOST}/g" -e "s/@CPUS@/${CPUS}/" -e "s/@MEMORY_MB@/${MEMORY_MB}/" \
    -e "s|@ACCT_GATHER@|${ACCT_GATHER}|" -e "s|@ACCOUNTING@|${ACCT_LINES}|" \
  "$HERE/slurm.conf.template" > /etc/slurm/slurm.conf
cp "$HERE/cgroup.conf" /etc/slurm/cgroup.conf
chown -R slurm:slurm /var/spool/slurmctld /var/log/slurm

# --- daemons ------------------------------------------------------------------
log "starting munged"
runuser -u munge -- /usr/sbin/munged --force
if [ "$ACCOUNTING" = "1" ]; then
  log "starting MariaDB and slurmdbd"
  mkdir -p /run/mysqld && chown mysql:mysql /run/mysqld
  # small footprint: the accounting database is tiny
  printf '[mysqld]\ninnodb_buffer_pool_size=32M\nperformance_schema=OFF\n' \
    > /etc/mysql/mariadb.conf.d/99-catena.cnf
  [ -d /var/lib/mysql/mysql ] || mariadb-install-db --user=mysql >/dev/null
  runuser -u mysql -- /usr/sbin/mariadbd --skip-networking=0 --bind-address=127.0.0.1 \
    >/var/log/slurm/mariadb.log 2>&1 &
  for _ in $(seq 1 30); do mariadb -e 'select 1' >/dev/null 2>&1 && break; sleep 1; done
  mariadb -e "CREATE DATABASE IF NOT EXISTS slurm_acct_db;
    CREATE USER IF NOT EXISTS 'slurm'@'localhost' IDENTIFIED BY 'catena-dev-only';
    GRANT ALL ON slurm_acct_db.* TO 'slurm'@'localhost';"
  sed '/^#/d' "$HERE/slurmdbd.conf.template" > /etc/slurm/slurmdbd.conf
  chown slurm:slurm /etc/slurm/slurmdbd.conf && chmod 600 /etc/slurm/slurmdbd.conf
  /usr/sbin/slurmdbd
  for _ in $(seq 1 30); do sacctmgr -n list cluster >/dev/null 2>&1 && break; sleep 1; done
  sacctmgr -i add cluster catena-dev >/dev/null 2>&1 || true
  sacctmgr -i add account default Cluster=catena-dev >/dev/null 2>&1 || true
  sacctmgr -i add user "$USER_NAME" Account=default >/dev/null 2>&1 || true
  for u in $TEAM_USERS; do sacctmgr -i add user "$u" Account=default >/dev/null 2>&1 || true; done
  sacctmgr -i add user root Account=default >/dev/null 2>&1 || true
fi
log "starting slurmctld"
/usr/sbin/slurmctld
log "starting slurmd (${CPUS} CPUs, ${MEMORY_MB} MB)"
/usr/sbin/slurmd
log "starting slurmrestd on port ${PORT}"
# Started again if it stops, as systemd's Restart=on-failure does on a real cluster:
# slurmrestd 23.11 can crash when a client drops a connection mid-request (found by
# the test plan's E1 kill-client fault), and a dead slurmrestd would fail every later
# test instead of the one that broke it. Each restart is logged.
(
  while true; do
    SLURM_JWT=daemon runuser -u slurmrest -- /usr/sbin/slurmrestd -a rest_auth/jwt -s "$REST_PLUGINS" "0.0.0.0:${PORT}"
    echo "entrypoint: slurmrestd exited with status $?, starting it again in 1 s"
    sleep 1
  done
) >>/var/log/slurm/slurmrestd.log 2>&1 &

for _ in $(seq 1 30); do
  if scontrol ping >/dev/null 2>&1 && sinfo -h -o %T 2>/dev/null | grep -qE "idle|mix"; then break; fi
  sleep 1
done
sinfo

# install catena from the mounted repository (compose sets CATENA_SETUP=1)
if [ "${CATENA_SETUP:-0}" = "1" ] && [ -f /data/pyproject.toml ]; then
  "$HERE/setup-catena.sh" /data || log "catena install failed: run $HERE/setup-catena.sh /data to retry"
fi

# ssh for reading files from the host (ssh_files: catena@127.0.0.1 -p 2222): keys only.
# Public keys in dev/slurm/ssh/*.pub are added for the catena user at every start.
if [ "${SSH_SERVER:-1}" = "1" ] && [ -x /usr/sbin/sshd ]; then
  mkdir -p /run/sshd "/home/${USER_NAME}/.ssh"
  ssh-keygen -A >/dev/null 2>&1
  cat > /etc/ssh/sshd_config.d/catena.conf <<'SSHD'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
SSHD
  touch "/home/${USER_NAME}/.ssh/authorized_keys"
  for key in /data/dev/slurm/ssh/*.pub; do   # the repository mount
    [ -f "$key" ] && ! grep -qF "$(cat "$key")" "/home/${USER_NAME}/.ssh/authorized_keys" \
      && cat "$key" >> "/home/${USER_NAME}/.ssh/authorized_keys"
  done
  chown -R "${USER_NAME}:${USER_NAME}" "/home/${USER_NAME}/.ssh"
  chmod 700 "/home/${USER_NAME}/.ssh" && chmod 600 "/home/${USER_NAME}/.ssh/authorized_keys"
  /usr/sbin/sshd && log "sshd on port 22 (host: 127.0.0.1:2222), keys from dev/slurm/ssh/*.pub"
fi

log "ready: jobs run as '${USER_NAME}'; token with: scontrol token username=${USER_NAME}"

# keep the container in the foreground unless told not to
if [ "${1:-}" != "--no-wait" ]; then
  exec tail -F /var/log/slurm/slurmctld.log /var/log/slurm/slurmd.log /var/log/slurm/slurmrestd.log \
    $( [ "$ACCOUNTING" = "1" ] && echo /var/log/slurm/slurmdbd.log )
fi
