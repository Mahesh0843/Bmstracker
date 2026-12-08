// BookMyShow "Avengers: Doomsday" tracker for ESP32-S3 (N16R8).
// Same rules as the Azure bot: one Telegram message only when a NEW show
// timing is added, with each theatre's own seat classes and prices.
//
// Arduino IDE settings for the N16R8 board (see esp32/README.md):
//   Board: "ESP32S3 Dev Module"   PSRAM: "OPI PSRAM"   Flash Size: "16MB (128Mb)"
//   Partition Scheme: "8M with spiffs (3MB APP/1.5MB SPIFFS)"
//   (settings are saved on flash in LittleFS, which needs a spiffs partition)
//   USB CDC On Boot: "Enabled"
// Libraries: ArduinoJson 7.x. Core: esp32 by Espressif 3.x.

#include <ArduinoJson.h>
#include <DNSServer.h>
#include <HTTPClient.h>
#include <LittleFS.h>
#include <WebServer.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <time.h>

#include "config.h"
#include "logic.h"

using namespace bms;

// ------------------------------------------------------------------ globals
static const char* API_BASE = "https://cinemas.bookmyshow.com/api";
static const char* API_UA = "bmstracker/1.0 (personal ticket alert bot)";
static const int SETUP_BTN_PIN = 0;  // hold the BOOT button at power-up to redo Wi-Fi setup

Config CFG;
State ST;
String wifiSsid, wifiPass, botToken, adminId;
std::set<std::string> subs;
long long tgOffset = 0;

String statusText = "⏳ First check is still running — try again in a minute.";
String seatsText = "💺 Seat classes aren't being tracked yet.";
String classesText = "no classes seen yet";

unsigned long nextCheckAt = 0;
unsigned long lastHeartbeat = 0;
unsigned long wifiLostSince = 0;
int failStreak = 0;
bool warnedBlocked = false;
bool firstRun = true;

const char* HELP =
    "🎬 Avengers: Doomsday — Hyderabad ticket alerts\n"
    "Prasads · Allu Cinemas · AMB Cinemas · AAA Cinemas · 17 & 18 Dec\n\n"
    "I'll message you the moment bookings open or new shows are added.\n\n"
    "/status — what's open right now\n"
    "/seats — which seat classes have seats, with prices\n"
    "/stop — stop alerts\n"
    "/start — resume alerts";

// ------------------------------------------------------------------- utils
void logln(const String& s) {
  struct tm t;
  if (getLocalTime(&t, 0)) {
    char b[24];
    strftime(b, sizeof b, "%d %b %H:%M:%S", &t);
    Serial.printf("[%s] %s\n", b, s.c_str());
  } else {
    Serial.printf("[%lus] %s\n", millis() / 1000, s.c_str());
  }
}

String toStr(const std::string& s) { return String(s.c_str()); }

// ----------------------------------------------------------------- storage
bool writeFileAtomic(const char* path, const String& body) {
  String tmp = String(path) + ".tmp";
  File f = LittleFS.open(tmp, "w");
  if (!f) return false;
  size_t n = f.print(body);
  f.close();
  if (n != body.length()) return false;
  LittleFS.remove(path);
  return LittleFS.rename(tmp, path);
}

bool readJson(const char* path, JsonDocument& doc) {
  File f = LittleFS.open(path, "r");
  if (!f) return false;
  DeserializationError e = deserializeJson(doc, f);
  f.close();
  return !e;
}

bool loadConfigFile() {
  JsonDocument d;
  if (!readJson("/cfg.json", d)) return false;
  wifiSsid = d["ssid"] | "";
  wifiPass = d["pass"] | "";
  botToken = d["token"] | "";
  adminId = d["admin"] | "";
  return wifiSsid.length() && botToken.length() && adminId.length();
}

void saveSubs() {
  JsonDocument d;
  JsonArray a = d.to<JsonArray>();
  for (auto& s : subs) a.add(s.c_str());
  String out;
  serializeJson(d, out);
  writeFileAtomic("/subs.json", out);
}

void loadSubs() {
  JsonDocument d;
  if (readJson("/subs.json", d))
    for (JsonVariant v : d.as<JsonArray>()) subs.insert(std::string(v.as<const char*>() ? v.as<const char*>() : ""));
  subs.erase("");
  subs.insert(adminId.c_str());
}

