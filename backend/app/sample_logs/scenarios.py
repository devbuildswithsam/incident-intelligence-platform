"""The failure planted in each sample incident's logs.

One `Scenario` per incident in sample_data/incidents/incidents.json. Its
`plant` function adds the events that tell the story: warning signs before the
incident, the failure itself (marked `key=True`: the evidence lines an
investigation should find) and, for resolved incidents, the fix.

Minutes are relative to the incident's `started_at` (negative = before). The
generator adds the background noise around these events.

`root_cause` and `signature` are written to manifest.json, so we can later
check whether an investigation found the planted cause (P4 evaluation).
"""

from collections.abc import Callable
from dataclasses import dataclass

from app.sample_logs.generator import LogBuilder, LogFile, java_stack, python_traceback


@dataclass(frozen=True)
class Scenario:
    code: str
    root_cause: str
    signature: str  # text found in at least one evidence line
    files: tuple[LogFile, ...]
    plant: Callable[[LogBuilder], None]


# --- INC-10001: disk full on the reporting server ------------------------------


def _disk_full(b: LogBuilder) -> None:
    syslog, jobs = "rpt-db-02-syslog.log", "report-jobs.log"
    b.add(syslog, -38, "WARN", "skipping /var/data/exports: rotation disabled "
          "(/etc/logrotate.d/exports.disabled)", key=True, program="logrotate")  # fmt: skip
    b.add(syslog, -30, "WARN", "WARNING: /var/data usage 91% (threshold 90%)",
          key=True, program="disk-monitor")  # fmt: skip
    b.add(syslog, -12, "WARN", "WARNING: /var/data usage 97% (threshold 90%)",
          key=True, program="disk-monitor")  # fmt: skip
    b.add(syslog, 0, "FATAL", "CRITICAL: /var/data usage 100% (0 bytes free)",
          key=True, program="disk-monitor")  # fmt: skip
    b.repeat(
        syslog, 0, 25, 12, "ERROR",
        lambda f, i: f'ERROR:  could not extend file "base/16384/{24576 + i}": '
        "No space left on device",
        program="postgres",
    )  # fmt: skip
    b.repeat(
        jobs, 0.5, 30, 9, "ERROR",
        lambda f, i: f"Report export daily-sales-{f.store()} failed: No space left on device",
        logger="ExportWriter",
        stack=java_stack(
            "java.io.IOException: No space left on device",
            [
                "java.base/java.io.FileOutputStream.writeBytes(Native Method)",
                "java.base/java.io.FileOutputStream.write(FileOutputStream.java:367)",
                "com.abctech.reports.export.CsvExportWriter.write(CsvExportWriter.java:74)",
                "com.abctech.reports.jobs.NightlySalesJob.run(NightlySalesJob.java:51)",
            ],
        ),
        stack_every=4,
    )  # fmt: skip
    b.add(jobs, 31, "ERROR", "Job nightly-sales-reports finished with 9 failures",
          logger="ReportScheduler")  # fmt: skip
    b.add(syslog, 135, "INFO", "rotating /var/data/exports (rotation re-enabled)",
          program="logrotate")  # fmt: skip
    b.add(syslog, 140, "INFO", "INFO: /var/data usage 42%", program="disk-monitor")


# --- INC-10003: wrong currency on staging labels -------------------------------


def _wrong_currency(b: LogBuilder) -> None:
    f = "label-service.jsonl"
    b.add(f, -4, "INFO", "Configuration reloaded from staging-config@4e1c9a2",
          key=True, logger="ConfigLoader", fields={"changed_keys": "locale.default"})  # fmt: skip
    b.add(f, -4, "INFO", "Default locale set to en_US (currency USD)",
          key=True, logger="LocaleService")  # fmt: skip
    b.repeat(
        f, 0, 50, 25, "WARN",
        lambda fk, i: f"Label preview rendered with currency USD but store {fk.store()} "
        "expects INR",
        fields=lambda fk, i: {"sku": f"SKU-{fk.rng.randint(10000, 99999)}"},
        logger="PriceRenderer",
    )  # fmt: skip
    b.add(f, 185, "INFO", "Configuration reloaded from staging-config@9b07d31",
          logger="ConfigLoader", fields={"changed_keys": "locale.default"})  # fmt: skip
    b.add(f, 185, "INFO", "Default locale set to en_IN (currency INR)", logger="LocaleService")


