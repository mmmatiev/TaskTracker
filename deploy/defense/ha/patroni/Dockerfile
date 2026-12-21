FROM postgres:17.6-bookworm@sha256:f3bd19c606e442c3d7bdfa8002e03fe260a1023351e0ea4598032022b68dd6e3
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-pip python3-psycopg2 \
 && pip3 install --break-system-packages --no-cache-dir 'patroni[etcd3]==4.0.6' \
 && rm -rf /var/lib/apt/lists/*
