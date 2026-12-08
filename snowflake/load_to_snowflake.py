"""Publish blinded Databricks generator outputs into Snowflake source tables.

This is transport only. It cannot read the restricted truth schema and contains
no identity-resolution logic.
"""

import snowflake.connector
import base64
from cryptography.hazmat.primitives import serialization
from pyspark.dbutils import DBUtils
from pyspark.sql import SparkSession


spark = SparkSession.builder.getOrCreate()
dbutils = DBUtils(spark)

secret_scope = "larkhaven-snowflake"
pem = dbutils.secrets.get(secret_scope, "private-key-pkcs8")
sf_options = {
    # Serverless enforces its connector option allowlist; use the documented
    # host option rather than the legacy sfUrl alias.
    "host": "na70146.ap-southeast-2.snowflakecomputing.com",
    "sfUser": "DATABRICKS_FEDERATION_SVC",
    "pem_private_key": pem,
    "sfDatabase": "LARKHAVEN_SOURCE",
    "sfWarehouse": "LARKHAVEN_DEMO_WH",
    "sfRole": "LARKHAVEN_SOURCE_OWNER",
    "truncate_table": "on",
}

tables = (
    ("larkhaven_identity_demo.source.source_identity_records", "IDENTITY", "SOURCE_IDENTITY_RECORDS_LANDING", "SOURCE_IDENTITY_RECORDS"),
    ("larkhaven_identity_demo.source.bookings_reservations", "BOOKINGS", "RESERVATIONS_LANDING", "RESERVATIONS"),
    ("larkhaven_identity_demo.source.ordering_orders", "ORDERING", "ORDERS_LANDING", "ORDERS"),
    ("larkhaven_identity_demo.source.ticketing_tickets", "TICKETING", "TICKETS_LANDING", "TICKETS"),
    ("larkhaven_identity_demo.source.events_bookings", "EVENTS", "EVENT_BOOKINGS_LANDING", "EVENT_BOOKINGS"),
    ("larkhaven_identity_demo.source.pos_transactions", "POS", "TRANSACTIONS_LANDING", "TRANSACTIONS"),
    ("larkhaven_identity_demo.source.tokenized_payment_events", "PAYMENTS", "TOKEN_EVENTS_LANDING", "TOKEN_EVENTS"),
)

for source_table, target_schema, landing_table, _ in tables:
    (spark.read.table(source_table).write.format("snowflake")
        .options(**sf_options)
        .option("sfSchema", target_schema)
        .option("dbtable", landing_table)
        .mode("overwrite")
        .save())


def private_key_der(pem_text: str) -> bytes:
    normalized = pem_text.strip().replace("\\n", "\n")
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


# Serverless deliberately disallows the connector's postactions option. Use the
# Snowflake Python connector after every landing write succeeds, and refresh all
# published Iceberg tables in one transaction. The service role has only DML on
# these blinded source tables; it cannot access Databricks truth or resolver data.
connection = snowflake.connector.connect(
    account="na70146",
    host="na70146.ap-southeast-2.snowflakecomputing.com",
    user="DATABRICKS_FEDERATION_SVC",
    private_key=private_key_der(pem),
    role="LARKHAVEN_SOURCE_OWNER",
    warehouse="LARKHAVEN_DEMO_WH",
    database="LARKHAVEN_SOURCE",
    session_parameters={"QUERY_TAG": "larkhaven-source-iceberg-publication"},
)
try:
    cursor = connection.cursor()
    cursor.execute("BEGIN")
    for _, target_schema, landing_table, published_table in tables:
        cursor.execute(f"DELETE FROM {target_schema}.{published_table}")
        cursor.execute(
            f"INSERT INTO {target_schema}.{published_table} "
            f"SELECT * FROM {target_schema}.{landing_table}"
        )
    cursor.execute("COMMIT")
except Exception:
    connection.rollback()
    raise
finally:
    connection.close()
