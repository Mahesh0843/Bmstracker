// Same scenario as scenario.py, through the C++ port. Output must match exactly.
#include <cstdio>
#include "../bms_tracker/config.h"
using namespace bms;

static Cat cat(const char* n, double p, const char* a) { Cat c; c.name = n; c.price = p; c.avail = a; return c; }
static Show show(const char* sid, const char* t, const char* a, const char* screen, const char* name,
                 std::vector<Cat> cats) {
  Show s; s.sid = sid; s.time = t; s.avail = a; s.screen = screen; s.name = name; s.eventCode = "ET00439706";
  s.cats = cats; return s;
}
static const char* EN = "Avengers: Doomsday - English";
static const char* TE = "Avengers: Doomsday (Telugu) - Telugu";
static std::vector<Cat> full(const std::string& a) {
  return {cat("PLATINUM", 650, a.c_str()), cat("GOLD", 450, a == "0" ? "0" : "1"), cat("LOUNGER", 295, a.c_str()),
          cat("SILVER", 200, "0")};
}
static VenueResult round_(int n) {
  VenueResult r; r.status = "ok"; r.venue = "AMB Cinemas: Gachibowli";
  std::string s1 = n != 3 ? "3" : "0";
  std::string s2 = n < 2 ? "0" : "2";
  r.shows.push_back(show("1", "07:00 PM", s1.c_str(), "AUDI 1", EN, full(s1)));
  r.shows.push_back(show("2", "10:30 PM", s2.c_str(), "AUDI 2", EN, full(s2)));
  if (n >= 2) r.shows.push_back(show("4", "01:00 PM", "2", "AUDI 1", EN, {cat("GOLD", 450, "2")}));
  r.shows.push_back(show("3", "09:00 AM", "3", "AUDI 3", TE, {cat("PRIME", 350, "3")}));
  return r;
}
int main() {
  Config cfg = makeConfig();
  State st;
  std::vector<std::string> out;
  std::vector<Entry> results;
  for (int n = 1; n <= 5; n++) {
    VenueResult res = round_(n < 5 ? n : 4);
    auto msgs = diffApi(cfg, st, "AMB Cinemas", "20261217", res, n == 1);
    for (auto& m : msgs)
      out.push_back("--- round " + std::to_string(n) + " urgent=" + (m.urgent ? "1" : "0") +
                    " admin=" + (m.adminOnly ? "1" : "0") + "\n" + m.text);
    if (msgs.empty()) out.push_back("--- round " + std::to_string(n) + " (silent)");
    results.clear();
    results.push_back({"AMB Cinemas", "20261217", res});
    VenueResult no; no.status = "date_not_open"; results.push_back({"Prasads", "20261217", no});
    VenueResult bl; bl.status = "blocked"; results.push_back({"Allu Cinemas", "20261218", bl});
    VenueResult ok; ok.status = "ok"; ok.venue = "AAA"; results.push_back({"AAA Cinemas", "20261218", ok});
  }
  out.push_back("--- status\n" + apiSummary(results));
  out.push_back("--- seats\n" + seatsSummary(cfg, results));
  out.push_back("--- classes\n" + classesSummary(results));
  State s2;
  s2.seen["AMB Cinemas|20261217"] = {{"1", "3"}, {"3", "3"}};
  auto m = diffApi(cfg, s2, "AMB Cinemas", "20261217", round_(1), false);
  out.push_back("--- upgrade msgs=" + std::to_string(m.size()));
  for (size_t i = 0; i < out.size(); i++) printf("%s%s", out[i].c_str(), i + 1 < out.size() ? "\n" : "\n");
}