void saveState() {
  JsonDocument d;
  d["initialized"] = ST.initialized;
  JsonObject ever = d["ever"].to<JsonObject>();
  for (auto& kv : ST.ever) {
    JsonArray a = ever[kv.first.c_str()].to<JsonArray>();
    for (auto& sid : kv.second) a.add(sid.c_str());
  }
  JsonObject seen = d["seen"].to<JsonObject>();
  for (auto& kv : ST.seen) {
    JsonObject o = seen[kv.first.c_str()].to<JsonObject>();
    for (auto& p : kv.second) o[p.first.c_str()] = p.second.c_str();
  }
  String out;
  serializeJson(d, out);
  if (!writeFileAtomic("/state.json", out)) logln("⚠ could not save state");
}

void loadState() {
  JsonDocument d;
  if (!readJson("/state.json", d)) return;
  ST.initialized = d["initialized"] | false;
  for (JsonPair kv : d["ever"].as<JsonObject>())
    for (JsonVariant v : kv.value().as<JsonArray>()) ST.ever[kv.key().c_str()].insert(v.as<const char*>());
  for (JsonPair kv : d["seen"].as<JsonObject>()) {
    auto& m = ST.seen[kv.key().c_str()];
    for (JsonPair p : kv.value().as<JsonObject>()) m[p.key().c_str()] = p.value().as<const char*>();
  }
  firstRun = !ST.initialized;
}

// ------------------------------------------------------------ setup portal
String htmlEsc(String s) {
  s.replace("&", "&amp;");
  s.replace("<", "&lt;");
  s.replace(">", "&gt;");
  s.replace("\"", "&quot;");
  return s;
}

void runPortal() {
  logln("Setup mode: join Wi-Fi 'BMS-Tracker-Setup' and open any page.");
  WiFi.disconnect(true);
  WiFi.mode(WIFI_AP_STA);
  String options;
  int n = WiFi.scanNetworks();
  for (int i = 0; i < n && i < 20; i++) options += "<option value=\"" + htmlEsc(WiFi.SSID(i)) + "\">";
  WiFi.softAP("BMS-Tracker-Setup");
  DNSServer dns;
  dns.start(53, "*", WiFi.softAPIP());
  WebServer web(80);
  bool saved = false;

  auto page = [&]() {
    String h =
        "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
        "<style>body{font-family:sans-serif;margin:16px}input{width:100%;padding:10px;margin:6px 0 14px;"
        "box-sizing:border-box;font-size:16px}button{padding:12px;width:100%;font-size:17px}</style>"
        "<h2>🎬 BMS Tracker setup</h2><form method=POST action=/save>"
        "Wi-Fi name<input name=ssid list=nets required autocapitalize=off><datalist id=nets>" + options +
        "</datalist>Wi-Fi password<input name=pass type=password>"
        "Telegram bot token<input name=token required autocapitalize=off>"
        "Your Telegram ID (admin)<input name=admin required inputmode=numeric>"
        "<button>Save and restart</button></form>";
    web.send(200, "text/html", h);
  };
  web.on("/", HTTP_GET, page);
  web.on("/save", HTTP_POST, [&]() {
    JsonDocument d;
    d["ssid"] = web.arg("ssid");
    d["pass"] = web.arg("pass");
    d["token"] = web.arg("token");
    d["admin"] = web.arg("admin");
    String out;
    serializeJson(d, out);
    if (writeFileAtomic("/cfg.json", out)) {
      web.send(200, "text/html", "<meta name=viewport content='width=device-width'><h2>✅ Saved</h2>Restarting. You can close this page.");
      saved = true;
    } else {
      web.send(500, "text/plain", "Could not save. Try again.");
    }
  });
  web.onNotFound(page);  // captive-portal pages redirect here
  web.begin();

  unsigned long start = millis();
  while (!saved && millis() - start < 5UL * 60UL * 1000UL) {  // 5 min, then retry Wi-Fi
    dns.processNextRequest();
    web.handleClient();
    delay(2);
  }
  if (saved) delay(1500);
  ESP.restart();
}

bool connectWifi(unsigned long timeoutMs) {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < timeoutMs) delay(250);
  return WiFi.status() == WL_CONNECTED;
}

