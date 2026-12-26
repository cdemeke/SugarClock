#include "net_check.h"
#include "http_client.h"
#include "ble_manager.h"
#include "config_manager.h"
#include "libre_client.h"
#include "wifi_manager.h"

#include <WiFi.h>
#include <WiFiUdp.h>
#include <WiFiClientSecure.h>
#include <Arduino.h>
#include <netdb.h>
#include <atomic>

#define NTP_PROBE_HOST     "pool.ntp.org"
#define NTP_PORT           123
#define NTP_TIMEOUT_MS     3000
#define NTP_POLL_MS        20
#define TLS_TIMEOUT_MS     6000
#define TLS_HANDSHAKE_SEC  15
// Longest time the TLS probe can hold the network lease, plus a margin. Its own
// lookup is normally cached, since the DNS stage has just resolved the same host.
#define TLS_PROBE_MAX_MS   (TLS_TIMEOUT_MS + TLS_HANDSHAKE_SEC * 1000UL + 1000)
// A run waits this long for a gap between glucose requests before it probes anyway.
#define GLUCOSE_FIRST_MS   60000
#define TASK_RETRY_MS      60000
#define TLS_TASK_STACK     12288
#define LOOKUP_TASK_STACK  4096
// Checked with Bluetooth already paused. The total matches the floor for a healthy
// boot; the block must fit the task stack and the 16.7 KB TLS receive buffer.
#define TLS_MIN_HEAP       55000
#define TLS_MIN_BLOCK      30000
// Delay after a fresh connection before probing, so DHCP and the DNS server
// handed out by the network have settled.
#define SETTLE_MS          4000
// Cheap enough to redo periodically; a school firewall can change under us.
#define RERUN_INTERVAL_MS  (15UL * 60 * 1000)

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
static std::atomic<bool> configuration_changed{false};
static unsigned long observed_fetch_generation = 0;
static bool provider_response_ok = false;

// Only the main loop owns the socket. Wi-Fi and settings callbacks only
// signal configuration_changed.
static WiFiUDP ntp_udp;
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

// DNS lookups and the TLS probe can block for many seconds, so they run on a
// short-lived worker, at most one at a time. The main loop fills this in before
// starting the worker and reads it back only after PROBE_DONE. The worker uses
// nothing else in this file: data_host can be rewritten while it runs.
enum ProbeState { PROBE_IDLE, PROBE_RUNNING, PROBE_DONE };
static std::atomic<ProbeState> probe_state{PROBE_IDLE};
static struct {
    Step step;
    uint32_t run;
    char host[sizeof(data_host)];
    uint32_t address;
    bool ok;
} probe;
static uint32_t current_run = 0;
static uint32_t task_failed_ms = 0;
static uint32_t task_backoff_ms = 0;

// A worker cannot be cancelled. Its result is ignored once the run has moved on.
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

// WiFi.hostByName() shares one set of event bits between all callers and gives
// lwIP a pointer to its own stack, so it must not overlap the lookup inside a
// glucose request. getaddrinfo() keeps its state per call.
static bool lookup(const char* host, uint32_t& address) {
    addrinfo hints = {};
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    addrinfo* found = nullptr;
    if (getaddrinfo(host, nullptr, &hints, &found) != 0 || !found) return false;
    address = reinterpret_cast<sockaddr_in*>(found->ai_addr)->sin_addr.s_addr;
    freeaddrinfo(found);
    return address != 0;
}

static bool probe_data(const char* host) {
    WiFiClientSecure client;
    client.setInsecure();          // reachability only, not a trust decision
    client.setTimeout(TLS_TIMEOUT_MS / 1000);
    client.setHandshakeTimeout(TLS_HANDSHAKE_SEC);  // the default is 120 s
    bool ok = client.connect(host, 443, TLS_TIMEOUT_MS);
    client.stop();
    return ok;
}

static void probe_worker(void*) {
    const bool data = probe.step == STEP_DATA;
    probe.ok = data ? probe_data(probe.host) : lookup(probe.host, probe.address);
    Serial.printf("[NETCHK MEM] %s free=%u min=%u stack_unused=%u\n", data ? "tls" : "dns",
                  unsigned(ESP.getFreeHeap()), unsigned(ESP.getMinFreeHeap()),
                  unsigned(uxTaskGetStackHighWaterMark(nullptr)));
    if (data) ble_release_network();
    probe_state = PROBE_DONE;
    vTaskDelete(nullptr);
}

