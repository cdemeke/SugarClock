#include "display.h"
#include "FastLED.h"
#include <atomic>
#include <cassert>
#include <initializer_list>
static unsigned long now=0;
unsigned long millis() {return now;}
FakeLEDs FastLED;
static bool enabled=true,suspended=false,dormant=false,secure=false,admission=true;
static bool updating=false,buzzing=false,urgent=false,apMode=false;
static std::atomic<uint32_t> passkeyUntil{0},passkey{123456},identifyUntil{0};
static char identity[20]="DC20F8319D48";
struct Reading {bool valid=true;int glucose=100;} reading;
struct Config {bool glucose_enabled=true;int thresh_urgent_low=55,thresh_urgent_high=300;} cfg;
bool windowOpen() {return admission;}
bool ota_is_busy() {return updating;}
bool buzzer_is_active() {return buzzing;}
bool notify_is_urgent() {return urgent;}
bool wifi_is_ap_mode() {return apMode;}
static bool stale=false;
bool engine_urgent_low_active() {return cfg.glucose_enabled && reading.valid && !stale && reading.glucose<cfg.thresh_urgent_low;}
// The test runner supplies the actual renderer body from ble_manager.cpp.
#include "ble_render.inc"
static void frame(char expected) {
 int before=FastLED.shows;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();
 ble_render();assert(FastLED.shows==before);
 display_end_frame();assert(FastLED.shows==before+1);
 assert(FastLED.last[3].r==expected);
}
int main() {
 display_init();
 for(auto t:{0UL,600UL,1500UL,3999UL,4000UL}) {now=t;frame('P');}
 assert(display_get_brightness()==40);
 suspended=true;enabled=false;frame('W');enabled=true;suspended=false;
 // Dormant BLE waking for an on-demand pairing gesture shows WAIT until NimBLE starts.
 dormant=true;enabled=false;frame('W');dormant=false;enabled=true;
 admission=false;frame('G');admission=true;
 secure=true;frame('G');secure=false;
 updating=true;frame('G');updating=false;
 buzzing=true;frame('G');buzzing=false;
 urgent=true;frame('G');urgent=false;
 reading.glucose=40;frame('G');stale=true;frame('P');stale=false;reading.glucose=350;frame('P');reading.glucose=100;
 enabled=false;frame('G');enabled=true;
 passkeyUntil=now+30000;
 display_begin_frame();display_clear();display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0); // Code pixels replace all normal/admission text.
 int lit=0;for(auto pixel:FastLED.last)if(pixel.r)++lit;assert(lit>0);
 // Urgent high still shows the passkey; urgent low still preempts it.
 reading.glucose=350;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0);
 lit=0;for(auto pixel:FastLED.last)if(pixel.r)++lit;assert(lit>0);
 reading.glucose=40;frame('G');reading.glucose=100;
 now=passkeyUntil;frame('P'); // Expired passkey is never left visible.
 assert(passkeyUntil.load()==0); // Cleared to prevent 24.85-day millis() wraparound.
 // Periodically shows the 6-char device suffix during open pairing.
 now=5000;
 display_begin_frame();display_clear();display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0);
 lit=0;for(auto pixel:FastLED.last)if(pixel.r)++lit;assert(lit>0);
 // Identify shows HI! even during open pairing admission, while yielding to passkeys and urgent glucose.
 passkeyUntil=0;admission=true;now=100;identifyUntil=now+3000;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r=='H');
 passkeyUntil=now+30000;
 display_begin_frame();display_clear();display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r!='H');
 passkeyUntil=0;admission=false;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r=='H');
 reading.glucose=40;frame('G');reading.glucose=100;
 now=identifyUntil;frame('G');
 // HTTP /api/identify still flashes HI! when BLE is dormant on a 0-bond clock.
 enabled=false;suspended=false;dormant=true;admission=false;identifyUntil=now+3000;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r=='H');
 dormant=false;
 // When the setup AP is also active, alternate PAIR/suffix (0..6.5s) with the
 // underlying setup banner (6.5..13s), while passkeys and HI! still preempt.
 enabled=true;admission=true;secure=false;apMode=true;passkeyUntil=0;identifyUntil=0;
 now=1000;frame('P');
 now=5000;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0);
 lit=0;for(auto pixel:FastLED.last)if(pixel.r)++lit;assert(lit>0);
 now=8000;frame('G');
 passkeyUntil=now+30000;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[3].r==0);
 passkeyUntil=0;identifyUntil=now+3000;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();ble_render();display_end_frame();
 assert(FastLED.last[7].r=='H');
 identifyUntil=0;apMode=false;
}