// --------------------------------------------------------------------- TLS
void configureTls(WiFiClientSecure& c) {
#if TLS_INSECURE
  c.setInsecure();
#else
  extern const uint8_t rootca_crt_bundle_start[] asm("_binary_x509_crt_bundle_start");
  extern const uint8_t rootca_crt_bundle_end[] asm("_binary_x509_crt_bundle_end");
  c.setCACertBundle(rootca_crt_bundle_start, rootca_crt_bundle_end - rootca_crt_bundle_start);
#endif
}

// ---------------------------------------------------------------- Telegram
WiFiClientSecure tgClient;  // kept open between calls (keep-alive)

// POST JSON to the Bot API. Returns the HTTP status (or <0 on network error).
int tgCall(const char* method, JsonDocument& body, JsonDocument& reply, int timeoutMs = 15000) {
  HTTPClient http;
  http.useHTTP10(true);
  http.setReuse(true);
  http.setTimeout(timeoutMs);
  String url = "https://api.telegram.org/bot" + botToken + "/" + method;
  if (!http.begin(tgClient, url)) return -1;
  http.addHeader("Content-Type", "application/json");
  String payload;
  serializeJson(body, payload);
  int code = http.POST(payload);
  if (code > 0) deserializeJson(reply, http.getStream());
  http.end();
  return code;
}

bool tgSend(const std::string& chat, const String& text, int depth = 0) {
  JsonDocument b, r;
  b["chat_id"] = chat.c_str();
  b["text"] = text;
  b["disable_web_page_preview"] = true;
  int code = tgCall("sendMessage", b, r);
  if (code < 0 && depth < 1) {  // stale keep-alive connection: reconnect and try once more
    tgClient.stop();
    return tgSend(chat, text, depth + 1);
  }
  if (code == 200) return true;
  if (code == 429 && depth < 3) {
    int wait = r["parameters"]["retry_after"] | 5;
    delay(min(wait, 30) * 1000);
    return tgSend(chat, text, depth + 1);
  }
  String desc = r["description"] | "";
  if (code == 403 || (code == 400 && desc.indexOf("chat not found") >= 0)) {
    if (chat != adminId.c_str()) {  // blocked the bot or chat is gone
      subs.erase(chat);
      saveSubs();
      logln("Removed subscriber " + toStr(chat) + " (" + String(code) + ")");
    }
  } else {
    logln("Telegram " + String(code) + " for " + toStr(chat) + " " + desc);
  }
  return false;
}

void toAdmin(const String& text) { tgSend(adminId.c_str(), text); }

int broadcast(const String& text) {
  std::vector<std::string> targets(subs.begin(), subs.end());
  int ok = 0;
  for (auto& c : targets) {
    if (tgSend(c, text)) ok++;
    delay(60);
  }
  logln("Broadcast to " + String(ok) + "/" + String(targets.size()) + " subscribers");
  return ok;
}

void handleMessage(const std::string& chat, String text) {
  text.trim();
  String full = text;  // keep the whole message (/import carries a list)
  int sp = text.indexOf(' ');
  if (sp > 0) text = text.substring(0, sp);
  int at = text.indexOf('@');
  if (at > 0) text = text.substring(0, at);
  text.toLowerCase();
  bool isAdmin = chat == adminId.c_str();

  if (text == "/start") {
    bool isNew = !subs.count(chat);
    subs.insert(chat);
    saveSubs();
    bool ok = tgSend(chat, String(isNew ? "✅ Subscribed!\n\n" : "You're already subscribed.\n\n") + HELP + "\n\n" +
                               statusText);
    if (isNew && ok) toAdmin("➕ New subscriber (" + String(subs.size()) + " total)");
  } else if (text == "/stop") {
    subs.erase(chat);
    saveSubs();
    tgSend(chat, "🔕 Alerts stopped. Send /start to resume.");
  } else if (text == "/status") {
    tgSend(chat, statusText);
  } else if (text == "/seats") {
    tgSend(chat, seatsText);
  } else if (text == "/classes" && isAdmin) {
    tgSend(chat, "🎟 Seat classes seen (dearest first):\n" + classesText);
  } else if (text == "/testalert" && isAdmin) {  // checks that alerts really reach every subscriber
    int total = subs.size();
    int ok = broadcast("🧪 Test alert from the Doomsday tracker. If you can read this, new-show alerts will reach you.");
    tgSend(chat, "🧪 Test alert delivered to " + String(ok) + " of " + String(total) + " subscribers.");
  } else if (text == "/import" && isAdmin) {  // paste subscriber IDs from the old Azure bot
    int added = 0;
    String num;
    for (unsigned i = 7; i <= full.length(); i++) {  // 7 = after "/import"
      char ch = i < full.length() ? full[i] : ' ';
      if (isdigit((unsigned char)ch) || (ch == '-' && num.length() == 0)) {
        num += ch;
      } else {
        String digits = num;
        digits.replace("-", "");
        if (digits.length() >= 5 && subs.insert(num.c_str()).second) added++;
        num = "";
      }
    }
    saveSubs();
    tgSend(chat, "📥 Imported " + String(added) + " new subscribers. Total now: " + String(subs.size()) + ".");
  } else if (text == "/subs" && isAdmin) {
    tgSend(chat, "👥 " + String(subs.size()) + " subscribers");
  } else {
    tgSend(chat, HELP);
  }
}

