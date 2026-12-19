#pragma once
#include "config_manager.h"
#include "http_client.h"

// Complete stale frame, using the actual persisted settings and reading types.
void glucose_render_stale(const GlucoseReading& reading, const AppConfig& config,
                          uint8_t brightness);

// Clear and draw one valid reading without publishing a partial frame.
void glucose_draw_reading(const GlucoseReading& reading, const AppConfig& config, uint16_t color);
