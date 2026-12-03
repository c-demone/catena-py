# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
# catena test cluster: Slurm 23.11 (Ubuntu 24.04 packages) with slurmctld,
# slurmd and slurmrestd in one small container. No database: accounting
# (sacct, resource usage) arrives with catena v0.4.0.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      slurmctld slurmd slurmrestd slurm-client slurm-wlm-jwt-plugin munge \
      python3 python3-venv python3-pip \
      ca-certificates curl file procps less \
 && rm -rf /var/lib/apt/lists/*

COPY slurm.conf.template cgroup.conf entrypoint.sh setup-catena.sh /opt/catena-dev/
RUN chmod +x /opt/catena-dev/*.sh \
 && echo 'export PATH=/opt/catena/bin:$PATH' > /etc/profile.d/catena.sh

EXPOSE 6820
ENTRYPOINT ["/opt/catena-dev/entrypoint.sh"]
