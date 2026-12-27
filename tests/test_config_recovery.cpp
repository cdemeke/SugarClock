#include <cassert>
#include <cstring>
#include <map>
#include <string>
#include <vector>
#include "config_manager.h"
#include "config_transaction.h"
#include "companion.h"
#include "display.h"
#include "buttons.h"

constexpr unsigned CONFIG_MAGIC=0x474C5543;
AppConfig config{},committed{};
bool durable=false,settings_saved=false;
void config_lock() {}
void config_unlock() {}
struct Preferences {
    bool failJournal=false,failMirror=false,failAuto=false,failCleanup=false;
    unsigned magic=0,puts=0,reads=0,journals=0,removes=0;
    bool legacy=false,autoBrightness=false;
    unsigned char brightness=0;
    std::vector<unsigned char> journal;
    std::map<std::string,std::string> strings;
    size_t putBytes(const char*,const void* data,size_t size) {
        ++puts;++journals;
        if(failJournal) return 0;
        const auto* bytes=static_cast<const unsigned char*>(data);
        journal.assign(bytes,bytes+size);return size;
    }
    size_t putString(const char* key,const char* value) {++puts;strings[key]=value;return strlen(value);}
    std::string getString(const char* key,const char* fallback) {++reads;return strings.count(key) ? strings[key]:fallback;}
    size_t putUInt(const char* key,unsigned value) {
        ++puts;if(!strcmp(key,"magic")) magic=value;return 4;
    }
    unsigned getUInt(const char*,unsigned) {++reads;return magic;}
    template<class T> size_t putULong(const char*,T) {++puts;return 4;}
    template<class T> size_t putInt(const char*,T) {++puts;return 4;}
    size_t putBool(const char* key,bool value) {
        ++puts;
        if(!strcmp(key,"auto_brt")) {
            if(failAuto) return 0;
            autoBrightness=value;
        }
        return 1;
    }
    size_t putUChar(const char* key,unsigned char value) {
        ++puts;
        if(!strcmp(key,"brightness")) {
            if(failMirror) return 0;
            brightness=value;
        }
        return 1;
    }
    bool isKey(const char* key) {++reads;return !strcmp(key,"pending_v1") ? legacy : !journal.empty();}
    bool remove(const char* key) {
        ++removes;
        if(failCleanup) return false;
        if(!strcmp(key,"pending_v1")) legacy=false;
        else journal.clear();
        return true;
    }
} prefs;
struct {
    void println(const char*) {}
    void printf(const char*,int) {}
} Serial;
#include "config_save.inc"

// Exercise the production event dispatch, including gestures that consume a tap.
AppConfig& config_get() { return config; }
enum { STATE_GLUCOSE_DISPLAY, STATE_CONNECTION_INFO_DISPLAY };
int screen=STATE_GLUCOSE_DISPLAY;
bool sounding=false;
unsigned snoozes=0,displays=0,putsAtDisplay=0;
bool engine_alert_sounding() { return sounding; }
void engine_snooze_alerts() { ++snoozes; }
int engine_get_state() { return screen; }
void engine_dismiss_connection_info() { screen=STATE_GLUCOSE_DISPLAY; }
void engine_show_connection_info() { screen=STATE_CONNECTION_INFO_DISPLAY; }
void ble_pairing_window() { assert(false); }
void engine_toggle_mode_prev() { assert(false); }
void engine_right_button_action() { assert(false); }
void engine_clear_force() { assert(false); }
void engine_set_default_mode(int) { assert(false); }
void engine_right_long_action() { assert(false); }
void display_set_brightness(uint8_t value) {
    assert(config.brightness==value && !config.auto_brightness);
    ++displays;
    putsAtDisplay=prefs.puts;
}
void dispatch(ButtonEvent evt) {
    #include "button_event.inc"
}

