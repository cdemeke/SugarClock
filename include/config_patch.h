#pragma once
#include "config_manager.h"
#include "libre_patient.h"
#include <ArduinoJson.h>
// Patch only supplied fields. No I/O. Error is a stable field/reason identifier.
// A newly selected Libre person must appear in `people`, the tested list for
// the configured account; without it any new selection is rejected.
const char* config_patch(AppConfig& candidate, JsonObjectConst patch, bool web=false,
                         const LibrePatientSnapshot* people=nullptr);
void config_public(JsonObject output, const AppConfig& config);
void config_schema(JsonArray output);
// Skip visible fields, append up to limit, and report whether another field follows.
bool config_schema_slice(JsonArray output, size_t skip, size_t limit);

bool config_source_changed(const AppConfig& before, const AppConfig& after);
