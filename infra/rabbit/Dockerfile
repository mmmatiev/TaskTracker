FROM rabbitmq:4.2.5
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*
COPY init.py /usr/local/bin/tracker-rabbit-init
ENTRYPOINT ["/usr/local/bin/tracker-rabbit-init"]
CMD ["rabbitmq-server"]
