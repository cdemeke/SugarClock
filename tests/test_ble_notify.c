/* Runs NimBLE's own descriptor registration and ATT permission check. */
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define STATS_INC(a, b)
#define BLE_HS_DBG_ASSERT(x) assert(x)
#define MYNEWT_VAL(x) 0
#define BLE_GATT_CHR_F_READ 0x0002
#define BLE_GATT_CHR_F_WRITE_NO_RSP 0x0004
#define BLE_GATT_CHR_F_WRITE 0x0008
#define BLE_GATT_CHR_F_NOTIFY 0x0010
#define BLE_GATT_CHR_F_INDICATE 0x0020
#define BLE_GATT_CHR_F_READ_ENC 0x0200
#define BLE_GATT_CHR_F_READ_AUTHEN 0x0400
#define BLE_GATT_CHR_F_READ_AUTHOR 0x0800
#define BLE_GATT_CHR_F_WRITE_ENC 0x1000
#define BLE_GATT_CHR_F_WRITE_AUTHEN 0x2000
#define BLE_GATT_CHR_F_WRITE_AUTHOR 0x4000
#define BLE_ATT_F_READ 0x01
#define BLE_ATT_F_WRITE 0x02
#define BLE_ATT_F_READ_ENC 0x04
#define BLE_ATT_F_READ_AUTHEN 0x08
#define BLE_ATT_F_READ_AUTHOR 0x10
#define BLE_ATT_F_WRITE_ENC 0x20
#define BLE_ATT_F_WRITE_AUTHEN 0x40
#define BLE_ATT_F_WRITE_AUTHOR 0x80
#define BLE_ATT_ERR_READ_NOT_PERMITTED 0x02
#define BLE_ATT_ERR_WRITE_NOT_PERMITTED 0x03
#define BLE_ATT_ERR_INSUFFICIENT_AUTHEN 0x05
#define BLE_ATT_ERR_INSUFFICIENT_AUTHOR 0x08
#define BLE_ATT_ERR_INSUFFICIENT_KEY_SZ 0x0c
#define BLE_ATT_ERR_INSUFFICIENT_ENC 0x0f
#define BLE_HS_ATT_ERR(x) (0x100 + (x))
#define BLE_HS_EINVAL 3
#define BLE_HS_ENOMEM 6
#define BLE_HS_EREJECT 21
#define BLE_GATTS_CLT_CFG_F_NOTIFY 1
#define BLE_GATTS_CLT_CFG_F_INDICATE 2
#define BLE_GATT_REGISTER_OP_CHR 2
#define BLE_GAP_AUTHORIZE_REJECT 2
typedef int ble_uuid_t;
typedef uint16_t ble_gatt_chr_flags;
struct ble_gatt_svc_def { int unused; };
struct ble_gatt_cpfd { int unused; };
struct ble_gatt_dsc_def { const ble_uuid_t *uuid; };
struct ble_gatt_chr_def {
    const ble_uuid_t *uuid;
    struct ble_gatt_dsc_def *descriptors;
    ble_gatt_chr_flags flags;
    uint8_t min_key_size;
    uint16_t *val_handle;
    struct ble_gatt_cpfd *cpfd;
};
struct ble_gatt_register_ctxt {
    int op;
    struct {
        uint16_t def_handle, val_handle;
        const struct ble_gatt_svc_def *svc_def;
        const struct ble_gatt_chr_def *chr_def;
    } chr;
};
typedef void ble_gatt_register_fn(struct ble_gatt_register_ctxt *, void *);
struct ble_gap_sec_state { unsigned encrypted, authenticated, bonded, key_size, authorize; };
struct ble_att_svr_entry { uint8_t ha_flags, ha_min_key_size; uint16_t ha_handle_id; };
struct ble_store_key_sec { int peer_addr; };
struct ble_store_value_sec { int ltk_present; };
struct ble_hs_conn_addrs { int peer_id_addr; };
struct ble_hs_conn { struct ble_gap_sec_state bhc_sec_state; };
static struct { int sm_sc_only; } ble_hs_cfg = { 1 };
static struct ble_gap_sec_state link_state;
static struct ble_att_svr_entry entries[16];
static uint16_t last_handle, ble_hs_max_client_configs = 8;
static int ble_gatts_num_cfgable_chrs;
static const ble_uuid_t *uuid_chr, *uuid_ccc;
static uint8_t perm_flags = BLE_ATT_F_READ | BLE_ATT_F_WRITE;
static void ble_hs_lock(void) {}
static void ble_hs_unlock(void) {}
static struct ble_hs_conn *ble_hs_conn_find(uint16_t h) { (void)h; return NULL; }
static void ble_hs_conn_addrs(struct ble_hs_conn *c, struct ble_hs_conn_addrs *a) { (void)c; a->peer_id_addr = 0; }
static int ble_store_read_peer_sec(struct ble_store_key_sec *k, struct ble_store_value_sec *v) { (void)k; v->ltk_present = 1; return 0; }
static int ble_gap_authorize_event(uint16_t h, uint16_t a, int r) { (void)h; (void)a; (void)r; return 0; }
static void ble_att_svr_get_sec_state(uint16_t h, struct ble_gap_sec_state *s) { (void)h; *s = link_state; }
static void ble_gatts_clt_cfg_access(void) {}
static void ble_gatts_chr_def_access(void) {}
static void ble_gatts_chr_val_access(void) {}
static int ble_gatts_chr_is_sane(const struct ble_gatt_chr_def *c) { (void)c; return 1; }
static int ble_gatts_register_cpfds(struct ble_gatt_cpfd *c) { (void)c; return 0; }
static int ble_gatts_register_dsc(const struct ble_gatt_svc_def *s, const struct ble_gatt_chr_def *c,
                                  const struct ble_gatt_dsc_def *d, uint16_t h, ble_gatt_register_fn *f, void *a) {
    (void)s; (void)c; (void)d; (void)h; (void)f; (void)a; return 0;
}
static int ble_att_svr_register(const ble_uuid_t *uuid, uint8_t flags, uint8_t key, uint16_t *handle, void (*cb)(void), void *arg) {
    (void)uuid; (void)cb; (void)arg;
    ++last_handle;
    entries[last_handle] = (struct ble_att_svr_entry){ flags, key, last_handle };
    if (handle) *handle = last_handle;
    return 0;
}
#include "nimble.inc"

