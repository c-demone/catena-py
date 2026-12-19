# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
# catena test cluster: Slurm from Ubuntu packages, with slurmctld, slurmd and
# slurmrestd in one small container. No database: accounting (sacct, resource
# usage) arrives with catena v0.4.0.
#   ubuntu:24.04  Slurm 23.11, REST API v0.0.40 (default)
#   ubuntu:26.04  Slurm 25.11, REST API v0.0.42+
ARG BASE=ubuntu:24.04
FROM ${BASE}

ENV DEBIAN_FRONTEND=noninteractive
# Ubuntu's mirrors are sometimes mid-sync (wrong index sizes, 404s): retry the
# whole update + install a few times before giving up
RUN echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-retries \
 && for attempt in 1 2 3 4; do \
      apt-get update \
      && apt-get install -y --no-install-recommends \
           slurmctld slurmd slurmrestd slurm-client slurm-wlm-jwt-plugin munge \
           slurmdbd mariadb-server \
           python3 python3-venv python3-pip \
           ca-certificates curl file procps less openssh-server \
      && break; \
      [ "$attempt" = 4 ] && exit 1; \
      echo "apt failed (attempt $attempt), retrying in 60 s"; rm -rf /var/lib/apt/lists/*; sleep 60; \
    done \
 && rm -rf /var/lib/apt/lists/*

COPY slurm.conf.template slurmdbd.conf.template cgroup.conf entrypoint.sh setup-catena.sh /opt/catena-dev/
RUN chmod +x /opt/catena-dev/*.sh \
 && echo 'export PATH=/opt/catena/bin:$PATH' > /etc/profile.d/catena.sh

EXPOSE 6820
ENTRYPOINT ["/opt/catena-dev/entrypoint.sh"]
