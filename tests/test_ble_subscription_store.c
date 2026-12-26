/* Runs NimBLE's own subscribe, save and restore code to count flash writes and
 * check a full store. Only the connection table and flash driver are fake. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define STATS_INC(a, b)
#define BLE_HS_DBG_ASSERT(x) assert(x)
#define BLE_HS_LOG(...)
#define MYNEWT_VAL(x) MYNEWT_##x
#define MYNEWT_BLE_DYNAMIC_SERVICE 0
#define MYNEWT_BLE_GATT_CACHING 0
#define MYNEWT_BLE_GATT_CSFC_SIZE 1
#define MYNEWT_BLE_STORE_MAX_CCCDS 8
#define BLE_ATT_ERR_UNLIKELY 0x0e
#define BLE_ATT_ERR_INSUFFICIENT_RES 0x11
#define BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN 0x0d
#define BLE_ATT_ERR_REQ_NOT_SUPPORTED 0x06
#define BLE_ATT_OP_NOTIFY_REQ 0x1b
#define BLE_ATT_OP_INDICATE_REQ 0x1d
#define BLE_ATT_ACCESS_OP_WRITE 2
#define BLE_GATT_ACCESS_OP_READ_DSC 2
#define BLE_GATT_ACCESS_OP_WRITE_DSC 3
#define BLE_GATTS_CLT_CFG_F_RESERVED 0xfffc
#define BLE_GATTS_CLT_CFG_F_MODIFIED 0x80
#define BLE_GAP_SUBSCRIBE_REASON_WRITE 1
#define BLE_GAP_SUBSCRIBE_REASON_RESTORE 3
#define BLE_HS_ENOENT 5
#define BLE_HS_ENOMEM 6
#define BLE_HS_ENOTSUP 8
#define BLE_HS_ESTORE_CAP 27
#define BLE_STORE_OBJ_TYPE_CCCD 3
#define OS_MBUF_PKTLEN(m) ((m)->om_len)
typedef struct { uint8_t type, val[6]; } ble_addr_t;
static const ble_addr_t any;
#define BLE_ADDR_ANY (&any)
struct os_mbuf { uint8_t *om_data; int om_len; };
struct ble_store_key_cccd { ble_addr_t peer_addr; uint16_t chr_val_handle; uint8_t idx; };
struct ble_store_value_cccd { ble_addr_t peer_addr; uint16_t chr_val_handle, flags; unsigned value_changed; };
struct ble_store_key_csfc { ble_addr_t peer_addr; };
struct ble_store_value_csfc { uint8_t csfc[1]; };
union ble_store_value { struct ble_store_value_cccd cccd; };
struct ble_gatts_clt_cfg { uint16_t chr_val_handle; uint8_t flags, allowed; };
struct ble_hs_conn {
    ble_addr_t bhc_peer_addr;
    struct { unsigned bonded; } bhc_sec_state;
    struct { struct ble_gatts_clt_cfg *clt_cfgs; uint8_t peer_cl_sup_feat[1]; } bhc_gatt_svr;
};
enum { ServiceChanged = 3, Response = 22 };
static struct ble_gatts_clt_cfg cfgs[2];
static struct ble_hs_conn link_state;
static int flash_writes, overflows, subscribed, restored, ble_store_config_num_cccds;
static struct ble_store_value_cccd ble_store_config_cccds[8];
static void ble_hs_lock(void) {}
static void ble_hs_unlock(void) {}
static struct ble_hs_conn *ble_hs_conn_find(uint16_t h) { (void)h; return &link_state; }
static uint8_t ble_hs_misc_peer_addr_type_to_id(uint8_t t) { return t; }
static struct ble_gatts_clt_cfg *ble_gatts_clt_cfg_find(struct ble_gatts_clt_cfg *c, uint16_t h) {
    return c[0].chr_val_handle == h ? &c[0] : c[1].chr_val_handle == h ? &c[1] : NULL;
}
static uint8_t ble_gatts_dsc_op(uint8_t op) { return op == BLE_ATT_ACCESS_OP_WRITE ? BLE_GATT_ACCESS_OP_WRITE_DSC : BLE_GATT_ACCESS_OP_READ_DSC; }
static void ble_gatts_dsc_inc_stat(uint8_t op) { (void)op; }
static void *os_mbuf_extend(struct os_mbuf *m, uint16_t n) { (void)m; (void)n; return NULL; }
static struct os_mbuf *os_mbuf_pullup(struct os_mbuf *m, uint16_t n) { (void)n; return m; }
static void put_le16(void *p, uint16_t v) { memcpy(p, &v, 2); }
static uint16_t get_le16(const void *p) { const uint8_t *b = p; return (uint16_t)(b[0] | b[1] << 8); }
static int ble_addr_cmp(const ble_addr_t *a, const ble_addr_t *b) { return memcmp(a, b, sizeof *a); }
static void ble_gatts_subscribe_event(uint16_t c, uint16_t h, uint8_t reason, uint8_t before, uint8_t now) {
    (void)c;
    if (before == now || h != Response) return;
    subscribed = now;
    restored = reason == BLE_GAP_SUBSCRIBE_REASON_RESTORE;
}
static void ble_store_key_from_value_cccd(struct ble_store_key_cccd *k, const struct ble_store_value_cccd *v) {
    k->peer_addr = v->peer_addr; k->chr_val_handle = v->chr_val_handle; k->idx = 0;
}
static int ble_store_config_persist_cccds(void) { ++flash_writes; return 0; }
static int store_write(int type, const union ble_store_value *v);
static struct { int (*store_write_cb)(int, const union ble_store_value *); } ble_hs_cfg = { store_write };
/* The firmware's onStoreStatus() answer for a subscription; see test_ble_notify.cpp. */
static int ble_store_overflow_event(int type, const union ble_store_value *v) {
    (void)v; assert(type == BLE_STORE_OBJ_TYPE_CCCD); ++overflows; return BLE_HS_ENOMEM;
}
static int ble_store_write(int obj_type, const union ble_store_value *val);
static int ble_store_write_cccd(const struct ble_store_value_cccd *v) {
    union ble_store_value value; value.cccd = *v; return ble_store_write(BLE_STORE_OBJ_TYPE_CCCD, &value);
}
static int ble_store_config_read_cccd(const struct ble_store_key_cccd *k, struct ble_store_value_cccd *v);
static int ble_store_read_cccd(const struct ble_store_key_cccd *k, struct ble_store_value_cccd *v) { return ble_store_config_read_cccd(k, v); }
static int ble_store_read_csfc(const struct ble_store_key_csfc *k, struct ble_store_value_csfc *v) { (void)k; (void)v; return BLE_HS_ENOENT; }
static int ble_store_delete_cccd(const struct ble_store_key_cccd *k) { (void)k; assert(0); return 0; }
static uint8_t ble_gatts_schedule_update(struct ble_hs_conn *c, struct ble_gatts_clt_cfg *f) { (void)c; (void)f; assert(0); return 0; }
static int ble_gatts_notify(uint16_t c, uint16_t h) { (void)c; (void)h; assert(0); return 0; }
static int ble_gatts_indicate(uint16_t c, uint16_t h) { (void)c; (void)h; assert(0); return 0; }
#include "store.inc"
static int store_write(int type, const union ble_store_value *v) { (void)type; return ble_store_config_write_cccd(&v->cccd); }