// Long-poll Telegram for up to `waitSec` seconds and answer commands.
void pollTelegram(int waitSec) {
  JsonDocument b, r;
  b["offset"] = tgOffset;
  b["timeout"] = waitSec;
  b["allowed_updates"].to<JsonArray>().add("message");
  int code = tgCall("getUpdates", b, r, (waitSec + 10) * 1000);
  if (code != 200) {
    logln("Bot polling error: HTTP " + String(code));
    delay(3000);
    return;
  }
  for (JsonObject u : r["result"].as<JsonArray>()) {
    tgOffset = u["update_id"].as<long long>() + 1;
    JsonObject m = u["message"];
    if (m.isNull()) continue;
    char id[24];
    snprintf(id, sizeof id, "%lld", m["chat"]["id"].as<long long>());
    handleMessage(id, String(m["text"] | ""));
  }
}

// ------------------------------------------------------------ BookMyShow API
String jstr(JsonVariantConst v) {
  if (v.is<const char*>()) return String(v.as<const char*>());
  if (v.isNull()) return "";
  return String(v.as<long long>());
}

double jnum(JsonVariantConst v) {
  if (v.is<const char*>()) {
    const char* s = v.as<const char*>();
    return (s && *s) ? atof(s) : NAN;
  }
  if (v.isNull()) return NAN;
  return v.as<double>();
}

String trimmed(String s) {
  s.trim();
  return s;
}

