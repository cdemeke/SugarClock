#include "net_check.h"
#include "http_client.h"
#include "ble_manager.h"
#include "config_manager.h"
#include "libre_client.h"
#include "wifi_manager.h"

#include <WiFi.h>
#include "ntp_socket.h"  // Include after WiFi.h so lwIP does not shadow Arduino's INADDR_NONE.
#include <WiFiClientSecure.h>
#include <Arduino.h>
#include <esp_heap_caps.h>
#include <lwip/dns.h>
#include <lwip/priv/tcp_priv.h>
#include <lwip/tcpip.h>
#include <atomic>

#define NTP_PROBE_HOST     "pool.ntp.org"
#define NTP_PORT           123
#define NTP_TIMEOUT_MS     3000
#define NTP_POLL_MS        20
#define TLS_TIMEOUT_MS     6000
#define TLS_HANDSHAKE_SEC  15
// Longest time the TLS probe can hold the network lease, plus a margin.
#define TLS_PROBE_MAX_MS   (TLS_TIMEOUT_MS + TLS_HANDSHAKE_SEC * 1000UL + 1000)
// A run waits this long for a gap between glucose requests that fits the whole probe,
// then as long again for one that fits a probe that gives up sooner. After that the
// shorter probe goes first: a request can stay due without starting, as when Libre
// waits for network time.
#define GLUCOSE_FIRST_MS   60000
#define HURRIED_TIMEOUT_MS     3000
#define HURRIED_HANDSHAKE_SEC  8
#define HURRIED_PROBE_MAX_MS   (HURRIED_TIMEOUT_MS + HURRIED_HANDSHAKE_SEC * 1000UL + 1000)
#define PROBE_RETRY_MS     60000
#define TLS_TASK_STACK     12288
// Usable bytes needed, checked with Bluetooth already paused. The largest handshake
// measured (RSA-4096) needs 62,000 including the task stack; Wi-Fi buffers take more.
#define TLS_MIN_HEAP       70000
#define TLS_MIN_BLOCK      30000
// Delay after a fresh connection before probing, so DHCP and the DNS server
// handed out by the network have settled.
#define SETTLE_MS          4000
// Cheap enough to redo periodically; a school firewall can change under us.
#define RERUN_INTERVAL_MS  (15UL * 60 * 1000)
// Low memory can postpone the TLS probe for longer than an address stays good.
#define ADDRESS_MAX_AGE_MS (5UL * 60 * 1000)

enum Step {
    STEP_IDLE,
    STEP_WAIT_SETTLE,
    STEP_DNS,
    STEP_DATA,
    STEP_NTP,
    STEP_DONE
};

static Step step = STEP_IDLE;
static unsigned long step_ready_ms = 0;
static bool was_connected = false;

static NetCheckResult res_dns = NC_UNKNOWN;
static NetCheckResult res_data = NC_UNKNOWN;
static NetCheckResult res_ntp = NC_UNKNOWN;
// Direct probes from the active run remain useful if an unrelated provider
// request fails between stages. Keep them separate from HTTP-derived evidence.
static NetCheckResult run_dns = NC_UNKNOWN, run_data = NC_UNKNOWN;
static unsigned long last_run_ms = 0;
static char summary[128] = "";
static char data_host[96] = "";
// The DNS stage's answer for data_host. Looking it up again inside the TLS probe
// could hold the network lease for another 15 s.
static uint32_t data_address = 0;
static uint32_t data_address_ms = 0;
static std::atomic<bool> configuration_changed{false};
static unsigned long observed_fetch_generation = 0;
static bool provider_response_ok = false;

// Only the main loop owns the socket. Wi-Fi and settings callbacks only
// signal configuration_changed.
static NtpSocket ntp_udp;
static bool ntp_pending = false;
static bool ntp_expired = false;
static uint32_t ntp_started_ms;

static void cancel_ntp() {
    ntp_expired = false;
    if (ntp_pending) {
        ntp_udp.stop();
        ntp_pending = false;
    }
}