void test_brightness_button() {
    prefs={};config={};
    config.magic=CONFIG_MAGIC;config.brightness=40;config.auto_brightness=true;
    assert(config_save());
    const unsigned full=prefs.puts;
    sounding=true;
    dispatch(BTN_MIDDLE_SHORT);dispatch(BTN_MIDDLE_DOUBLE);
    assert(snoozes==2 && screen==STATE_GLUCOSE_DISPLAY);
    sounding=false;
    dispatch(BTN_MIDDLE_DOUBLE);dispatch(BTN_MIDDLE_SHORT);
    assert(screen==STATE_GLUCOSE_DISPLAY && displays==0 && prefs.puts==full);
    assert(config.brightness==40 && config.auto_brightness);

    auto press=[&](unsigned expectedPuts) {
        const unsigned puts=prefs.puts,reads=prefs.reads,shown=displays;
        dispatch(BTN_MIDDLE_SHORT);
        assert(displays==shown+1 && putsAtDisplay==puts);
        assert(prefs.puts==puts+expectedPuts && durable && prefs.journal.empty());
        if(expectedPuts==3) assert(prefs.reads==reads+4);
        assert(prefs.brightness==config.brightness && !prefs.autoBrightness);
    };
    press(full);
    assert(config.brightness==100);
    const int levels[]={200,10,40,100};
    const unsigned removals=prefs.removes;
    for(int i=0;i<1000;++i) {
        press(3);
        assert(config.brightness==levels[i%4]);
    }
    assert(prefs.removes==removals+1000);
    config.brightness=40; // Cycle back to the committed value, still save.
    press(3);
    ++config.alert_low;press(full);
    strcpy(config.device_name,"Kitchen");press(full);
    assert(prefs.strings.at("dev_name")=="Kitchen");
    prefs.legacy=true;press(full);
    prefs.journal.push_back(1);press(full);
    prefs.magic=0;press(full);
    const unsigned before=prefs.puts;
    assert(config_save() && prefs.puts==before+full);
    press(full);

    for(int failure=0;failure<4;++failure) {
        prefs.failJournal=failure==0;
        prefs.failMirror=failure==1;
        prefs.failAuto=failure==2;
        prefs.failCleanup=failure==3;
        const auto previous=config.brightness;
        dispatch(BTN_MIDDLE_SHORT);
        assert(!durable);
        if(prefs.failJournal) {
            assert(prefs.journal.empty() && config.brightness==previous);
        } else {
            assert(config.brightness!=previous && prefs.journal.size()==sizeof(config));
            assert(!memcmp(prefs.journal.data(),&config,sizeof(config)));
            prefs.failJournal=true;
            dispatch(BTN_MIDDLE_SHORT);
            assert(!memcmp(prefs.journal.data(),&config,sizeof(config)));
        }
        prefs.failJournal=prefs.failMirror=prefs.failAuto=prefs.failCleanup=false;
        press(full);
    }
}

