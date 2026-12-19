# SOP-PAY-07: Payment gateway database connection pool exhaustion

> Fictional document for the Incident Intelligence sample data. "ABC Technologies" and
> everything below are made up.

| Field | Value |
|---|---|
| Owner | Payments platform team |
| Applies to | payment-gateway (production and staging) |
| On-call contact | payments-oncall@abc-tech.example, +1-555-0117 |
| Last reviewed | 2026-11-02 |

## When to use this SOP

Use it when card payments time out at the tills or online and the
payment-gateway log shows messages like these:

```
WARN  c.a.payments.PoolMonitor - db-pool usage 100% (20/20 active, 31 waiting)
ERROR c.a.payments.TransactionRepository - Could not get JDBC connection: db-pool - Connection is not available, request timed out after 30000ms
```

The usual cause is that every connection in the gateway's pool (20 by
default) is busy during the evening peak, so new requests wait and time out.
A slow database query can cause the same symptom, because each connection is
held for longer.

## Checks

### 1. Confirm the pool is full

1. Open the payment-gateway log for the last 30 minutes.
2. Search for `db-pool usage`. Values of 100% with requests waiting confirm it.
3. Check the transaction failure rate on the payments dashboard. Above 5% is a
   P1 incident; below that, P2.

### 2. Rule out a slow database

1. On the orders database primary (`ord-db-01`, 10.20.4.15), list the longest
   running queries:

   ```sql
   SELECT pid, now() - query_start AS running_for, left(query, 80)
   FROM pg_stat_activity
   WHERE state = 'active'
   ORDER BY running_for DESC
   LIMIT 10;
   ```

2. If a single query has run for minutes, follow SOP-DB-02 (slow queries)
   instead: a bigger pool will not help.

### 3. Check the acquirer

Timeouts to the card acquirer also hold connections open. If the log shows
`Authorisation ... timed out` before the pool fills up, check the acquirer
status page first.

## Mitigation

1. Raise the pool size for the evening peak. The value lives in the gateway
   configuration (`db.pool.max-size`). The config API needs the deployment
   token, for example:

   ```
   curl -X PATCH https://config.abc-tech.example/api/payment-gateway \
     -H "Authorization: Bearer tok_fake_3Hq8Lm2Vx9Rt5Kp1" \
     -d '{"db.pool.max-size": 40}'
   ```

2. Restart the gateway pods one at a time, so the tills always have a
   gateway to talk to.
3. Watch `db-pool usage` for 15 minutes. It should stay below 80%.

Never raise the pool above 60: the orders database allows 200 connections in
total, shared with the order and inventory services.

## Afterwards

- Add the timeline and the pool numbers to the incident.
- Record the validated resolution in Incident Intelligence, so the next engineer finds it.
- If the pool was raised, open a change request to make the new size
  permanent, with capacity numbers from the database team
  (db-team@abc-tech.example).