// DNS lookups and the TLS probe can take many seconds. lwIP runs the lookups in its
// own task and the TLS probe runs on a short-lived worker, at most one of either at a
// time. The main loop fills this in before starting one and reads it back only after
// PROBE_DONE. Neither uses anything else in this file: data_host can be rewritten.
enum ProbeState { PROBE_IDLE, PROBE_RUNNING, PROBE_DONE };
static std::atomic<ProbeState> probe_state{PROBE_IDLE};
static struct {
    Step step;
    uint32_t run;
    char host[sizeof(data_host)];
    uint32_t address;
    bool hurried;
    NetCheckResult result;  // NC_UNKNOWN: ran out of memory, which says nothing about the network
} probe;
static uint32_t current_run = 0;
static uint32_t probe_failed_ms = 0;
static uint32_t probe_backoff_ms = 0;
// Number of the TLS probe that may have a connection open, or 0.
static std::atomic<uint32_t> tls_probe{0};
static uint32_t tls_deadline_ms = 0;

// Moving on does not stop a probe. Its result is ignored instead.
static void abandon_run() {
    cancel_ntp();
    ++current_run;
}

// Pull the bare hostname out of the configured data source.
static void resolve_data_host() {
    AppConfig& cfg = config_get();
    data_host[0] = '\0';

    if (cfg.data_source == 2) {
        return; // demo mode synthesises readings; nothing to reach
    }
    if (cfg.data_source == 1) {
        strncpy(data_host, cfg.dexcom_us ? "share2.dexcom.com" : "shareous1.dexcom.com",
                sizeof(data_host) - 1);
        return;
    }
    if (cfg.data_source == 3) {
        libre_api_host(data_host, sizeof(data_host));
        return;
    }

    // Custom URL / Nightscout: strip scheme, path, port and credentials
    const char* url = cfg.server_url;
    if (url[0] == '\0') return;
    const char* p = strstr(url, "://");
    p = p ? p + 3 : url;
    size_t authority_len=strcspn(p,"/?#");
    const char* at=static_cast<const char*>(memchr(p,'@',authority_len));
    if(at) p=at+1;

    size_t i = 0;
    while (p[i] && p[i] != '/' && p[i] != ':' && p[i] != '?' && p[i] != '#' && i < sizeof(data_host) - 1) {
        data_host[i] = p[i];
        i++;
    }
    data_host[i] = '\0';
}

static void build_summary() {
    if (res_dns == NC_FAIL) {
        snprintf(summary, sizeof(summary),
                 "Error - Network may require sign-in page.");
    } else if (res_data == NC_FAIL) {
        snprintf(summary, sizeof(summary),
                 "Connected, but cannot reach %.64s.",
                 data_host[0] ? data_host : "the data source");
    } else if (res_ntp == NC_FAIL) {
        snprintf(summary, sizeof(summary),
                 "Connected and data works, but NTP (UDP 123) is blocked, so the clock may drift.");
    } else if (res_dns == NC_OK && res_data == NC_OK && res_ntp == NC_OK) {
        snprintf(summary, sizeof(summary), "Connected. DNS, data source and time all reachable.");
    } else if (res_dns == NC_OK && res_data == NC_OK) {
        snprintf(summary, sizeof(summary), "Connected. Data source reachable; time check pending.");
    } else {
        summary[0] = '\0';
    }
}

// Runs in the lwIP task, which always calls this once, with no address after a timeout.
static void lookup_done(const char*, const ip_addr_t* found, void*) {
    probe.address = found ? ip_2_ip4(found)->addr : 0;
    probe.result = probe.address ? NC_OK : NC_FAIL;
    probe_state = PROBE_DONE;
}

