#include "display.h"
#include "FastLED.h"
#include <cassert>
static unsigned long now=0;
unsigned long millis() {return now;}
FakeLEDs FastLED;
static bool enabled=true,suspended=false,secure=false,admission=true;
static bool updating=false,buzzing=false,urgent=false;
static uint32_t passkeyUntil=0,passkey=123456,identifyUntil=0;
static char identity[20]="DC20F8319D48";
struct Reading {bool valid=true;int glucose=100;} reading;
struct Config {bool glucose_enabled=true;int thresh_urgent_low=55,thresh_urgent_high=300;} cfg;
bool windowOpen() {return admission;}
bool ota_is_busy() {return updating;}
bool buzzer_is_active() {return buzzing;}
bool notify_is_urgent() {return urgent;}
static bool stale=false;
bool engine_urgent_low_active() {return cfg.glucose_enabled && reading.valid && !stale && reading.glucose<cfg.thresh_urgent_low;}
// The test runner supplies the actual renderer body from ble_manager.cpp.
#include "ble_render.inc"
static void frame(char expected, bool transfer=true) {
 int before=FastLED.shows;
 display_begin_frame();display_clear();display_draw_text("GLUCOSE",3,0,1);display_show();
 ble_render();assert(FastLED.shows==before);
 display_end_frame();assert(FastLED.shows==before+int(transfer));
 assert(FastLED.last[3].r==expected);
}
int main() {
 display_init();
 // PAIR repeats at 1 and 26. The extra attempt leaves the 601 ms refresh intact.
 for(now=0;now<4000;++now) frame('P',now==0 || now==26 || now%600==1);
 frame('P',false);
 assert(display_get_brightness()==40);
 suspended=true;enabled=false;frame('W');enabled=true;suspended=false;
 admission=false;frame('G');admission=true;
 secure=true;frame('G');secure=false;
 updating=true;frame('G',false);updating=false;
 buzzing=true;frame('G',false);buzzing=false;
 urgent=true;frame('G',false);urgent=false;
 reading.glucose=40;frame('G',false);stale=true;frame('P');stale=false;reading.glucose=350;frame('P');reading.glucose=100;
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

 // A stale low releases the display to a pending passkey. Losing the first
 // six transfers must not leave the obsolete reading until a periodic refresh.
 reading.glucose=40;
 passkeyUntil=now+30000;
 display_begin_frame();
 display_draw_glucose(reading.glucose,1,false);
 display_show();
 ble_render();
 display_end_frame();
 const auto low=FastLED;
 stale=true;
 FastLED.drops_remaining=6;
 for(unsigned ms=0;ms<=601;++ms) {
  ++now;
  const int before=FastLED.shows;
  display_begin_frame();
  ble_render();
  display_end_frame();
  const bool send=ms==0 || (ms<=126 && ms%25==1) || ms==601;
  assert(FastLED.shows==before+int(send));
  assert((memcmp(low.last,FastLED.last,sizeof(low.last))==0)==(ms<126));
 }
}