# --- INC-10004: west region WAN outage -------------------------------------------


def _wan_outage(b: LogBuilder) -> None:
    router, monitor = "wan-hub-west-01.log", "store-connectivity.jsonl"
    b.add(router, -6, "WARN", "Power supply PEM 1 voltage out of range (11.2V)",
          key=True, program="chassisd")  # fmt: skip
    b.add(router, 0, "FATAL", "Linecard 2: hardware fault detected, module going offline",
          key=True, program="chassisd")  # fmt: skip
    b.add(router, 0.1, "ERROR", "Interface ge-0/2/0 (uplink to dc-core-01) changed state to down",
          key=True, program="ifmgr")  # fmt: skip
    b.add(router, 0.6, "ERROR", "BGP neighbor 10.20.0.1 (dc-core-01) Down: hold time expired",
          key=True, program="bgpd")  # fmt: skip
    stores = [f"S{n}" for n in (102, 105, 108, 111, 117, 121, 124, 129, 133, 138, 142, 147)]
    b.repeat(
        monitor, 1, 12, 12, "WARN",
        lambda fk, i: f"Store {stores[i]} missed 3 heartbeats; POS switched to offline mode",
        fields={"region": "west"}, logger="HeartbeatMonitor",
    )  # fmt: skip
    b.add(monitor, 13, "ERROR", "12 stores in region west unreachable",
          key=True, logger="HeartbeatMonitor")  # fmt: skip
    b.add(router, 85, "INFO", "BGP neighbor 10.20.8.1 (dc-core-02, backup link) Established",
          program="bgpd")  # fmt: skip
    b.repeat(
        monitor, 86, 92, 12, "INFO", lambda fk, i: f"Store {stores[i]} back online",
        key_first=False, logger="HeartbeatMonitor",
    )  # fmt: skip


# --- INC-10006: loyalty consumer died of OutOfMemoryError --------------------------


def _loyalty_oom(b: LogBuilder) -> None:
    consumer, api = "loyalty-consumer.log", "loyalty-api.jsonl"
    b.add(consumer, -15, "WARN", "Heap usage 91% (1.82 GB of 2.00 GB) after full GC",
          key=True, logger="MemoryMonitor")  # fmt: skip
    b.add(consumer, -3, "WARN", "Heap usage 98% (1.96 GB of 2.00 GB) after full GC",
          key=True, logger="MemoryMonitor")  # fmt: skip
    b.add(
        consumer, 0, "ERROR", "Uncaught OutOfMemoryError in consumer thread consumer-1",
        key=True, logger="PurchaseConsumer",
        stack=java_stack(
            "java.lang.OutOfMemoryError: Java heap space",
            [
                "java.base/java.util.Arrays.copyOf(Arrays.java:3537)",
                "java.base/java.util.ArrayList.grow(ArrayList.java:237)",
                "com.abctech.loyalty.points.PointsBatch.add(PointsBatch.java:58)",
                "com.abctech.loyalty.consumer.PurchaseConsumer.onMessage(PurchaseConsumer.java:91)",
            ],
        ),
    )  # fmt: skip
    b.add(consumer, 0.2, "ERROR",
          "Consumer loyalty-points-consumer stopped; not restarting (restart policy: never)",
          key=True, logger="ConsumerSupervisor")  # fmt: skip
    b.silence(consumer, 0.3, 780)  # a dead consumer logs nothing
    b.repeat(
        api, 30, 620, 10, "WARN",
        lambda fk, i: f"Queue loyalty.purchases depth {1450 * (i + 1)} with 0 active consumers",
        logger="QueueMonitor",
    )  # fmt: skip
    b.repeat(
        api, 625, 700, 6, "INFO", "Points balance requested",
        fields=lambda fk, i: {"member_id": fk.member_id(), "email": fk.email()},
        key_first=False, logger="SupportApi",
    )  # fmt: skip
    b.add(consumer, 780, "INFO", "Consumer loyalty-points-consumer started (heap 4.00 GB)",
          logger="ConsumerSupervisor")  # fmt: skip
    b.add(api, 790, "INFO", "Replaying 14532 queued messages from loyalty.purchases",
          logger="QueueMonitor")  # fmt: skip


# --- INC-10008: slow inventory reports after an index was dropped -------------------


