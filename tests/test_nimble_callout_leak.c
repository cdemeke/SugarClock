#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define CONFIG_BT_NIMBLE_USE_ESP_TIMER 1
#define MYNEWT_VAL_BLE_HS_FLOW_CTRL 1
#define MYNEWT_VAL_BLE_TRANSPORT_ACL_SIZE 255
#define MYNEWT_VAL_BLE_TRANSPORT_ACL_FROM_LL_COUNT 4
#define MYNEWT_VAL_SELFTEST 0
#define MYNEWT_VAL(name) MYNEWT_VAL_##name
#define SOC_ESP_NIMBLE_CONTROLLER 0
#define CONFIG_BT_CONTROLLER_ENABLED 1
#define ESP_OK 0
#define ESP_ERROR_CHECK(x) assert((x) == ESP_OK)
#define ESP_LOGW(tag, fmt, ...) ((void) (tag), (void) (fmt))
#define htole16(x) ((uint16_t) (x))
#define BLE_HCI_CTLR_TO_HOST_FC_ACL 1
#define BLE_HCI_CTLR_TO_HOST_FC_OFF 0
#define BLE_HCI_OGF_CTLR_BASEBAND 0
#define BLE_HCI_OCF_CB_SET_CTLR_TO_HOST_FC 1
#define BLE_HCI_OCF_CB_HOST_BUF_SIZE 2
#define BLE_HCI_OP(ogf, ocf) (((ogf) << 10) | (ocf))

typedef int esp_err_t;
typedef void *esp_timer_handle_t;
typedef void (*esp_timer_cb_t)(void *arg);
typedef struct {
    esp_timer_cb_t callback;
    void *arg;
    const char *name;
} esp_timer_create_args_t;

struct ble_npl_event;
typedef void ble_npl_event_fn(struct ble_npl_event *ev);
struct ble_npl_event {
    ble_npl_event_fn *fn;
    void *arg;
};
struct ble_npl_eventq { int id; };
struct ble_npl_callout {
    esp_timer_handle_t handle;
    struct ble_npl_eventq *evq;
    struct ble_npl_event ev;
};
struct ble_hci_cb_ctlr_to_host_fc_cp { uint8_t enable; };
struct ble_hci_cb_host_buf_size_cp { uint16_t acl_data_len; uint16_t acl_num; };

static const char *LOG_TAG = "test";
static struct ble_npl_eventq default_evq = { 1 };
static struct ble_npl_event ble_hs_flow_ev;
static struct ble_npl_callout ble_hs_flow_timer;
static int ble_hs_flow_num_completed_pkts;
static unsigned timers_created, timers_deleted, live_timers;

static void ble_npl_event_fn_wrapper(void *arg) { (void) arg; }
static void ble_hs_flow_event_cb(struct ble_npl_event *ev) { (void) ev; }
static void ble_hs_flow_acl_free(void) {}
static struct ble_npl_eventq *ble_hs_evq_get(void) { return &default_evq; }
static void ble_npl_event_init(struct ble_npl_event *ev, ble_npl_event_fn *fn, void *arg) {
    ev->fn = fn;
    ev->arg = arg;
}
static void ble_npl_event_deinit(struct ble_npl_event *ev) { memset(ev, 0, sizeof(*ev)); }
static void ble_npl_eventq_remove(struct ble_npl_eventq *evq, struct ble_npl_event *ev) {
    (void) evq;
    (void) ev;
}
static int ble_hs_hci_cmd_tx(uint16_t op, const void *buf, uint8_t len, void *rsp, uint8_t rlen) {
    (void) op; (void) buf; (void) len; (void) rsp; (void) rlen;
    return 0;
}
static void ble_transport_register_put_acl_from_ll_cb(void (*cb)(void)) { (void) cb; }

static esp_err_t esp_timer_create(const esp_timer_create_args_t *args, esp_timer_handle_t *out) {
    assert(args != NULL && args->callback != NULL && out != NULL);
    int *handle = malloc(sizeof(int));
    assert(handle != NULL);
    *handle = 1;
    *out = handle;
    ++timers_created;
    ++live_timers;
    return ESP_OK;
}
static esp_err_t esp_timer_stop(esp_timer_handle_t handle) {
    assert(handle != NULL);
    return ESP_OK;
}
static esp_err_t esp_timer_delete(esp_timer_handle_t handle) {
    assert(handle != NULL);
    int *h = (int *) handle;
    assert(*h == 1);
    *h = 0;
    free(h);
    ++timers_deleted;
    assert(live_timers > 0);
    --live_timers;
    return ESP_OK;
}

#include "npl.inc"

static int ble_npl_callout_init(struct ble_npl_callout *co, struct ble_npl_eventq *evq,
                                ble_npl_event_fn *ev_cb, void *ev_arg) {
    return npl_freertos_callout_init(co, evq, ev_cb, ev_arg);
}
static void ble_npl_callout_deinit(struct ble_npl_callout *co) {
    npl_freertos_callout_deinit(co);
}

#include "flow.inc"

static void alt_cb(struct ble_npl_event *ev) { (void) ev; }

int main(void) {
    for (unsigned cycle = 0; cycle < 1000; ++cycle) {
        ble_hs_flow_init();
        assert(ble_hs_flow_timer.handle != NULL);
        esp_timer_handle_t first = ble_hs_flow_timer.handle;
        assert(ble_hs_flow_startup() == 0);
        // Re-initializing an active callout must update metadata without leaking the handle.
        if (ble_hs_flow_timer.handle != first) return 13;
        assert(ble_npl_callout_init(&ble_hs_flow_timer, &default_evq, alt_cb, (void *) 0x1234) == 0);
        assert(ble_hs_flow_timer.handle == first);
        assert(ble_hs_flow_timer.ev.fn == alt_cb);
        assert(ble_hs_flow_timer.ev.arg == (void *) 0x1234);
        ble_hs_flow_deinit();
        assert(ble_hs_flow_timer.handle == NULL);
        if (live_timers != 0) return 13;
    }
    assert(timers_created == 1000);
    assert(timers_deleted == 1000);
    assert(live_timers == 0);
    return 0;
}
