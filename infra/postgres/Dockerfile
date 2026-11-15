FROM postgres:17.6-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv \
    && python3 -m venv /opt/patroni \
    && /opt/patroni/bin/pip install --no-cache-dir "patroni[etcd3,psycopg3]==4.1.5" "psycopg[binary]==3.2.9" \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/lib/postgresql/data/pgdata && chown -R postgres:postgres /var/lib/postgresql/data
RUN chmod 0700 /var/lib/postgresql/data/pgdata
ENV PATH="/opt/patroni/bin:${PATH}"
USER postgres
ENTRYPOINT ["patroni", "/etc/patroni.yml"]