def _dropped_index(b: LogBuilder) -> None:
    db, reports = "inventory-db.log", "inventory-reports.jsonl"
    b.add(db, -12, "INFO", "Applied migration 2026_10_20_0848_cleanup_unused_indexes",
          key=True, program="migrate")  # fmt: skip
    b.add(db, -12, "INFO", "LOG:  statement: DROP INDEX IF EXISTS idx_stock_movements_item_date;",
          key=True, program="postgres")  # fmt: skip
    b.repeat(
        db, 5, 200, 14, "WARN",
        lambda fk, i: f"LOG:  duration: {fk.rng.randint(230000, 260000)}.{fk.rng.randint(100, 999)}"
        " ms  statement: SELECT item_id, SUM(quantity) FROM stock_movements "
        "WHERE movement_date >= '2026-10-01' GROUP BY item_id",
        program="postgres",
    )  # fmt: skip
    b.repeat(
        reports, 5, 200, 10, "WARN",
        lambda fk, i: f"Stock level report for store {fk.store()} took "
        f"{fk.rng.randint(230, 260)}s (SLA 30s)",
        logger="ReportRunner",
    )  # fmt: skip
    b.add(db, 205, "INFO",
          "LOG:  statement: CREATE INDEX CONCURRENTLY idx_stock_movements_item_date"
          " ON stock_movements (item_id, movement_date);", program="postgres")  # fmt: skip
    b.add(reports, 215, "INFO", "Stock level report for store S114 took 19s (SLA 30s)",
          logger="ReportRunner")  # fmt: skip


# --- INC-10011: payment gateway database pool exhausted ---------------------------


POOL_TIMEOUT = (
    "db-pool - Connection is not available, request timed out after 30000ms "
    "(total=20, active=20, idle=0, waiting={waiting})"
)


def _pool_exhausted(b: LogBuilder) -> None:
    gateway, pos = "payment-gateway.log", "pos-transactions.jsonl"
    b.add(gateway, -10, "WARN", "db-pool usage 85% (17/20 active, 3 waiting)",
          key=True, logger="PoolMonitor")  # fmt: skip
    b.add(gateway, -2, "WARN", "db-pool usage 100% (20/20 active, 31 waiting)",
          key=True, logger="PoolMonitor")  # fmt: skip
    b.repeat(
        gateway, 0, 88, 40, "ERROR",
        lambda fk, i: "Could not get JDBC connection: "
        + POOL_TIMEOUT.format(waiting=fk.rng.randint(30, 70)),
        fields=lambda fk, i: {"txn_id": fk.txn_id()},
        logger="TransactionRepository",
        stack=java_stack(
            "java.sql.SQLTransientConnectionException: "
            + POOL_TIMEOUT.format(waiting=57),
            [
                "com.abctech.db.pool.ConnectionPool.getConnection(ConnectionPool.java:181)",
                "com.abctech.payments.repo.TransactionRepository.save(TransactionRepository.java:44)",
                "com.abctech.payments.api.AuthoriseHandler.handle(AuthoriseHandler.java:97)",
            ],
        ),
        stack_every=10,
    )  # fmt: skip
    b.repeat(
        pos, 0, 88, 30, "ERROR", "Card payment timed out waiting for payment-gateway",
        fields=lambda fk, i: {"txn_id": fk.txn_id(), "store": fk.store(), "card": fk.card()},
        logger="CardPaymentHandler",
    )  # fmt: skip
    b.add(gateway, 90, "INFO", "db-pool resized: maximumPoolSize 20 -> 50", logger="PoolConfig")
    b.add(gateway, 92, "INFO", "Alert rule added: db-pool usage > 80% for 5m",
          logger="AlertRules")  # fmt: skip


# --- INC-10013: SSO "invalid signature" after a key rotation -----------------------


