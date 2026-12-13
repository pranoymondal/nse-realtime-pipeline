# Stage 1: download Kafka + the Snowflake connector + Bouncy Castle FIPS jars (key-pair auth)
FROM curlimages/curl:8.11.1 AS download
ARG KAFKA_VERSION=4.1.1
ARG SCALA_VERSION=2.13
ARG SNOWFLAKE_CONNECTOR_VERSION=4.3.1
ARG BC_FIPS_VERSION=2.1.0
ARG BCPKIX_FIPS_VERSION=2.1.8
WORKDIR /dl
RUN curl -fsSL https://archive.apache.org/dist/kafka/${KAFKA_VERSION}/kafka_${SCALA_VERSION}-${KAFKA_VERSION}.tgz -o kafka.tgz \
 && mkdir -p plugins/snowflake && cd plugins/snowflake \
 && curl -fsSLO https://repo1.maven.org/maven2/com/snowflake/snowflake-kafka-connector/${SNOWFLAKE_CONNECTOR_VERSION}/snowflake-kafka-connector-${SNOWFLAKE_CONNECTOR_VERSION}.jar \
 && curl -fsSLO https://repo1.maven.org/maven2/org/bouncycastle/bc-fips/${BC_FIPS_VERSION}/bc-fips-${BC_FIPS_VERSION}.jar \
 && curl -fsSLO https://repo1.maven.org/maven2/org/bouncycastle/bcpkix-fips/${BCPKIX_FIPS_VERSION}/bcpkix-fips-${BCPKIX_FIPS_VERSION}.jar

# Stage 2: Ubuntu-based Java image (glibc + libgcc, needed by the connector's native library)
FROM eclipse-temurin:21-jre
ARG KAFKA_VERSION=4.1.1
ARG SCALA_VERSION=2.13
COPY --from=download /dl/kafka.tgz /tmp/kafka.tgz
RUN tar -xzf /tmp/kafka.tgz -C /opt \
 && mv /opt/kafka_${SCALA_VERSION}-${KAFKA_VERSION} /opt/kafka \
 && rm /tmp/kafka.tgz \
 && useradd --create-home kafka
COPY --from=download /dl/plugins /opt/connectors
COPY connect-distributed.properties /opt/kafka/config/connect-worker.properties
RUN chown -R kafka:kafka /opt/kafka
USER kafka
EXPOSE 8083
CMD ["/opt/kafka/bin/connect-distributed.sh", "/opt/kafka/config/connect-worker.properties"]