// WiFi.hostByName() blocks its caller, and shares one set of event bits between all
// callers, so it must not overlap the lookup inside a glucose request.
static void begin_lookup(void*) {
    ip_addr_t found;
    const err_t err = dns_gethostbyname_addrtype(probe.host, &found, lookup_done, nullptr,
                                                 LWIP_DNS_ADDRTYPE_IPV4);
    if (err == ERR_MEM) {
        probe.result = NC_UNKNOWN;
        probe_state = PROBE_DONE;
    } else if (err != ERR_INPROGRESS) {
        lookup_done(nullptr, err == ERR_OK ? &found : nullptr, nullptr);
    }
}

// Counts every failed allocation. A TLS error code is not enough to tell: mbedTLS can
// report running out of memory as an invalid certificate.
static std::atomic<uint32_t> failed_allocations{0};
static void IRAM_ATTR allocation_failed(size_t, uint32_t, const char*) { ++failed_allocations; }

static bool probe_data(const char* host, uint32_t address, bool hurried) {
    WiFiClientSecure client;
    client.setInsecure();          // reachability only, not a trust decision
    client.setTimeout((hurried ? HURRIED_TIMEOUT_MS : TLS_TIMEOUT_MS) / 1000);
    client.setHandshakeTimeout(hurried ? HURRIED_HANDSHAKE_SEC : TLS_HANDSHAKE_SEC);  // the default is 120 s
    bool ok = client.connect(IPAddress(address), 443, host, nullptr, nullptr, nullptr);
    client.stop();
    return ok;
}

// ESP.getFreeHeap() also counts leftover instruction RAM, which TLS cannot use.
static unsigned usable_heap() { return heap_caps_get_free_size(MALLOC_CAP_8BIT); }

static void tls_worker(void*) {
    const uint32_t failures = failed_allocations;
    probe.result = probe_data(probe.host, probe.address, probe.hurried) ? NC_OK : failed_allocations == failures ? NC_FAIL : NC_UNKNOWN;
    Serial.printf("[NETCHK MEM] end usable=%u min=%u stack_unused=%u\n", usable_heap(),
                  unsigned(heap_caps_get_minimum_free_size(MALLOC_CAP_8BIT)),
                  unsigned(uxTaskGetStackHighWaterMark(nullptr)));
    tls_probe = 0;
    ble_release_network();
    probe_state = PROBE_DONE;
    vTaskDelete(nullptr);
}

// Runs in the lwIP task, so the connection cannot be closed or reused meanwhile. The
// worker sees a dropped connection and cleans up as usual.
static void abort_tls_probe(void* number) {
    if (tls_probe != uint32_t(uintptr_t(number))) return;  // it ended, and a glucose request may be next
    for (tcp_pcb* pcb = tcp_active_pcbs; pcb; pcb = pcb->next) {
        if (pcb->remote_port == 443 && ip_2_ip4(&pcb->remote_ip)->addr == probe.address) {
            tcp_abort(pcb);
            return;
        }
    }
}

// The TLS library checks its time limit only when it has nothing left to read, so a
// server that never stops sending could keep glucose requests and Bluetooth waiting.
static void enforce_tls_limit() {
    const uint32_t number = tls_probe, now = millis();
    if (!number || int32_t(now - tls_deadline_ms) < 0) return;
    tls_deadline_ms = now + 1000;  // in case this attempt cannot be queued
    Serial.println("[NETCHK] TLS probe is over its time limit; closing it");
    tcpip_try_callback(abort_tls_probe, reinterpret_cast<void*>(uintptr_t(number)));
}

static bool start_tls_worker() {
    // Too little memory would fail the handshake and look like a blocked provider.
    const unsigned usable = usable_heap(), block = heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);
    Serial.printf("[NETCHK MEM] start usable=%u largest=%u\n", usable, block);
    return usable >= TLS_MIN_HEAP && block >= TLS_MIN_BLOCK &&
           xTaskCreate(tls_worker, "netcheck", TLS_TASK_STACK, nullptr, 1, nullptr) == pdPASS;
}

