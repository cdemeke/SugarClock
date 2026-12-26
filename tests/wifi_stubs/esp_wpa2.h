#pragma once
#include <cstdint>
constexpr int ESP_EAP_TTLS_PHASE2_MSCHAPV2 = 0;
inline void esp_wifi_sta_wpa2_ent_set_identity(const uint8_t*, int) {}
inline void esp_wifi_sta_wpa2_ent_set_username(const uint8_t*, int) {}
inline void esp_wifi_sta_wpa2_ent_set_password(const uint8_t*, int) {}
inline void esp_wifi_sta_wpa2_ent_set_ca_cert(const uint8_t*, int) {}
inline void esp_wifi_sta_wpa2_ent_clear_ca_cert() {}
inline void esp_wifi_sta_wpa2_ent_set_ttls_phase2_method(int) {}
inline void esp_wifi_sta_wpa2_ent_set_disable_time_check(bool) {}
inline void esp_wifi_sta_wpa2_ent_enable() {}
inline void esp_wifi_sta_wpa2_ent_disable() {}