// Start the worker for this step, or collect its result. NC_UNKNOWN means it
// is still waiting: call again on a later pass.
static NetCheckResult run_probe(Step wanted, const char* host) {
    // An event during this pass makes the run obsolete before the next pass resets it.
    if (configuration_changed || probe_state == PROBE_RUNNING) return NC_UNKNOWN;
    if (probe_state == PROBE_DONE) {
        probe_state = PROBE_IDLE;
        if (probe.run == current_run && probe.step == wanted) return probe.ok ? NC_OK : NC_FAIL;
    }
    const bool data = wanted == STEP_DATA;
    // A small lookup after a reconnect need not serve out a long TLS back-off.
    if (task_backoff_ms && uint32_t(millis()) - task_failed_ms < (data ? task_backoff_ms : TASK_RETRY_MS)) {
        return NC_UNKNOWN;
    }

    // A glucose request due soon goes first. The clock cannot hold two TLS sessions,
    // and a slow time-server lookup would hold memory through that request's own. The
    // provider lookup need not wait: the request cannot start TLS without that answer.
    if (wanted != STEP_DNS && uint32_t(millis() - step_ready_ms) < GLUCOSE_FIRST_MS &&
        http_fetch_due_within(TLS_PROBE_MAX_MS)) {
        return NC_UNKNOWN;
    }
    if (data && !ble_acquire_network()) return NC_UNKNOWN;
    // Too little memory would fail the handshake and look like a blocked provider.
    const bool room = !data || (ESP.getFreeHeap() >= TLS_MIN_HEAP && ESP.getMaxAllocHeap() >= TLS_MIN_BLOCK);
    probe.step = wanted;
    probe.run = current_run;
    snprintf(probe.host, sizeof(probe.host), "%s", host);
    probe_state = PROBE_RUNNING;
    if (room && xTaskCreate(probe_worker, "netcheck", data ? TLS_TASK_STACK : LOOKUP_TASK_STACK,
                            nullptr, 1, nullptr) == pdPASS) {
        task_backoff_ms = 0;
        return NC_UNKNOWN;
    }
    if (data) ble_release_network();
    probe_state = PROBE_IDLE;
    // Each TLS attempt pauses Bluetooth, so retry less often while memory stays low.
    task_backoff_ms = task_backoff_ms ? task_backoff_ms * 2 : TASK_RETRY_MS;
    if (task_backoff_ms > RERUN_INTERVAL_MS) task_backoff_ms = RERUN_INTERVAL_MS;
    task_failed_ms = millis();
    Serial.printf("[NETCHK] Not enough memory for a probe; retry in %us\n", unsigned(task_backoff_ms / 1000));
    return NC_UNKNOWN;
}

static bool send_ntp() {
    IPAddress addr(probe.address);
    uint8_t packet[48] = {};
    packet[0] = 0b00100011; // LI = 0, VN = 4, Mode = 3 (client)

    if (!ntp_udp.begin(0) || !ntp_udp.beginPacket(addr, NTP_PORT) ||
        ntp_udp.write(packet, sizeof(packet)) != sizeof(packet) || !ntp_udp.endPacket()) {
        ntp_udp.stop();
        Serial.println("[NETCHK] NTP send failed");
        return false;
    }
    return true;
}

// Keep the socket lifetime bounded even if a network worker holds the gate
// for minutes. Leave provider evidence and publication to the next normal
// pass, which may need to discard this run or resume a skipped DNS/TLS stage.
void netcheck_while_busy() {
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

    const int size = ntp_udp.parsePacket();
    if (size < 48) {
#ifdef ARDUINO_ARCH_ESP32
        // ESP32 WiFiUDP retains unread datagrams and won't parse the next one.
        if (size > 0) ntp_udp.flush();
#endif
        return NC_UNKNOWN;
    }
    cancel_ntp();
    Serial.println("[NETCHK] NTP ok");
    return NC_OK;
}

void netcheck_init() {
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