static void reconnect(uint8_t phone) {
    memset(&link_state, 0, sizeof link_state);
    link_state.bhc_peer_addr.val[0] = phone;
    link_state.bhc_sec_state.bonded = 1;
    cfgs[0] = (struct ble_gatts_clt_cfg){ ServiceChanged, 0, 2 };
    cfgs[1] = (struct ble_gatts_clt_cfg){ Response, 0, 1 };
    link_state.bhc_gatt_svr.clt_cfgs = cfgs;
    subscribed = restored = 0;
    ble_gatts_bonding_restored(0);
}
static int subscribe(uint16_t value_handle, uint8_t flags) {
    uint8_t bytes[2] = { flags, 0 };
    struct os_mbuf om = { bytes, 2 }, *packet = &om;
    return ble_gatts_clt_cfg_access(0, value_handle + 1, BLE_ATT_ACCESS_OP_WRITE, 0, &packet, NULL);
}
int main(void) {
    int visit;
    uint8_t phone;
    /* One write per phone, however often it reconnects and subscribes again. */
    for (visit = 0; visit < 50; ++visit) {
        reconnect(1);
        assert(subscribed == (visit > 0) && restored == (visit > 0));
        assert(!subscribe(Response, 1) && subscribed == 1);
        assert(flash_writes == 1);
    }
    /* Four phones with both subscriptions exactly fill the store. */
    for (phone = 1; phone <= 4; ++phone) {
        reconnect(phone);
        assert(!subscribe(ServiceChanged, 2) && !subscribe(Response, 1));
    }
    assert(ble_store_config_num_cccds == 8 && flash_writes == 8 && !overflows);
    /* One more is refused with an ordinary error: not an authentication error,
     * which would start pairing. Nothing is written, moved or removed. */
    reconnect(5);
    assert(subscribe(Response, 1) == BLE_HS_ENOMEM);
    assert(overflows == 1 && flash_writes == 8 && ble_store_config_num_cccds == 8);
    for (phone = 1; phone <= 4; ++phone) {
        reconnect(phone);
        assert(subscribed == 1);
    }
    printf("NimBLE subscriptions: 1 flash write per phone over 50 visits; full store refused without loss\n");
    return 0;
}
