"""Query Databricks Gold from Snowflake and append a release attestation."""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone

import snowflake.connector
from cryptography.hazmat.primitives import serialization
from pyspark.dbutils import DBUtils
from pyspark.sql import SparkSession
from pyspark.sql.types import (
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prediction-version", required=True)
    parser.add_argument("--account", default="na70146")
    parser.add_argument(
        "--host", default="na70146.ap-southeast-2.snowflakecomputing.com"
    )
    parser.add_argument("--user", default="DATABRICKS_FEDERATION_SVC")
    parser.add_argument("--role", default="LARKHAVEN_GOLD_READER")
    parser.add_argument("--warehouse", default="LARKHAVEN_DEMO_WH")
    parser.add_argument("--database", default="LARKHAVEN_DATABRICKS_GOLD")
    parser.add_argument("--schema", default="GOLD")
    parser.add_argument("--secret-scope", default="larkhaven-snowflake")
    parser.add_argument("--secret-key", default="private-key-pkcs8")
    parser.add_argument(
        "--attestation-table",
        default="larkhaven_identity_demo.evaluation.interoperability_attestations",
    )
    return parser.parse_args()


def private_key_der(pem: str) -> bytes:
    normalized = pem.strip().replace("\\n", "\n")
    if "-----BEGIN" in normalized:
        key = serialization.load_pem_private_key(
            normalized.encode("utf-8"), password=None
        )
    else:
        key = serialization.load_der_private_key(
            base64.b64decode(normalized), password=None
        )
    return key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def main() -> None:
    args = arguments()
    spark = SparkSession.getActiveSession() or SparkSession.builder.getOrCreate()
    dbutils = DBUtils(spark)
    pem = dbutils.secrets.get(scope=args.secret_scope, key=args.secret_key)

    connection = snowflake.connector.connect(
        account=args.account,
        host=args.host,
        user=args.user,
        private_key=private_key_der(pem),
        role=args.role,
        warehouse=args.warehouse,
        database=args.database,
        schema=args.schema,
        session_parameters={"QUERY_TAG": "larkhaven-databricks-gold-release-gate"},
    )
    try:
        cursor = connection.cursor()
        cursor.execute(
            f"""
            SELECT
              CURRENT_ROLE(),
              (SELECT COUNT(*) FROM {args.database}.{args.schema}.CUSTOMER_IDENTITY_LINKS),
              (SELECT COUNT(*) FROM {args.database}.{args.schema}.CUSTOMER_MASTER),
              (SELECT TO_VARCHAR(HASH_AGG(*)) FROM {args.database}.{args.schema}.CUSTOMER_MASTER)
            """
        )
        reader_role, link_count, customer_count, gold_hash = cursor.fetchone()
        query_id = cursor.sfqid
    finally:
        connection.close()

    table = args.attestation_table
    spark.sql(
        f"""
        CREATE TABLE IF NOT EXISTS {table} (
          prediction_version STRING NOT NULL,
          consumer_system STRING NOT NULL,
          status STRING NOT NULL,
          external_query_id STRING NOT NULL,
          reader_role STRING NOT NULL,
          gold_object_count BIGINT NOT NULL,
          observed_row_count BIGINT NOT NULL,
          gold_content_hash STRING NOT NULL,
          verified_at TIMESTAMP NOT NULL
        ) USING DELTA
        """
    )
    schema = StructType(
        [
            StructField("prediction_version", StringType(), False),
            StructField("consumer_system", StringType(), False),
            StructField("status", StringType(), False),
            StructField("external_query_id", StringType(), False),
            StructField("reader_role", StringType(), False),
            StructField("gold_object_count", LongType(), False),
            StructField("observed_row_count", LongType(), False),
            StructField("gold_content_hash", StringType(), False),
            StructField("verified_at", TimestampType(), False),
        ]
    )
    spark.createDataFrame(
        [
            (
                args.prediction_version,
                "SNOWFLAKE",
                "PASSED",
                query_id,
                reader_role,
                3,
                int(link_count),
                str(gold_hash),
                datetime.now(timezone.utc),
            )
        ],
        schema,
    ).write.mode("append").saveAsTable(table)
    print(
        {
            "query_id": query_id,
            "reader_role": reader_role,
            "identity_links": int(link_count),
            "customers": int(customer_count),
            "gold_hash": str(gold_hash),
        }
    )


if __name__ == "__main__":
    main()