static int subscribe(uint16_t handle, unsigned encrypted, unsigned authenticated, unsigned key) {
    uint8_t error = 0;
    link_state = (struct ble_gap_sec_state){ encrypted, authenticated, 1, key, 0 };
    ble_att_svr_check_perms(1, 0, &entries[handle], &error);
    return error;
}
int main(void) {
    struct ble_gatt_svc_def service = { 0 };
    struct ble_gatt_chr_def changed = { .flags = BLE_GATT_CHR_F_INDICATE };
    struct ble_gatt_chr_def reply = { .flags = BLE_GATT_CHR_F_NOTIFY | BLE_GATT_CHR_F_READ |
                                               BLE_GATT_CHR_F_READ_ENC | BLE_GATT_CHR_F_READ_AUTHEN };
    assert(!ble_gatts_register_chr(&service, &changed, NULL, NULL));
    assert(!ble_gatts_register_chr(&service, &reply, NULL, NULL));
    /* Each characteristic is declaration, value, subscription. */
    if (last_handle != 6) return 2;
    if (subscribe(3, 0, 0, 0)) return 3;                 /* Service Changed keeps its behavior. */
    if (subscribe(6, 1, 1, 16)) return 4;                /* Paired phone. */
    if (!subscribe(6, 0, 0, 0)) return 12;               /* Unencrypted link. */
    if (!subscribe(6, 0, 1, 16)) return 13;
    if (!subscribe(6, 1, 0, 16)) return 14;              /* Encrypted without a passkey. */
    if (subscribe(6, 1, 1, 15) != BLE_ATT_ERR_INSUFFICIENT_KEY_SZ) return 15;
    return 0;
}