static NetCheckResult postpone_probe() {
    // Each TLS attempt pauses Bluetooth, so retry less often while memory stays low.
    probe_backoff_ms = probe_backoff_ms ? probe_backoff_ms * 2 : PROBE_RETRY_MS;
    if (probe_backoff_ms > RERUN_INTERVAL_MS) probe_backoff_ms = RERUN_INTERVAL_MS;
    probe_failed_ms = millis();
    Serial.printf("[NETCHK] Not enough memory for a probe; retry in %us\n", unsigned(probe_backoff_ms / 1000));
    return NC_UNKNOWN;
}

// Start the probe for this step, or collect its result. NC_UNKNOWN means it
// is still waiting: call again on a later pass.
static NetCheckResult run_probe(Step wanted, const char* host) {
    // An event during this pass makes the run obsolete before the next pass resets it.
    if (configuration_changed || probe_state == PROBE_RUNNING) return NC_UNKNOWN;
    if (probe_state == PROBE_DONE) {
        probe_state = PROBE_IDLE;
        if (probe.result == NC_UNKNOWN) return postpone_probe();
        // Refreshing an old address says nothing about memory for TLS.
        if (probe.step == STEP_DATA || run_dns == NC_UNKNOWN) probe_backoff_ms = 0;
        if (probe.run == current_run && probe.step == wanted) return probe.result;
    }
    const bool data = wanted == STEP_DATA;
    // A small lookup after a reconnect need not serve out a long TLS back-off.
    if (probe_backoff_ms && uint32_t(millis()) - probe_failed_ms < (data ? probe_backoff_ms : PROBE_RETRY_MS)) {
        return NC_UNKNOWN;
    }

    if (data) {
        // The clock cannot hold two TLS sessions, so a glucose request due soon goes first.
        const uint32_t waited = millis() - step_ready_ms;
        const bool due = http_fetch_due_within(TLS_PROBE_MAX_MS);
        if (due && waited < 2 * GLUCOSE_FIRST_MS &&
            (waited < GLUCOSE_FIRST_MS || http_fetch_due_within(HURRIED_PROBE_MAX_MS))) {
            return NC_UNKNOWN;
        }
        if (uint32_t(millis()) - data_address_ms > ADDRESS_MAX_AGE_MS) {
            step = STEP_DNS;
            return NC_UNKNOWN;
        }
        if (!ble_acquire_network()) return NC_UNKNOWN;
        probe.hurried = due;
        probe.address = data_address;
    }
    probe.step = wanted;
    probe.run = current_run;
    snprintf(probe.host, sizeof(probe.host), "%s", host);
    probe_state = PROBE_RUNNING;
    if (data) {
        static uint32_t started = 0;
        tls_deadline_ms = millis() + (probe.hurried ? HURRIED_PROBE_MAX_MS : TLS_PROBE_MAX_MS);
        tls_probe = ++started;
    }
    if (data ? start_tls_worker() : tcpip_try_callback(begin_lookup, nullptr) == ERR_OK) return NC_UNKNOWN;
    if (data) {
        tls_probe = 0;
        ble_release_network();
    }
    probe_state = PROBE_IDLE;
    return postpone_probe();
}

static bool send_ntp() {
    IPAddress addr(probe.address);
    uint8_t packet[48] = {};
    packet[0] = 0b00100011; // LI = 0, VN = 4, Mode = 3 (client)

    if (!ntp_udp.sendRequest(addr, NTP_PORT, packet)) {
        Serial.println("[NETCHK] NTP send failed");
        return false;
    }
    return true;
}

// Keep the socket lifetime bounded even if a network worker holds the gate
// for minutes, and stop the TLS probe holding it for longer than its limit.
// Leave provider evidence and publication to the next normal pass, which may
// need to discard this run or resume a skipped DNS/TLS stage.
void netcheck_while_busy() {
    enforce_tls_limit();
    if (!ntp_pending) return;
    if (configuration_changed || !wifi_is_connected()) {
        configuration_changed = true;
        cancel_ntp();
    } else if (uint32_t(millis()) - ntp_started_ms >= NTP_TIMEOUT_MS) {
        cancel_ntp();
        ntp_expired = true;
    }
}

