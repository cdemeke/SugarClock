#include "settings_apply.h"
#include "config_patch.h"
#include "http_client.h"
#include "net_check.h"
#include "glucose_engine.h"
#include "display.h"
#include "time_engine.h"
#include "weather_client.h"
#include <string.h>

bool settings_apply(const AppConfig& candidate) {
    ConfigGuard guard;
    const bool cityChanged=strcmp(config_get().weather_city,candidate.weather_city)!=0;
    const bool weatherChanged=config_weather_changed(config_get(),candidate);
    const bool sourceChanged=config_source_changed(config_get(),candidate);
    config_get()=candidate;
    const bool saved=config_save();
    // Rejection can restore the committed config; a pending journal retains the
    // candidate. Use the actual outcome, never the pre-save candidate, for effects.
    const AppConfig& active=config_get();
    if(sourceChanged || !saved) {
        http_configuration_changed();
        netcheck_configuration_changed();
    }
    // A rejected save put the old weather settings back, so nothing changed.
    if(weatherChanged && !config_weather_changed(active,candidate)) {
        weather_settings_changed(cityChanged,active.weather_enabled && active.weather_city[0] &&
                                             active.weather_api_key[0]);
    }
    engine_rebuild_toggle_order();
    if(!active.auto_brightness) display_set_brightness(active.brightness);
    time_apply_timezone();
    return saved;
}
