-- Demo-only network policy. Refresh the VPN range if the presenter egress changes.
-- Databricks ranges are the published AWS ap-southeast-2 outbound prefixes as
-- of 2026-09-15: https://www.databricks.com/networking/v1/ip-ranges.json
USE ROLE ACCOUNTADMIN;

CREATE NETWORK POLICY IF NOT EXISTS LARKHAVEN_DEMO_ACCESS
  ALLOWED_IP_LIST = (
    '75.125.239.0/24',
    '13.237.96.217/32',
    '3.26.4.0/28',
    '3.27.139.0/24'
  )
  COMMENT = 'Larkhaven demo: Databricks corporate VPN and Databricks Sydney outbound';

ALTER ACCOUNT SET NETWORK_POLICY = LARKHAVEN_DEMO_ACCESS;