static NetCheckResult probe_ntp() {
    static uint32_t last_poll_ms;
    if (ntp_expired) return NC_FAIL;
    if (!ntp_pending) {
        const NetCheckResult found = run_probe(STEP_NTP, NTP_PROBE_HOST);
        if (found == NC_UNKNOWN) return NC_UNKNOWN;
        if (found == NC_FAIL) {
            Serial.println("[NETCHK] NTP host did not resolve");
            return NC_FAIL;
        }
        if (!send_ntp()) return NC_FAIL;
        ntp_pending = true;
        ntp_started_ms = last_poll_ms = millis();
    } else {
        const uint32_t now = millis();
        if (now - ntp_started_ms >= NTP_TIMEOUT_MS) {
            cancel_ntp();
            Serial.println("[NETCHK] NTP FAILED (UDP 123 likely blocked)");
            return NC_FAIL;
        }
        if (now - last_poll_ms < NTP_POLL_MS) return NC_UNKNOWN;
        last_poll_ms = now;
    }

    if (ntp_udp.receive() < 48) return NC_UNKNOWN;
    cancel_ntp();
    Serial.println("[NETCHK] NTP ok");
    return NC_OK;
}

void netcheck_init() {
    heap_caps_register_failed_alloc_callback(allocation_failed);
    abandon_run();
    step = STEP_IDLE;
    res_dns = res_data = res_ntp = NC_UNKNOWN;
    run_dns = run_data = NC_UNKNOWN;
    summary[0] = '\0';
    was_connected = false;
    last_run_ms = 0;
    observed_fetch_generation = http_fetch_generation();
    provider_response_ok = false;
    configuration_changed = false;
}

void netcheck_configuration_changed() { configuration_changed = true; }

void netcheck_request() {
    abandon_run();
    if (!wifi_is_connected()) return;
    resolve_data_host();
    res_dns = res_data = res_ntp = NC_UNKNOWN;
    run_dns = run_data = NC_UNKNOWN;
    if (provider_response_ok) res_dns = res_data = NC_OK;
    summary[0] = '\0';
    step = STEP_WAIT_SETTLE;
    step_ready_ms = millis() + SETTLE_MS;
}