void test_settings_repeats() {
    // Loading a clamped value can leave these equal without saving that value.
    config.magic=prefs.magic=CONFIG_MAGIC;
    config.poll_interval_sec=15;config.brightness=40;
    AppConfig candidate=committed=config;
    durable=true;
    assert(config_save_settings(candidate));
    const unsigned fullSave=prefs.puts;
    assert(fullSave>3 && prefs.reads>4 && prefs.journals==1 && prefs.removes==1);
    for(int i=0;i<10000;++i) assert(config_save_settings(candidate));
    assert(prefs.puts==fullSave && prefs.journals==1 && prefs.removes==1);
    for(int i=0;i<10000;++i) {
        if(i%3!=0) candidate.brightness^=1;
        if(i%3!=1) candidate.auto_brightness=!candidate.auto_brightness;
        unsigned puts=prefs.puts,reads=prefs.reads;
        assert(config_save_settings(candidate));
        assert(prefs.puts==puts+3 && prefs.reads==reads+4);
        assert(prefs.brightness==candidate.brightness && prefs.autoBrightness==candidate.auto_brightness);
        assert(durable && prefs.journal.empty());
    }
    assert(prefs.journals==10001 && prefs.removes==10001);

    auto expectSave=[&] {
        unsigned before=prefs.puts;
        assert(config_save_settings(candidate) && prefs.puts==before+fullSave);
        assert(durable && !prefs.legacy && prefs.journal.empty());
    };
    config.brightness=candidate.brightness=50; // Unsaved RAM matches the candidate.
    expectSave();
    config.brightness=60; // Only the candidate matches the last commit.
    expectSave();
    assert(config.brightness==50);
    ++candidate.brightness;++candidate.poll_interval_sec;expectSave();
    ++candidate.brightness;candidate.show_delta=!candidate.show_delta;expectSave();
    ++candidate.brightness;
    candidate.device_name[sizeof(candidate.device_name)-1]='x';
    expectSave();
    prefs.magic=0;expectSave();
    candidate.magic=0;expectSave();expectSave();
    candidate.magic=CONFIG_MAGIC;expectSave();
    prefs.legacy=true;expectSave();
    prefs.journal.push_back(1);expectSave();
    unsigned before=prefs.puts;
    assert(config_save() && prefs.puts==before+fullSave); // Always force direct saves.
    expectSave();

    for(int failure=0;failure<4;++failure) {
        prefs.failJournal=failure==0;
        prefs.failMirror=failure==1;
        prefs.failAuto=failure==2;
        prefs.failCleanup=failure==3;
        const AppConfig previous=config;
        ++candidate.brightness;
        candidate.auto_brightness=!candidate.auto_brightness;
        assert(!config_save_settings(candidate) && !durable);
        if(prefs.failJournal) {
            assert(prefs.journal.empty() && !memcmp(&config,&previous,sizeof(config)));
        } else {
            assert(prefs.journal.size()==sizeof(config));
            assert(!memcmp(prefs.journal.data(),&candidate,sizeof(config)));
            assert(!memcmp(&config,&candidate,sizeof(config)));
        }
        // Retry the actual rollback or recovery snapshot, even when RAM agrees.
        candidate=config;
        prefs.failJournal=prefs.failMirror=prefs.failAuto=prefs.failCleanup=false;
        expectSave();
    }

    // A different padding byte cannot be assumed to be part of brightness.
    constexpr size_t padding=offsetof(AppConfig,wifi_validate_ca)+sizeof(bool);
    if(padding<offsetof(AppConfig,data_source)) {
        reinterpret_cast<unsigned char*>(&candidate)[padding]^=1;
        ++candidate.brightness;expectSave();
    }
}

int main() {
    test_settings_repeats();
    test_brightness_button();
    for(bool cleanupFailure:{false,true}) {
        prefs={};config={};committed={};config.magic=CONFIG_MAGIC;config.brightness=20;
        assert(config_save() && durable && committed.brightness==20);
        config.brightness=80;
        prefs.failMirror=!cleanupFailure;prefs.failCleanup=cleanupFailure;
        assert(!config_save() && !durable);
        assert(config.brightness==80 && committed.brightness==80);
        // A newer edit cannot replace the redo journal. Runtime must roll back
        // to the same complete snapshot a reboot would recover, not to 20.
        prefs.failJournal=true;config.brightness=99;
        assert(!config_save() && !durable && config.brightness==80);
        AppConfig rebooted{};assert(prefs.journal.size()==sizeof(rebooted));
        memcpy(&rebooted,prefs.journal.data(),sizeof(rebooted));
        assert(memcmp(&rebooted,&config,sizeof(config))==0);
        prefs.failJournal=prefs.failMirror=prefs.failCleanup=false;
        assert(config_save() && durable && prefs.journal.empty());
        config.brightness=120;prefs.failJournal=true;
        assert(!config_save() && config.brightness==80);
    }
}