def _sso_key_cache(b: LogBuilder) -> None:
    idp, portal = "identity-provider.jsonl", "backoffice-portal.log"
    b.add(portal, -60, "INFO", "JWKS cache refreshed (keys: sig-2026-08), next refresh in 24h",
          key=True, logger="JwksCache")  # fmt: skip
    b.add(idp, -3, "INFO",
          "Signing key rotated: active kid=sig-2026-11 (previous kid=sig-2026-08 retired)",
          key=True, logger="KeyRotation")  # fmt: skip
    b.repeat(
        portal, 0, 90, 35, "WARN",
        lambda fk, i: f"Login rejected for {fk.staff_email()}: invalid signature "
        "(kid=sig-2026-11 not found in cached JWKS)",
        fields=lambda fk, i: {"token": fk.jwt(fk.staff_email())},
        logger="TokenValidator",
    )  # fmt: skip
    b.add(portal, 11, "ERROR", "Login failure rate 100% over the last 10 minutes",
          logger="LoginController")  # fmt: skip
    b.add(portal, 92, "INFO", "JWKS cache cleared by ops; refreshed (keys: sig-2026-11)",
          logger="JwksCache")  # fmt: skip
    b.add(portal, 93, "INFO", "JWKS cache lifetime changed from 24h to 15m", logger="JwksCache")


# --- INC-10015: expired TLS certificate ----------------------------------------------


def _expired_certificate(b: LogBuilder) -> None:
    gateway, ops = "api-gateway.log", "ops-cron-01-syslog.log"
    host = "gw.internal.abc-tech.example"
    b.add(ops, -40, "WARN", f"job cert-renew-internal is disabled; skipping renewal of {host}",
          key=True, program="cert-renewal")  # fmt: skip
    b.add(gateway, -30, "WARN",
          f"TLS certificate for {host} expires in 30 minutes (NotAfter 2026-11-07T00:00:00Z)",
          key=True, logger="CertificateWatcher")  # fmt: skip
    services = ("inventory-api", "orders-api", "loyalty-api", "pricing-api")
    b.repeat(
        gateway, 0, 65, 30, "ERROR",
        lambda fk, i: f"TLS handshake with client {fk.rng.choice(services)} failed: "
        "certificate expired",
        logger="TlsListener",
        stack=java_stack(
            "javax.net.ssl.SSLHandshakeException: PKIX path validation failed: "
            "java.security.cert.CertPathValidatorException: validity check failed",
            [
                "java.base/sun.security.ssl.Alert.createSSLException(Alert.java:130)",
                "java.base/sun.security.ssl.TransportContext.fatal(TransportContext.java:378)",
                "com.abctech.gateway.tls.TlsListener.accept(TlsListener.java:66)",
            ],
            "java.security.cert.CertificateExpiredException: "
            "NotAfter: Sat Nov 07 00:00:00 UTC 2026",
            ["java.base/sun.security.x509.CertificateValidity.valid(CertificateValidity.java:183)"],
        ),
        stack_every=10,
    )  # fmt: skip
    b.add(ops, 68, "INFO", f"certificate renewed for {host} (NotAfter 2027-02-05T00:00:00Z)",
          program="cert-renewal")  # fmt: skip
    b.add(ops, 69, "INFO", "job cert-renew-internal re-enabled", program="cert-renewal")
    b.add(gateway, 70, "INFO", "Reloaded TLS certificate (NotAfter 2027-02-05T00:00:00Z)",
          logger="TlsListener")  # fmt: skip


# --- INC-10017: duplicate confirmation emails in test ---------------------------------


def _duplicate_emails(b: LogBuilder) -> None:
    f = "notification-service.jsonl"
    b.add(f, -30, "INFO", "SMTP client settings: timeout_ms=2000 retry.max_attempts=5 "
          "retry.on_timeout=true", key=True, logger="SmtpConfig")  # fmt: skip
    for i in range(20):
        minute = b.rng.uniform(0, 200)
        order, email = b.fake.order_id(), b.fake.email()
        trace = b.fake.trace_id()  # the four lines of one order share a trace id
        b.add(f, minute, "INFO", f"Sending order confirmation for {order}", logger="SmtpSender",
              fields={"to": email}, trace_id=trace)  # fmt: skip
        b.add(f, minute + 0.04, "WARN", "SMTP send timed out after 2000ms; retrying (attempt 2/5)",
              key=i == 0, logger="SmtpSender", fields={"to": email}, trace_id=trace)  # fmt: skip
        b.add(f, minute + 0.1, "INFO", f"Order confirmation sent for {order} (attempt 2)",
              logger="SmtpSender", fields={"to": email}, trace_id=trace)  # fmt: skip
        b.add(f, minute + 0.8, "INFO",
              f"Mail server delivery report: 2 messages delivered for {order}",
              key=i == 0, logger="DeliveryReports", fields={"to": email},
              trace_id=trace)  # fmt: skip
    b.add(f, 1375, "INFO", "SMTP client settings: timeout_ms=10000 retry.max_attempts=3 "
          "retry.on_timeout=false", logger="SmtpConfig")  # fmt: skip


