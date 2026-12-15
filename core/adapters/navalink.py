import json
import random

import yaml

from .base import Adapter
from .. import broker, loaders, repo
from ..config import MAX_TOPICS_PER_CONNECTOR
from ..schema import infer
from mock_sources import navalink as src

SQL_TYPES = {"INTEGER": "BIGINT", "DECIMAL(18,2)": "DECIMAL(18,2)", "DATE": "DATE", "TIMESTAMP": "TIMESTAMP"}


class NavalinkAdapter(Adapter):
    source, pattern, label = "NAVALINK", "CDC_KAFKA", "Navalink · SQL Server → Debezium → Kafka"
    load_types = ["CDC"]

    def discover(self):
        live = self.onboarded()
        return [{"name": t["table"], "description": f"{t['schema']}.{t['table']}", "schema": t["schema"],
                 "row_count": t["row_count"], "available": True, "onboarded": t["table"] in live}
                for t in src.list_tables()]

    def sample(self, obj):
        schema = src.schema_of(obj)
        return src.sample(obj), {"schema": schema, "table": obj, "row_count": src.row_count(obj),
                                 "topic": src.topic_for(schema, obj)}

    def propose_schema(self, obj, df, meta):
        cols = src.columns(obj)
        rows = infer(df, next(n for n, _, pk in cols if pk), {n.upper(): SQL_TYPES.get(t.upper()) for n, t, _ in cols})
        return rows

    def schedule_options(self):
        return ["Continuous (CDC stream)"]

    def extra_config(self, req):
        m = req["meta"]
        return {"cdc": {"database": "NAVALINK", "schema": m["schema"], "table": m["table"]},
                "kafka": {"topic": m["topic"], "partitions": 3, "replication_factor": 3}}

    def _all_objects(self, req):
        """Every Navalink object already on main, plus this request — in onboarding order."""
        docs = [yaml.safe_load(repo.read_main(p)) for p in repo.list_main("config/navalink/") if p.endswith(".yml")]
        docs = [d for d in docs if d["object_name"] != req["object"]] + [self.config_doc(req)]
        return sorted(docs, key=lambda d: d["request_id"])

    def extra_files(self, req, cfg):
        objs = self._all_objects(req)
        topic = cfg["kafka"]["topic"]
        source = {"name": "navalink-sqlserver-cdc", "config": {
            "connector.class": "io.debezium.connector.sqlserver.SqlServerConnector",
            "database.hostname": "${secrets:navalink/host}", "database.user": "${secrets:navalink/user}",
            "database.password": "${secrets:navalink/password}", "database.names": "NAVALINK",
            "topic.prefix": src.TOPIC_PREFIX,
            "table.include.list": ",".join(f"{o['cdc']['schema']}.{o['cdc']['table']}" for o in objs),
            "decimal.handling.mode": "string", "time.precision.mode": "connect",
            "converters": "timestampConverter",
            "timestampConverter.type": "oryanmoshe.kafka.connect.util.TimestampConverter",
            "key.converter": "io.confluent.connect.avro.AvroConverter",
            "value.converter": "io.confluent.connect.avro.AvroConverter",
            "value.converter.schema.registry.url": "${secrets:schema-registry/url}"}}
        files = {"connectors/debezium/navalink-source.json": json.dumps(source, indent=2),
                 f"topics/{topic}.yml": yaml.safe_dump({"name": topic, "partitions": 3, "replication_factor": 3,
                                                        "config": {"cleanup.policy": "delete",
                                                                   "retention.ms": 604800000}}, sort_keys=False)}
        for i in range(0, len(objs), MAX_TOPICS_PER_CONNECTOR):
            chunk = objs[i:i + MAX_TOPICS_PER_CONNECTOR]
            n = i // MAX_TOPICS_PER_CONNECTOR + 1
            files[f"connectors/sink/navalink-sink-{n:02d}.json"] = json.dumps({
                "name": f"navalink-snowflake-sink-{n:02d}", "config": {
                    "connector.class": "com.snowflake.kafka.connector.SnowflakeSinkConnector",
                    "topics": ",".join(o["kafka"]["topic"] for o in chunk),
                    "snowflake.topic2table.map": ",".join(
                        f"{o['kafka']['topic']}:{self.key(o['object_name']).upper()}" for o in chunk),
                    "snowflake.database.name": "RAW", "snowflake.schema.name": "NAVALINK",
                    "snowflake.ingestion.method": "SNOWPIPE_STREAMING", "snowflake.enable.schematization": "true",
                    "errors.tolerance": "all", "errors.deadletterqueue.topic.name": loaders.DLQ}}, indent=2)
        return files

    def on_publish(self, cfg):
        table, topic = cfg["cdc"]["table"], cfg["kafka"]["topic"]
        ticket = f"CHG-{random.randint(100000, 999999)}"
        broker.create_topic(topic)
        snap = src.enable_cdc(table)
        return [f"DBA change {ticket} raised for DEV/ACC/PROD — CDC enabled on {cfg['cdc']['schema']}.{table} (DEV)",
                f"Kafka topic {topic} created from topics/{topic}.yml",
                "Debezium + Snowflake sink connector configs applied from main",
                f"Debezium initial snapshot: {snap} events published to {topic}"]

    def add_source_column(self, obj, name):
        src.add_column(obj, name)
        src.generate_changes(obj, 3)

    def run(self, key):
        return loaders.consume_stream(key)
