# Google Play Store Listing Kit — SugarClock for Android

Use the fields and assets in this folder to replace the default `(unreviewed)` placeholder page in **Google Play Console**.

> **Package ID:** `com.sugarclock.companion` (create a new Play Console app with this package ID so Android, iOS, and `https://sugarclock.com/privacy/` match).

---

## 1. Main Store Listing (`Grow → Store presence → Main store listing`)

- **App name (≤30 chars):**
  ```
  SugarClock
  ```
- **Short description (≤80 chars):**
  ```
  Set up and personalize your SugarClock display over Bluetooth and local Wi-Fi.
  ```
- **Full description (≤4,000 chars):**
  ```
  Your glucose, at a glance — set up and personalize your SugarClock in about two minutes.

  SugarClock is the Android companion app for a compatible SugarClock LED display (Ulanzi TC001 running SugarClock firmware; hardware required and sold separately). Pair nearby clocks over Bluetooth, connect them to Wi-Fi, and manage every setting from your phone.

  KEEP YOUR CLOCKS TOGETHER
  Save and name multiple clocks across your home or office. Switch between clocks without hunting for IP addresses or joining temporary Wi-Fi networks.

  LIVE DISPLAY MIRROR & INSTANT CONTROL
  See what is currently showing on your clock in real time, check Wi-Fi and reading health at a glance, and run built-in diagnostics if readings ever stop.

  EDIT AT YOUR PACE
  Adjust settings even while away from your clock, review a clear side-by-side summary of pending changes, discard individual edits, and send everything to your clock in one tap.

  MAKE IT YOURS
  • Blood Sugar: Connect Dexcom Share, FreeStyle Libre (LibreLinkUp), Nightscout, or try sample Demo readings.
  • Alarms: Set low, high, and urgent thresholds with visual range indicators and test alerts.
  • Pixel Pets: Choose from seven animated companions (Pip, Boo, Mochi, Sprout, Pebble, Inky, Maple).
  • Display & Clock Modes: Tune brightness, 12/24-hour time, timezone, Weather, Pomodoro, Stopwatch, and Countdown.
  • Wi-Fi & Firmware Updates: Connect to home or enterprise (WPA2-Enterprise) Wi-Fi and check for signed firmware updates.

  LET YOUR CLOCK GET ON WITH ITS DAY
  Once configured, your SugarClock fetches readings directly over its own Wi-Fi connection. Its display and alerts keep running independently even when your phone is away or the app is closed. No SugarClock account or subscription is required.

  IMPORTANT NOTICE
  Requires Android 8.0 or later and a compatible SugarClock device. SugarClock configures a companion display only and is for informational purposes. It does not measure glucose, diagnose or treat any condition, calculate insulin doses, or replace your primary glucose monitoring device or its alarms. Always consult a qualified healthcare professional for medical advice, diagnoses, and treatment decisions.
  ```

### Graphics to Upload
| Play Console Slot | File | Dimensions |
|---|---|---|
| **App icon** | `app-icon-512.png` | 512 × 512 px (RGB PNG) |
| **Feature graphic** | `feature-graphic-1024x500.png` | 1024 × 500 px (RGB PNG) |
| **Phone screenshots** (upload all 6) | `screenshots/01-welcome.png` … `06-diagnostics.png` | 1080 × 1920 px (Storefront-framed RGB PNG) |

---

## 2. Remove the "Unrated", "No information available", & "(unreviewed)" Badges (`Policy and programs → App content`)

Complete these 4 sections in **Google Play Console → App content** (takes ~5–10 minutes total):

1. **Privacy policy**
   - Provide your live privacy policy URL (e.g., `https://sugarclock.com/privacy/` or the same hosted privacy policy used for iOS).
2. **Data safety** *(replaces "No information available")*
   - **Does your app collect or share any of the required user data types?** → **No** (the Android app stores clock settings and provider credentials encrypted locally in Android Keystore and communicates directly with your local SugarClock device over Bluetooth LE / local LAN Wi-Fi; it does not send user data to SugarClock analytics or ad servers).
   - *(Note: If your privacy policy notes optional firmware fleet status reporting from the hardware clock itself, document that in your privacy policy URL while accurately reflecting the Android app's on-device-only data handling.)*
3. **Content rating** *(replaces "Unrated — Warning: content has not yet been rated")*
   - Fill out the IARC questionnaire (Utility / Companion app, no violence/sexual content/gambling/user-generated social feeds) → receives **Everyone / PEGI 3**.
4. **Health apps declaration & Target audience**
   - Declare as a companion display / health utility (not a medical device, does not diagnose/treat/measure glucose directly).
   - Set **Target audience** appropriately (e.g., 13+ or 18+ depending on your preference so you don't trigger Families Policy review).
5. **App access (`Policy and programs → App content → App access`)**
   - Select **All or some functionality is restricted** (hardware-gated) or provide reviewer instructions so Google's review team doesn't reject the app for requiring a physical SugarClock:
     ```
     SugarClock is a companion setup and configuration utility for physical SugarClock LED display hardware (Ulanzi TC001 running SugarClock firmware; sold separately). No user account or login is required to use the SugarClock app itself.

     Without a physical SugarClock device nearby, reviewers can inspect the Welcome onboarding flow, Bluetooth/Wi-Fi discovery screens, the Privacy Policy link, the non-medical-device notice, and the Help & Troubleshooting guide (accessible via the "?" button on Welcome or My Clocks). Pairing over Bluetooth LE or connecting over local LAN Wi-Fi requires a powered SugarClock display.
     ```
6. **Submit a Closed Testing release** *(removes `(unreviewed)` and "unverified test build" warning)*
   - **Internal testing** tracks are intentionally never reviewed by Google, so Play always appends `(unreviewed)` and hides your icon/title from testers until the app has passed at least one review.
   - Uploading your signed `.aab` (`android/app/build/outputs/bundle/release/app-release.aab`) to **Closed testing** and submitting for review clears `(unreviewed)` and renders the full polished Play Store page!
   - *(If your developer account is a personal account created on or after Nov 13, 2023, Google requires at least **12 testers** opted-in continuously for **14 consecutive days** in Closed testing before Production access unlocks.)*