# --- INC-10019: warehouse provider rate-limits the inventory sync ----------------------


def _rate_limited(b: LogBuilder) -> None:
    f = "inventory-sync.jsonl"
    url = "https://api.warehouse-partner.example/v2/stock"
    b.add(f, -20, "INFO", "Sync interval changed from 15m to 5m for all stores",
          key=True, logger="scheduler")  # fmt: skip
    b.repeat(
        f, 0, 240, 30, "WARN",
        "Warehouse API returned 429 Too Many Requests (limit 600 requests/hour, retry after 1800s)",
        fields={"url": url},
        logger="client",
        stack=python_traceback(
            [
                ("/app/inventory_sync/jobs.py", 88, "sync_store",
                 "stock = client.fetch_stock(store)"),
                ("/app/inventory_sync/client.py", 41, "fetch_stock",
                 "response.raise_for_status()"),
            ],
            f"inventory_sync.client.HTTPError: 429 Client Error: Too Many Requests for url: {url}",
        ),
        stack_every=10,
    )  # fmt: skip
    b.repeat(
        f, 30, 240, 8, "WARN",
        lambda fk, i: f"Online stock for store {fk.store()} is {25 * (i + 1)} minutes behind",
        logger="sync",
    )  # fmt: skip
    b.add(f, 215, "INFO", "Ticket WH-88213 opened with warehouse provider: request limit increase",
          logger="support", fields={"contact": b.fake.staff_email()})  # fmt: skip


# --- INC-10020: replica lag during the nightly batch ------------------------------------


def _replication_lag(b: LogBuilder) -> None:
    db, batch = "orders-db-replica.log", "order-batch.log"
    b.add(batch, -2, "INFO",
          "Nightly batch order-archive started (50000 rows per step, single transaction)",
          key=True, logger="BatchRunner")  # fmt: skip
    b.repeat(
        db, 5, 100, 12, "WARN",
        lambda fk, i: f"WARNING: replica ord-db-02 replay lag {75 * (i + 1)}s (threshold 60s)",
        program="pg-monitor",
    )  # fmt: skip
    b.add(db, 20, "WARN", "ERROR:  canceling statement due to conflict with recovery",
          program="postgres")  # fmt: skip
    b.add(batch, 95, "INFO",
          "Nightly batch order-archive committed 412380 rows in 1 transaction (97 min)",
          key=True, logger="BatchRunner")  # fmt: skip


# --- INC-10021: DNS failures in the staging cluster --------------------------------------


def _dns_overload(b: LogBuilder) -> None:
    dns, checkout = "cluster-dns.log", "checkout-service.jsonl"
    b.add(dns, -30, "INFO", "Scaled node pool stg-general from 6 to 18 nodes",
          key=True, program="cluster-autoscaler")  # fmt: skip
    b.add(dns, -25, "INFO", "[INFO] coredns replicas: 2 (no autoscaling configured)",
          key=True, program="coredns")  # fmt: skip
    b.add(dns, 10, "WARN", "coredns-5d78c9869d-x7k2p: CPU throttled in 87% of periods (limit 100m)",
          key=True, program="kubelet")  # fmt: skip
    targets = ("inventory-api", "pricing-api", "orders-api")
    b.repeat(
        dns, 0, 150, 20, "ERROR",
        lambda fk, i: f"[ERROR] plugin/errors: 2 {fk.rng.choice(targets)}"
        ".staging.svc.cluster.local. A: read udp "
        f"10.244.3.17:{fk.rng.randint(30000, 60000)}->10.96.0.10:53: i/o timeout",
        program="coredns",
    )  # fmt: skip
    b.repeat(
        checkout, 0, 150, 25, "ERROR",
        lambda fk, i: f"Call to {fk.rng.choice(targets)}.staging.svc.cluster.local failed: "
        "name not resolved",
        logger="InventoryClient",
        stack=java_stack(
            "java.net.UnknownHostException: inventory-api.staging.svc.cluster.local: "
            "Name or service not known",
            [
                "java.base/java.net.InetAddress.getAllByName0(InetAddress.java:1767)",
                "com.abctech.checkout.clients.InventoryClient.reserve(InventoryClient.java:52)",
            ],
        ),
        stack_every=8,
    )  # fmt: skip


