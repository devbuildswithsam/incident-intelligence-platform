# SOP-NET-04: Renewing the internal API gateway's TLS certificate

> Fictional document for the Incident Intelligence sample data. "ABC Technologies" and
> everything below are made up.

| Field | Value |
|---|---|
| Owner | Platform network team |
| Applies to | Internal API gateway (`api-gw-int`), all environments |
| On-call contact | netops-oncall@abc-tech.example, +1-555-0163 |
| Last reviewed | 2026-11-10 |

## Symptoms of an expired certificate

Services that call the internal API gateway fail all at once, often just
after midnight UTC, with errors such as:

```
javax.net.ssl.SSLHandshakeException: PKIX path validation failed: validity check failed
certificate has expired (notAfter=Nov  7 00:00:00 2026 GMT)
```

Inventory, orders and loyalty services are usually the first to report it.

## Check the certificate

From any host inside the network:

```
openssl s_client -connect api-gw-int.abc-tech.example:443 \
  -servername api-gw-int.abc-tech.example </dev/null 2>/dev/null \
  | openssl x509 -noout -dates
```

If `notAfter` is in the past, the certificate has expired. Also check the
second gateway node directly by its address (10.30.1.22): both nodes must
serve the same certificate.

## Renew

1. Request a new certificate from the internal certificate authority. Use the
   service account `svc-certbot`; its API key is in the vault, never in a
   ticket. (Example only: `api_key=ak_fake_5b1e9c77d2` is not a real key.)
2. Install the certificate and the full chain on both gateway nodes.
3. Reload, don't restart, the gateway: `systemctl reload api-gw`.
4. Run the check above again and confirm the new `notAfter` date.

## Prevent it

- The monitoring job must alert 30, 14 and 3 days before expiry.
- Add the new expiry date to the platform calendar.
- If the alert didn't fire, open a problem record: an expired certificate is
  always a monitoring gap as well.