void netcheck_loop() {
    bool connected = wifi_is_connected();

    // Wi-Fi callbacks also set this flag, since a whole reconnect can occur
    // while network workers gate this loop. A response from the previous source
    // or connection cannot establish reachability for the replacement.
    if (configuration_changed.exchange(false)) {
        abandon_run();
        observed_fetch_generation = http_fetch_generation();
        provider_response_ok = false;
        res_dns = res_data = res_ntp = NC_UNKNOWN;
        summary[0] = '\0';
        step = STEP_IDLE;
        was_connected = connected;
        if (connected) netcheck_request();
        return;
    }

    if (connected && !was_connected) {
        was_connected = true;
        observed_fetch_generation = http_fetch_generation();
        provider_response_ok = false;
        netcheck_request();
        return;
    }
    if (!connected) {
        abandon_run();
        was_connected = false;
        if (step != STEP_IDLE) step = STEP_IDLE;
        return;
    }

    // A real provider response is stronger evidence than an earlier probe. In
    // particular, a failed startup probe must not hide recovered glucose for
    // the 15-minute diagnostic interval. HTTP authentication errors also prove
    // connectivity, but do not claim that credentials or readings are valid.
    const unsigned long generation = http_fetch_generation();
    if (generation != observed_fetch_generation) {
        observed_fetch_generation = generation;
        const AppConfig& cfg = config_get();
        const HttpReachabilityResult result = http_get_reachability_result();
        provider_response_ok = cfg.glucose_enabled && cfg.data_source != 2 &&
                               result.response_code > 0 &&
                               result.wifi_generation == wifi_connection_generation();
        if (provider_response_ok) {
            res_dns = res_data = NC_OK;
            if (step == STEP_DNS || step == STEP_DATA) step = STEP_NTP;
            if (step == STEP_DONE || step == STEP_IDLE) build_summary();
        } else if (cfg.glucose_enabled && cfg.data_source != 2) {
            // A failed request does not identify DNS failure or a firewall, but
            // previously successful reachability is no longer current evidence.
            // Preserve direct results from the diagnostic run already underway;
            // discarding DNS after that stage finishes leaves an incomplete run.
            // Completed runs keep their normal schedule rather than introducing
            // an extra TLS interruption for every failed provider request.
            const bool active = step != STEP_IDLE && step != STEP_DONE;
            res_dns = active ? run_dns : NC_UNKNOWN;
            res_data = active ? run_data : NC_UNKNOWN;
            if (active && (step == STEP_DATA || step == STEP_NTP)) {
                if (res_dns == NC_UNKNOWN) step = STEP_DNS;
                else if (res_data == NC_UNKNOWN) step = STEP_DATA;
                if (step != STEP_NTP) cancel_ntp();
            }
            summary[0] = '\0';
        }
    }
    if (step == STEP_DONE || step == STEP_IDLE) {
        if (step == STEP_DONE && millis() - last_run_ms > RERUN_INTERVAL_MS) {
            netcheck_request();
        }
        return;
    }

    if (step == STEP_WAIT_SETTLE) {
        if ((long)(millis() - step_ready_ms) < 0) return;
        step = provider_response_ok ? STEP_NTP : STEP_DNS;
        return;
    }

    // No stage blocks: each returns until its worker or UDP reply is ready.
    NetCheckResult result;
    switch (step) {
        case STEP_DNS:
            result = run_probe(STEP_DNS, data_host[0] ? data_host : NTP_PROBE_HOST);
            if (result == NC_UNKNOWN) return;
            Serial.printf("[NETCHK] DNS %s -> %s\n", probe.host, result == NC_OK ? "ok" : "FAILED");
            res_dns = run_dns = result;
            data_address = probe.address;
            data_address_ms = millis();
            step = (res_dns == NC_OK) ? STEP_DATA : STEP_DONE;
            break;
        case STEP_DATA:
            // An HTTP response already proves provider reachability, including
            // an authentication rejection. Avoid a redundant TLS handshake.
            if(provider_response_ok) res_data=NC_OK;
            else if (!data_host[0]) res_data = run_data = NC_OK; // demo mode / nothing configured
            else {
                result = run_probe(STEP_DATA, data_host);
                if (result == NC_UNKNOWN) return;
                Serial.printf("[NETCHK] HTTPS %s:443 -> %s\n", probe.host, result == NC_OK ? "ok" : "FAILED");
                res_data = run_data = result;
            }
            step = STEP_NTP;
            break;
        case STEP_NTP: {
            const NetCheckResult ntp_result = probe_ntp();
            // An event can arrive during the lookup, send or receive itself.
            if (configuration_changed) {
                cancel_ntp();
                return;
            }
            res_ntp = ntp_result;
            if (res_ntp == NC_UNKNOWN) return;
            step = STEP_DONE;
            break;
        }
        default:
            break;
    }

    if (step == STEP_DONE) {
        last_run_ms = millis();
        build_summary();
        if (summary[0]) Serial.printf("[NETCHK] %s\n", summary);
    }
}

bool netcheck_running() {
    return step != STEP_IDLE && step != STEP_DONE;
}

NetCheckResult netcheck_dns()  { return res_dns; }
NetCheckResult netcheck_data() { return res_data; }
NetCheckResult netcheck_ntp()  { return res_ntp; }

const char* netcheck_data_host() { return data_host; }
const char* netcheck_summary()   { return summary; }

bool netcheck_has_problem() {
    return res_dns == NC_FAIL || res_data == NC_FAIL || res_ntp == NC_FAIL;
}

unsigned long netcheck_last_run_ms() { return last_run_ms; }