# --- INC-10022: mobile checkout errors after release 3.8.0 -------------------------------


def _mobile_release(b: LogBuilder) -> None:
    f = "mobile-checkout-api.log"
    for host in ("mco-api-01", "mco-api-02", "mco-api-03"):
        b.add(f, -4, "INFO", "Started mobile-checkout-api 3.8.0 (build 3.8.0-41, commit 9f2c1ab)",
              key=True, host=host, logger="Application")  # fmt: skip
    b.repeat(
        f, 0, 160, 45, "ERROR",
        lambda fk, i: f"Checkout failed for cart C-{fk.rng.randint(100000, 999999)} "
        f"(client={fk.rng.choice(('ios-app/5.2.1', 'android-app/5.2.0'))}): NullPointerException",
        fields=lambda fk, i: {"customer": fk.email()},
        logger="CheckoutController",
        stack=java_stack(
            'java.lang.NullPointerException: Cannot invoke "com.abctech.mobile.checkout.'
            'DeliverySlot.getId()" because "request.deliverySlot" is null',
            [
                "com.abctech.mobile.checkout.CheckoutService.validate(CheckoutService.java:88)",
                "com.abctech.mobile.checkout.CheckoutService.checkout(CheckoutService.java:41)",
                "com.abctech.mobile.checkout.CheckoutController.post(CheckoutController.java:33)",
            ],
        ),
        stack_every=9,
    )  # fmt: skip
    b.repeat(
        f, 0, 160, 15, "INFO",
        lambda fk, i: f"Checkout completed for cart C-{fk.rng.randint(100000, 999999)} "
        "(client=web/2026.11)",
        key_first=False, logger="CheckoutController",
    )  # fmt: skip


# --- INC-10024: receipt header cut off at store 114 --------------------------------------


def _receipt_printer(b: LogBuilder) -> None:
    f = "s114-till-03-syslog.log"
    b.add(f, -20, "INFO",
          "Printer profile updated: paper_width=58mm (was 80mm) by config push store-114-cfg-17",
          key=True, program="printerd")  # fmt: skip
    b.repeat(
        f, 0, 170, 15, "WARN",
        lambda fk, i: f"receipt R-114-03-{4100 + i}: header width 72mm exceeds paper width 58mm, "
        "header truncated",
        program="printerd",
    )  # fmt: skip


# --- INC-10025: POS timeouts after payment gateway 2.4.0 ---------------------------------


def _gateway_release(b: LogBuilder) -> None:
    gateway, pos = "payment-gateway.log", "pos-terminals.jsonl"
    for host in ("pgw-app-01", "pgw-app-02"):
        b.add(gateway, -4, "INFO", "Started payment-gateway 2.4.0 (previous version 2.3.7)",
              key=True, host=host, logger="Application")  # fmt: skip
    b.add(gateway, -4, "INFO",
          "Acquirer HTTP client: maxConnections=5 (2.3.7 default was 50), readTimeout=10000ms",
          key=True, logger="AcquirerClientConfig")  # fmt: skip
    b.repeat(
        gateway, 0, 60, 50, "ERROR",
        lambda fk, i: f"Authorisation {fk.txn_id()} timed out after 10000ms waiting for a free "
        f"acquirer connection (pool max=5, pending={fk.rng.randint(20, 60)})",
        logger="AcquirerClient",
        stack=java_stack(
            "com.abctech.http.ConnectionPoolTimeoutException: "
            "Timeout waiting for connection from pool",
            [
                "com.abctech.http.PoolingConnectionManager.lease(PoolingConnectionManager.java:121)",
                "com.abctech.payments.acquirer.AcquirerClient.authorise(AcquirerClient.java:142)",
                "com.abctech.payments.api.AuthoriseHandler.handle(AuthoriseHandler.java:97)",
            ],
        ),
        stack_every=10,
    )  # fmt: skip
    b.repeat(
        pos, 0, 60, 40, "ERROR", "Card transaction timed out after 15000ms",
        fields=lambda fk, i: {
            "store": fk.store(), "till": f"T{fk.rng.randint(1, 8):02d}",
            "txn_id": fk.txn_id(), "card": fk.card(),
        },
        logger="CardPaymentHandler",
    )  # fmt: skip


