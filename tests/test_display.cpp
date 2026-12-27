#include "display.h"
#include "FastLED.h"
#include <cassert>
FakeLEDs FastLED;
static uint32_t now = 0;
unsigned long millis() {return now;}

static void submit(bool transfer, uint8_t brightness) {
    const int before = FastLED.shows;
    display_begin_frame();
    display_show();
    display_end_frame();
    assert(FastLED.shows == before + int(transfer));
    assert(FastLED.brightness == brightness);
}
int main() {
 display_init();assert(FastLED.shows==1); // Boot still displays immediately.
 display_begin_frame();display_end_frame();assert(FastLED.shows==1);
 display_begin_frame();
 display_clear();display_draw_text("READING",0,0,1);display_show();
 assert(FastLED.shows==1); // The intermediate glucose image never reaches LEDs.
 display_clear();display_set_transition_level(255);
 display_draw_text("PAIR",0,0,1);display_show();
 assert(FastLED.shows==1);
 display_end_frame();assert(FastLED.shows==2);
 assert(FastLED.last[0].r=='P' && FastLED.last[3].r=='R' && FastLED.last[4].r==0);
 assert(FastLED.brightness==40); // Pairing does not modify configured brightness.
 display_end_frame();assert(FastLED.shows==2); // No duplicate commit.
 display_begin_frame();
 display_clear();display_draw_text("123456",0,0,1);display_show();
 display_end_frame();assert(FastLED.shows==3 && FastLED.last[5].r=='6');
 // If an urgent alert owns the frame, no pairing layer replaces it.
 display_begin_frame();
 display_clear();display_draw_text("ALERT",0,0,1);display_show();
 display_end_frame();assert(FastLED.shows==4 && FastLED.last[0].r=='A');
 display_begin_frame();display_end_frame();assert(FastLED.shows==4);
 display_show();assert(FastLED.shows==5); // Non-composed callers still work.

 // Brightness-only alarm pulse and fade edges must update immediately.
 submit(false, 40);
 const int before_force = FastLED.shows;
 display_begin_frame();
 display_show(true);
 display_show(); // A later layer can't cancel the forced transfer.
 assert(FastLED.shows == before_force);
 display_end_frame();
 assert(FastLED.shows == before_force + 1);
 submit(false, 40); // Force applies to just one composed frame.
 display_set_brightness(200);
 submit(true, 200);
 display_set_brightness(40);
 submit(true, 40);
 display_set_transition_level(128);
 submit(true, 20);
 display_set_transition_level(127);
 submit(true, 20); // First repeat.
 submit(false, 20); // Same rounded output, too soon for the extra attempt.
 display_set_transition_level(0);
 submit(true, 0);
 display_set_transition_level(255);
 submit(true, 40);

 // A missed alarm flash must be restored on the next submission. An empty
 // loop neither consumes the repeat nor sends anything to the LEDs.
 FastLED.drops_remaining = 1;
 display_set_brightness(200);
 submit(true, 40);
 const int attempts = FastLED.shows;
 display_begin_frame();
 display_end_frame();
 assert(FastLED.shows == attempts);
 now += 50;
 submit(true, 200);
 submit(false, 200);

 // If newer content arrives instead, send that content and repeat it.
 FastLED.drops_remaining = 1;
 display_draw_text("OLD", 0, 0, 1);
 submit(true, 200);
 assert(FastLED.last[0].r == 'A');
 display_draw_text("NEW", 0, 0, 1);
 submit(true, 200);
 assert(FastLED.last[0].r == 'N');
 submit(true, 200);
 submit(false, 200);

 // Lose all three attempts. The delayed retry must not push back the periodic
 // refresh, even across millis() wrap, or start another series of repeats.
 FastLED.drops_remaining = 3;
 display_set_brightness(40);
 now = UINT32_MAX - 549;
 submit(true, 200);
 now = UINT32_MAX - 499;
 submit(true, 200);
 now += 24;
 submit(false, 200);
 ++now;
 submit(true, 200);
 assert(FastLED.drops_remaining == 0);
 now = 99;
 submit(false, 200);
 now = 100;
 submit(true, 40);
 submit(false, 40);

 // An immediate direct send restarts the periodic refresh interval.
 now = 600;
 display_show();
 now = 700;
 submit(false, 40);
 now = 1200;
 submit(true, 40);

 // A pairing layer replaces both priority layers. It gets only the normal repeats.
 display_begin_frame();
 display_draw_glucose(135, 1, false);
 display_show();
 display_clear();
 display_draw_text("ALERT", 0, 0, 1);
 display_show();
 display_extend_retries();
 display_clear();
 display_draw_text("PAIR", 0, 0, 1);
 display_show();
 display_end_frame();
 assert(FastLED.last[0].r == 'P');
 now += 50;
 submit(true, 40);
 now += 50;
 submit(true, 40);
 now += 50;
 submit(false, 40);
}
