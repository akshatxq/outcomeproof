-- OutcomeProof Docker PostgreSQL Initialization Script
-- Automatically executed on container first boot by /docker-entrypoint-initdb.d/
CREATE DATABASE outcomeproof_test;
GRANT ALL PRIVILEGES ON DATABASE outcomeproof_test TO outcomeproof;