# --- The list -----------------------------------------------------------------------------

SCENARIOS: dict[str, Scenario] = {
    s.code: s
    for s in (
        Scenario(
            "INC-10001",
            "Disk /var/data on rpt-db-02 filled up because log rotation of old export "
            "files was disabled.",
            "No space left on device",
            (
                LogFile("report-jobs.log", "text", "report-scheduler", ("rpt-app-01",), "worker",
                        logger="c.a.reports", thread="report-worker-{n}", topic="reports.nightly"),
                LogFile("rpt-db-02-syslog.log", "syslog", "rpt-db-02", ("rpt-db-02",), "database",
                        topic="reporting"),
            ),
            _disk_full,
        ),
        Scenario(
            "INC-10003",
            "A staging configuration change set the default locale to en_US, so labels used USD.",
            "expects INR",
            (
                LogFile("label-service.jsonl", "jsonl", "label-printing", ("lbl-stg-01",), "web",
                        logger="c.a.labels",
                        paths=("/api/v1/labels/preview", "/api/v1/labels/print", "/health")),
            ),
            _wrong_currency,
        ),
        Scenario(
            "INC-10004",
            "A linecard failure on router wan-hub-west-01 took down the uplink to the data "
            "centre; BGP failed over to the backup link.",
            "hold time expired",
            (
                LogFile("wan-hub-west-01.log", "syslog", "wan-hub-west-01", ("wan-hub-west-01",),
                        "infra"),
                LogFile("store-connectivity.jsonl", "jsonl", "store-connectivity-monitor",
                        ("mon-app-01",), "worker", logger="c.a.monitoring",
                        thread="monitor-{n}", topic="store.heartbeats"),
            ),
            _wan_outage,
        ),
        Scenario(
            "INC-10006",
            "The loyalty points consumer crashed with OutOfMemoryError and was not restarted, "
            "so purchase messages piled up in the queue.",
            "OutOfMemoryError",
            (
                LogFile("loyalty-consumer.log", "text", "loyalty-consumer", ("loy-wrk-01",),
                        "worker", logger="c.a.loyalty", thread="consumer-{n}",
                        topic="loyalty.purchases"),
                LogFile("loyalty-api.jsonl", "jsonl", "loyalty-api", ("loy-api-01", "loy-api-02"),
                        "web", logger="c.a.loyalty.api",
                        paths=("/api/v1/members", "/api/v1/points/balance", "/health")),
            ),
            _loyalty_oom,
        ),
        Scenario(
            "INC-10008",
            "A schema clean-up migration dropped idx_stock_movements_item_date, so stock "
            "reports scanned the whole table.",
            "DROP INDEX",
            (
                LogFile("inventory-db.log", "syslog", "inventory-db", ("inv-db-01",), "database",
                        topic="inventory"),
                LogFile("inventory-reports.jsonl", "jsonl", "inventory-reports", ("inv-rpt-01",),
                        "web", logger="c.a.inventory.reports",
                        paths=("/api/v1/reports/stock-levels", "/health")),
            ),
            _dropped_index,
        ),
        Scenario(
            "INC-10011",
            "The payment gateway's database connection pool (20 connections) was exhausted "
            "under evening peak load.",
            "Connection is not available",
            (
                LogFile("payment-gateway.log", "text", "payment-gateway",
                        ("pgw-app-01", "pgw-app-02"), "web", logger="c.a.payments",
                        paths=("/api/v1/authorise", "/api/v1/capture", "/health")),
                LogFile("pos-transactions.jsonl", "jsonl", "pos-app", ("pos-api-01",), "web",
                        logger="c.a.pos", paths=("/api/v1/transactions", "/health")),
            ),
            _pool_exhausted,
        ),
        Scenario(
            "INC-10013",
            "The identity provider rotated its signing key, but the back-office portal kept "
            "the old key in a 24-hour JWKS cache.",
            "invalid signature",
            (
                LogFile("identity-provider.jsonl", "jsonl", "identity-provider", ("idp-01",),
                        "web", logger="c.a.idp",
                        paths=("/oauth2/token", "/oauth2/authorize", "/.well-known/jwks.json")),
                LogFile("backoffice-portal.log", "text", "backoffice-portal",
                        ("bo-web-01", "bo-web-02"), "web", logger="c.a.backoffice",
                        paths=("/login", "/dashboard", "/reports")),
            ),
            _sso_key_cache,
        ),
        Scenario(
            "INC-10015",
            "The internal API gateway's TLS certificate expired at midnight because its "
            "renewal job had been disabled.",
            "certificate expired",
            (
                LogFile("api-gateway.log", "text", "internal-api-gateway", ("apigw-01",), "web",
                        logger="c.a.gateway", paths=("/inventory", "/orders", "/health")),
                LogFile("ops-cron-01-syslog.log", "syslog", "ops-cron-01", ("ops-cron-01",),
                        "infra"),
            ),
            _expired_certificate,
        ),
        Scenario(
            "INC-10017",
            "The notification service retried after a 2-second SMTP timeout, but the slow "
            "test mail server had already accepted the first message.",
            "retrying",
            (
                LogFile("notification-service.jsonl", "jsonl", "notification-service",
                        ("ntf-test-01",), "worker", logger="c.a.notify", thread="sender-{n}",
                        topic="orders.confirmed"),
            ),
            _duplicate_emails,
        ),
        Scenario(
            "INC-10019",
            "The warehouse provider's API rate-limits the sync job (600 requests/hour), made "
            "worse by the sync interval change from 15 to 5 minutes.",
            "429 Too Many Requests",
            (
                LogFile("inventory-sync.jsonl", "jsonl", "inventory-sync", ("inv-sync-01",),
                        "worker", logger="inventory_sync", thread="MainThread",
                        topic="stock.updates"),
            ),
            _rate_limited,
        ),
        Scenario(
            "INC-10020",
            "The nightly order-archive batch runs as one huge transaction, so the replica "
            "falls behind while replaying it.",
            "replay lag",
            (
                LogFile("orders-db-replica.log", "syslog", "orders-db-replica", ("ord-db-02",),
                        "database", topic="orders"),
                LogFile("order-batch.log", "text", "order-batch", ("ord-batch-01",), "worker",
                        logger="c.a.orders.batch", thread="batch-{n}", topic="orders.archive"),
            ),
            _replication_lag,
        ),
        Scenario(
            "INC-10021",
            "After the staging cluster scaled from 6 to 18 nodes, the 2 CoreDNS pods "
            "(no autoscaling, low CPU limit) were overloaded.",
            "i/o timeout",
            (
                LogFile("cluster-dns.log", "syslog", "staging-cluster",
                        ("stg-node-03", "stg-node-07"), "infra"),
                LogFile("checkout-service.jsonl", "jsonl", "checkout-service",
                        ("checkout-7c9f8-x2k4p", "checkout-7c9f8-m8q1z"), "web",
                        logger="c.a.checkout", paths=("/api/v1/checkout", "/health")),
            ),
            _dns_overload,
        ),
        Scenario(
            "INC-10022",
            "Release 3.8.0 of the mobile checkout API dereferences deliverySlot, which the "
            "mobile apps don't send (NullPointerException).",
            "NullPointerException",
            (
                LogFile("mobile-checkout-api.log", "text", "mobile-checkout-api",
                        ("mco-api-01", "mco-api-02", "mco-api-03"), "web",
                        logger="c.a.mobile.checkout",
                        paths=("/api/v2/cart", "/api/v2/checkout", "/health")),
            ),
            _mobile_release,
        ),
        Scenario(
            "INC-10024",
            "A configuration push set till S114-T03's printer profile to 58mm paper, but the "
            "receipt header is 72mm wide.",
            "header truncated",
            (
                LogFile("s114-till-03-syslog.log", "syslog", "pos-till", ("s114-till-03",),
                        "infra"),
            ),
            _receipt_printer,
        ),
        Scenario(
            "INC-10025",
            "Payment gateway 2.4.0 lowered the acquirer client's connection limit from 50 to "
            "5, so authorisations wait for a connection and time out.",
            "timed out",
            (
                LogFile("payment-gateway.log", "text", "payment-gateway",
                        ("pgw-app-01", "pgw-app-02"), "web", logger="c.a.payments",
                        paths=("/api/v1/authorise", "/api/v1/capture", "/health")),
                LogFile("pos-terminals.jsonl", "jsonl", "pos-app", ("pos-api-01", "pos-api-02"),
                        "web", logger="c.a.pos", paths=("/api/v1/transactions", "/health")),
            ),
            _gateway_release,
        ),
    )
}  # fmt: skip
