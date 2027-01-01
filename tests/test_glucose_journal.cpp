#include <cassert>
#include <cstdint>
#include <cstddef>
#include <cstring>
#include <vector>
#include "config_journal_layouts.inc"
static_assert(offsetof(AppConfig, night_disable_auto_cycle) == sizeof(PreviousAppConfig),
              "Appended settings must not consume padding from the previous journal");
static_assert(offsetof(AppConfig, alert_mode) == sizeof(PreAlertAppConfig),
              "The pre-alert journal includes the Libre record's trailing padding");
constexpr uint32_t CONFIG_MAGIC=1234;
AppConfig config{};
struct Prefs {
 std::vector<unsigned char> bytes;
 bool v2=false;
 bool isKey(const char* key) { return !strcmp(key,v2 ? "pending_v2":"pending_v1") && !bytes.empty(); }
 bool remove(const char*) { bytes.clear();return true; }
 size_t getBytesLength(const char* key) {assert(!strcmp(key,v2 ? "pending_v2":"pending_v1"));return bytes.size();}
 size_t getBytes(const char*,void* out,size_t n) {assert(n<=bytes.size());memcpy(out,bytes.data(),n);return n;}
} prefs;
unsigned saves=0;
bool config_save() {++saves;return true;}
void recover() {
#include "glucose_journal.inc"
}
int main() {
 AppConfig journal{};
 strcpy(journal.dexcom_password,"keep-secret");
 journal.alert_enabled=true;journal.magic=CONFIG_MAGIC;
 journal.alert_mode=2;strcpy(journal.device_name,"Journal Clock");
 const auto* bytes=reinterpret_cast<const unsigned char*>(&journal);
 const size_t libre_end=offsetof(PreAlertAppConfig,libre_patient_name)+sizeof(journal.libre_patient_name);
 assert(libre_end < sizeof(PreAlertAppConfig)); // exercise real trailing padding
 // Every supported released-main prefix preserves newly loaded NVS settings.
 for(bool v2:{false,true}) for(bool loaded_pause:{false,true}) {
  prefs.v2=v2;
  for(size_t length:{offsetof(AppConfig,glucose_enabled),offsetof(AppConfig,ambient_style),
                     sizeof(PreAlertAppConfig),offsetof(AppConfig,device_name),sizeof(PreviousAppConfig)}) {
   config={};config.night_disable_auto_cycle=loaded_pause;
   config.glucose_enabled=false;config.ambient_style=2;config.alert_mode=1;
   strcpy(config.device_name,"NVS Clock");
   prefs.bytes.assign(bytes,bytes+length);
   // An old Libre record's padding must never become pause or alert_mode.
   if(length==sizeof(PreAlertAppConfig))
    for(size_t i=libre_end;i<length;++i) prefs.bytes[i]=0xff;
   const unsigned before=saves;recover();assert(saves==before+1);
   assert(!strcmp(config.dexcom_password,"keep-secret"));
   assert(config.night_disable_auto_cycle==loaded_pause);
   const bool predates_glucose=length==offsetof(AppConfig,glucose_enabled);
   assert(config.glucose_enabled==predates_glucose);
   assert(config.alert_enabled==predates_glucose);
   assert(config.ambient_style==(length<=offsetof(AppConfig,ambient_style) ? 2:0));
   assert(config.alert_mode==(length<=offsetof(AppConfig,alert_mode) ? 1:2));
   assert(!strcmp(config.device_name,length<=offsetof(AppConfig,device_name) ? "NVS Clock":"Journal Clock"));
  }
  // Current journal overrides either loaded pause value, in both directions.
  for(bool saved_pause:{false,true}) {
   journal.night_disable_auto_cycle=saved_pause;
   config.night_disable_auto_cycle=loaded_pause;
   prefs.bytes.assign(bytes,bytes+sizeof(journal));
   const unsigned before=saves;recover();
   assert(saves==before+1 && config.night_disable_auto_cycle==saved_pause);
  }
 }
 // Unknown length and invalid magic must not apply any configuration.
 const unsigned before=saves;
 prefs.bytes.resize(2);recover();assert(saves==before);
 journal.magic=0;prefs.bytes.assign(bytes,bytes+sizeof(journal));
 recover();assert(saves==before);
}