VenueResult fetchVenueOnce(const String& code, const String& date) {
  VenueResult out;
  WiFiClientSecure client;
  configureTls(client);
  HTTPClient http;
  // Same request as the Python bot: plain HTTP/1.1 GET, honest User-Agent, JSON, no compression.
  http.setTimeout(25000);
  http.setUserAgent(API_UA);
  http.addHeader("Accept-Encoding", "identity");
  String url = String(API_BASE) + "/getShowtimesByVenue?venueCode=" + code + "&dateCode=" + date;
  if (!http.begin(client, url)) {
    out.status = "error";
    out.detail = "begin failed";
    return out;
  }
  http.addHeader("Accept", "application/json");
  int httpCode = http.GET();
  if (httpCode != 200) {
    out.status = (httpCode == 403 || httpCode == 429 || httpCode == 503) ? "blocked" : "error";
    out.detail = httpCode > 0 ? "HTTP " + std::string(String(httpCode).c_str()) : std::string(HTTPClient::errorToString(httpCode).c_str());
    http.end();
    return out;
  }

  // Keep only the fields we use, so the parsed document stays small.
  JsonDocument filter;
  JsonObject sd = filter["ShowDetails"][0].to<JsonObject>();
  sd["Date"] = true;
  sd["Venues"]["VenueName"] = true;
  JsonObject ch = sd["Event"][0]["ChildEvents"][0].to<JsonObject>();
  ch["EventName"] = true;
  ch["EventCode"] = true;
  JsonObject st = ch["ShowTimes"][0].to<JsonObject>();
  st["SessionId"] = true;
  st["ShowTime"] = true;
  st["ScreenName"] = true;
  st["AvailStatus"] = true;
  st["Categories"][0]["PriceDesc"] = true;
  st["Categories"][0]["AvailStatus"] = true;
  st["Categories"][0]["CurPrice"] = true;

  // getString() decodes chunked replies; the body lives in PSRAM.
  String body = http.getString();
  http.end();
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, body, DeserializationOption::Filter(filter),
                                              DeserializationOption::NestingLimit(40));  // BMS nests ~11 levels; default on ESP is 10
  if (err) {
    out.status = "blocked";  // same as the Python bot: a reply that isn't JSON counts as blocked
    String head = body.substring(0, 60);
    head.replace("\n", " ");
    head.replace("\r", " ");
    out.detail = std::string("non-JSON reply (") + err.c_str() + ", " + std::to_string(body.length()) +
                 " bytes: " + head.c_str() + ")";
    return out;
  }

  JsonArray details = doc["ShowDetails"].as<JsonArray>();
  if (details.isNull() || details.size() == 0) {
    out.status = "date_not_open";
    return out;
  }
  JsonObject d0 = details[0];
  // an unopened date silently returns another day's shows: check the echo
  if (jstr(d0["Date"]) != date) {
    out.status = "date_not_open";
    return out;
  }
  out.status = "ok";
  out.venue = (const char*)(d0["Venues"]["VenueName"] | "");
  std::string match = CFG.movieMatch;
  for (JsonObject ev : d0["Event"].as<JsonArray>()) {
    for (JsonObject child : ev["ChildEvents"].as<JsonArray>()) {
      std::string name = (const char*)(child["EventName"] | "");
      if (!contains(lower(name), match)) continue;
      for (JsonObject s : child["ShowTimes"].as<JsonArray>()) {
        Show sh;
        sh.sid = jstr(s["SessionId"]).c_str();
        sh.eventCode = (const char*)(child["EventCode"] | "");
        sh.name = name;
        sh.time = (const char*)(s["ShowTime"] | "");
        sh.screen = (const char*)(s["ScreenName"] | "");
        sh.avail = jstr(s["AvailStatus"]).c_str();
        for (JsonObject c : s["Categories"].as<JsonArray>()) {
          Cat ct;
          ct.name = trimmed(String((const char*)(c["PriceDesc"] | ""))).c_str();
          ct.avail = jstr(c["AvailStatus"]).c_str();
          ct.price = jnum(c["CurPrice"]);
          sh.cats.push_back(ct);
        }
        out.shows.push_back(sh);
      }
    }
  }
  return out;
}

VenueResult fetchVenue(const String& code, const String& date) {
  VenueResult r = fetchVenueOnce(code, date);
  if (r.status == "blocked" || r.status == "error") {  // one quick retry on a fresh connection
    delay(2500);
    VenueResult r2 = fetchVenueOnce(code, date);
    if (r2.status == "ok" || r2.status == "date_not_open") return r2;
  }
  return r;
}

// ------------------------------------------------------------ check round
String nowText() {
  struct tm t;
  if (!getLocalTime(&t, 0)) return "";
  char b[32];
  strftime(b, sizeof b, "%d %b %I:%M %p", &t);
  return b;
}

