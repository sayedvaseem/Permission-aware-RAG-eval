The platform runs as eight services behind an API gateway. Events flow through Kafka, and Postgres is the system of record for accounts and billing.

Today everything runs in a single region. The Q4 plan is to move to multi-region active-passive, with Postgres logical replication and a 15 minute recovery time objective.

The biggest risk is the billing service, which still uses a shared database schema with the accounts service. We plan to split the schema before the multi-region migration begins.