void runChecks() {
  std::vector<Entry> results;
  for (auto& date : CFG.dates) {
    for (auto& v : CFG.venues) {
      std::vector<VenueResult> parts;
      for (auto& code : v.codes) {
        parts.push_back(fetchVenue(code.c_str(), date.c_str()));
        delay(random(1000, 3000));  // be gentle between requests
      }
      VenueResult merged;
      std::vector<const VenueResult*> oks;
      for (auto& p : parts)
        if (p.status == "ok") oks.push_back(&p);
      if (!oks.empty()) {
        merged.status = "ok";
        merged.venue = oks[0]->venue;
        for (auto p : oks) merged.shows.insert(merged.shows.end(), p->shows.begin(), p->shows.end());
      } else {
        merged = parts[0];
        for (auto& p : parts)
          if (p.status == "blocked" || p.status == "error") { merged = p; break; }
      }
      results.push_back({v.label, date, merged});
      logln(toStr(v.label) + " " + toStr(prettyDate(date)) + " → " + toStr(merged.status) + " " +
            String(merged.shows.size()) + " shows " + toStr(merged.detail));

      if (merged.status == "ok") {
        for (auto& m : diffApi(CFG, ST, v.label, date, merged, firstRun)) {
          if (m.adminOnly) toAdmin(toStr(m.text));
          else broadcast(toStr(m.text));
        }
        saveState();  // saved right after each alert so a reboot can't repeat it
      }
      pollTelegram(0);  // answer any waiting commands between theatres
    }
  }

  int checked = 0, bad = 0;
  for (auto& e : results) {
    checked++;
    if (e.res.status == "blocked" || e.res.status == "error") bad++;
  }
  String why;
  for (auto& e : results)
    if ((e.res.status == "blocked" || e.res.status == "error") && !e.res.detail.empty()) {
      why = "\n\nℹ️ " + toStr(e.label) + " " + toStr(prettyDate(e.date)) + ": " + toStr(e.res.detail);
      break;
    }
  failStreak = (checked && bad == checked) ? failStreak + 1 : 0;
  if (failStreak >= 3 && !warnedBlocked) {
    toAdmin("⚠️ Tracker can't read the BookMyShow cinema API (blocked or erroring 3 times in a row). Check manually meanwhile!" + why);
    warnedBlocked = true;
  }
  if (failStreak == 0 && warnedBlocked) {
    toAdmin("✅ Tracker is reading BookMyShow again.");
    warnedBlocked = false;
  }

  std::string summary = apiSummary(results);
  String links;
  for (auto& d : CFG.dates) links += toStr(prettyDate(d)) + ": " + toStr(bookingUrl(CFG, CFG.eventCode, d)) + "\n";
  links.trim();
  seatsText = toStr(seatsSummary(CFG, results));
  classesText = toStr(classesSummary(results));
  statusText = "📊 Status at " + nowText() + "\n\n" + toStr(summary) + why + "\n\n🎟 Book:\n" + links;

  if (firstRun && bad < checked) {  // only once BookMyShow has really answered, else a later success would announce every show as new
    toAdmin("👀 Doomsday tracker is live (ESP32).\n\n" + toStr(summary));
    ST.initialized = true;
    firstRun = false;
  } else if (millis() - lastHeartbeat > (unsigned long)HEARTBEAT_HOURS * 3600UL * 1000UL) {
    toAdmin("💓 Still watching.\n👥 " + String(subs.size()) + " subscribers\n\n" + toStr(summary));
    lastHeartbeat = millis();
  }
  saveState();
}

// ---------------------------------------------------------------- Arduino
void setup() {
  Serial.begin(115200);
  delay(300);
  pinMode(SETUP_BTN_PIN, INPUT_PULLUP);
  if (!LittleFS.begin(true)) logln("⚠ LittleFS failed to mount");

  // Hold BOOT for 3 s at power-up to wipe Wi-Fi/bot settings and redo setup.
  unsigned long t0 = millis();
  while (digitalRead(SETUP_BTN_PIN) == LOW && millis() - t0 < 3000) delay(50);
  if (digitalRead(SETUP_BTN_PIN) == LOW) {
    LittleFS.remove("/cfg.json");
    logln("Settings cleared.");
  }

  CFG = makeConfig();
  if (!loadConfigFile()) runPortal();  // never returns
  if (!connectWifi(60000)) runPortal();  // wrong password / router down: setup page for 5 min, then retry

  configTzTime("IST-5:30", "pool.ntp.org", "time.google.com");
  struct tm t;
  for (int i = 0; i < 40 && !getLocalTime(&t, 250); i++) {}  // TLS and timestamps need the clock

  configureTls(tgClient);
  loadSubs();
  loadState();
  logln("Online. " + String(subs.size()) + " subscribers. IP " + WiFi.localIP().toString());
  lastHeartbeat = millis();
  nextCheckAt = millis();  // check right away
}

void loop() {
  // Wi-Fi watchdog
  if (WiFi.status() != WL_CONNECTED) {
    if (!wifiLostSince) wifiLostSince = millis();
    if (millis() - wifiLostSince > 120000) WiFi.reconnect();
    if (millis() - wifiLostSince > 600000) ESP.restart();
    delay(1000);
    return;
  }
  wifiLostSince = 0;

  pollTelegram(8);  // wait up to 8 s for commands (this is also the loop's idle time)

  if ((long)(millis() - nextCheckAt) >= 0) {
    runChecks();
    nextCheckAt = millis() + (unsigned long)random(POLL_SECONDS_MIN, POLL_SECONDS_MAX + 1) * 1000UL;
    logln("Next check in " + String((nextCheckAt - millis()) / 1000) + "s");
  }

  // a planned restart every ~3 days keeps long uptimes healthy; state is on flash
  if (millis() > 3UL * 24UL * 3600UL * 1000UL) ESP.restart();
}
