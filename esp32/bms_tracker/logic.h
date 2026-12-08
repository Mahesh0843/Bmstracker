// Pure C++ logic for the BookMyShow tracker (no Arduino dependencies), so it
// can be unit-tested on a normal computer. A faithful port of the Python
// tracker's alert rules: only NEW show timings are announced.
#pragma once
#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace bms {

struct Cat {
  std::string name, avail;
  double price = NAN;  // NAN = unknown
};

struct Show {
  std::string sid, eventCode, name, time, screen, avail;
  std::vector<Cat> cats;
};

struct VenueResult {
  std::string status;  // ok | date_not_open | blocked | error | no_code
  std::string venue, detail;
  std::vector<Show> shows;
};

struct VenueCfg {
  std::string label;
  std::vector<std::string> codes;
  std::vector<std::string> tierKeys[3];  // legendary, rare, uncommon keywords
};

struct Config {
  std::string city, movieSlug, eventCode, movieMatch, language;
  std::vector<std::string> dates;
  std::vector<VenueCfg> venues;
  bool seatTiers = true;
};

struct State {
  bool initialized = false;
  std::map<std::string, std::set<std::string>> ever;               // key -> sids ever bookable
  std::map<std::string, std::map<std::string, std::string>> seen;  // key -> sid -> avail
};

struct Msg {
  std::string text;
  bool urgent, adminOnly;
};

struct Entry {  // one (venue, date) result
  std::string label, date;
  VenueResult res;
};

// ------------------------------------------------------------ small helpers
inline std::string lower(std::string s) {
  for (auto& c : s) c = (char)tolower((unsigned char)c);
  return s;
}
inline bool contains(const std::string& s, const std::string& sub) {
  return s.find(sub) != std::string::npos;
}
inline std::string replaceAll(std::string s, const std::string& from, const std::string& to) {
  if (from.empty()) return s;
  size_t p = 0;
  while ((p = s.find(from, p)) != std::string::npos) {
    s.replace(p, from.size(), to);
    p += to.size();
  }
  return s;
}
inline std::string strip(const std::string& s, const std::string& chars) {
  size_t a = s.find_first_not_of(chars);
  if (a == std::string::npos) return "";
  size_t b = s.find_last_not_of(chars);
  return s.substr(a, b - a + 1);
}
inline std::string join(const std::vector<std::string>& v, const std::string& sep) {
  std::string out;
  for (size_t i = 0; i < v.size(); i++) out += (i ? sep : "") + v[i];
  return out;
}

inline bool bookable(const std::string& code) { return code == "1" || code == "2" || code == "3"; }

inline std::string availLabel(const std::string& c) {
  if (c == "0") return "sold out";
  if (c == "1") return "almost full";
  if (c == "2") return "filling fast";
  if (c == "3") return "available";
  return "status " + c;
}

// "20261217" -> "Thu 17 Dec"
inline std::string prettyDate(const std::string& d) {
  if (d.size() != 8) return d;
  int y = atoi(d.substr(0, 4).c_str()), m = atoi(d.substr(4, 2).c_str()),
      day = atoi(d.substr(6, 2).c_str());
  static const int t[] = {0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4};
  int yy = m < 3 ? y - 1 : y;
  int dow = (yy + yy / 4 - yy / 100 + yy / 400 + t[m - 1] + day) % 7;  // 0 = Sunday
  static const char* dn[] = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"};
  static const char* mn[] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun",
                             "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
  char buf[32];
  snprintf(buf, sizeof buf, "%s %02d %s", dn[dow], day, mn[m - 1]);
  return buf;
}

// "07:30 PM" -> minutes since midnight; -1 if it can't be read
inline int timeMinutes(const std::string& s) {
  int h = 0, m = 0;
  char ap[3] = {0};
  if (sscanf(s.c_str(), "%d:%d %2s", &h, &m, ap) != 3) return -1;
  if (h < 1 || h > 12 || m < 0 || m > 59) return -1;
  char a = (char)toupper((unsigned char)ap[0]);
  if ((a != 'A' && a != 'P') || toupper((unsigned char)ap[1]) != 'M') return -1;
  return (h % 12) * 60 + m + (a == 'P' ? 12 * 60 : 0);
}

inline std::string fmtPrice(double p) {
  if (std::isnan(p)) return "";
  char buf[32];
  snprintf(buf, sizeof buf, "%g", p);
  return std::string("₹") + buf;
}

inline std::string bookingUrl(const Config& cfg, const std::string& code, const std::string& date) {
  return "https://in.bookmyshow.com/movies/" + cfg.city + "/" + cfg.movieSlug + "/buytickets/" +
         code + "/" + date;
}

inline std::string edition(const std::string& name) {
  std::string e = strip(replaceAll(name, "Avengers: Doomsday", ""), " -");
  return e.empty() ? "2D" : e;
}

inline bool showLess(const Show& a, const Show& b) { return timeMinutes(a.time) < timeMinutes(b.time); }

// ------------------------------------------------------------- seat classes
static const char* TIER_ICON[3] = {"🏆", "💎", "✨"};

// class name -> tier index (0 legendary, 1 rare, 2 uncommon) or -1
inline std::map<std::string, int> classTiers(const VenueCfg& v, const std::vector<Cat>& cats) {
  std::map<std::string, int> out;
  bool conf = false;
  for (auto& k : v.tierKeys) conf = conf || !k.empty();
  if (conf) {
    for (auto& c : cats) {
      std::string low = lower(c.name);
      int t = -1;
      for (int i = 0; i < 3 && t < 0; i++)
        for (auto& k : v.tierKeys[i])
          if (contains(low, k)) { t = i; break; }
      out[c.name] = t;
    }
    return out;
  }
  // no keywords configured: dearest classes are the top tiers
  std::map<std::string, double> byName;
  std::vector<std::string> order;
  for (auto& c : cats) {
    if (!byName.count(c.name)) order.push_back(c.name);
    byName[c.name] = std::isnan(c.price) ? 0 : c.price;
  }
  if (order.size() < 2) {
    for (auto& c : cats) out[c.name] = -1;
    return out;
  }
  std::stable_sort(order.begin(), order.end(),
                   [&](const std::string& a, const std::string& b) { return byName[a] > byName[b]; });
  for (size_t i = 0; i < order.size(); i++) out[order[i]] = i < 3 ? (int)i : -1;
  return out;
}

inline bool isSeatShow(const Config& cfg, const Show& s) {
  if (s.cats.empty()) return false;
  std::string lang = lower(cfg.language);
  return lang.empty() || contains(lower(s.name), lang);
}

// tier -> class names that have seats
struct Tiers {
  std::vector<std::string> t[3];
  bool any() const { return !t[0].empty() || !t[1].empty() || !t[2].empty(); }
};

inline Tiers tiersNow(const VenueCfg& v, const Show& s) {
  auto mapping = classTiers(v, s.cats);
  Tiers got;
  for (auto& c : s.cats) {
    int t = mapping[c.name];
    if (t >= 0 && bookable(c.avail)) got.t[t].push_back(c.name);
  }
  return got;
}

// last category of that name wins, like a Python dict
inline std::map<std::string, Cat> catMap(const Show& s) {
  std::map<std::string, Cat> m;
  for (auto& c : s.cats) m[c.name] = c;
  return m;
}

inline const VenueCfg* findVenue(const Config& cfg, const std::string& label) {
  for (auto& v : cfg.venues)
    if (v.label == label) return &v;
  return nullptr;
}

// extra lines + legendary banner text for one English show
inline void seatLines(const Config& cfg, const std::string& label, const Show& s,
                      std::vector<std::string>& lines, std::string& top) {
  top.clear();
  const VenueCfg* v = findVenue(cfg, label);
  if (!cfg.seatTiers || !v || !isSeatShow(cfg, s)) return;
  Tiers tr = tiersNow(*v, s);
  auto cats = catMap(s);
  std::vector<std::string> tops;
  for (int i = 0; i < 3; i++)
    for (auto& n : tr.t[i]) {
      const Cat& c = cats[n];
      lines.push_back(std::string("      ") + TIER_ICON[i] + " " + n + " (" + fmtPrice(c.price) +
                      ") — " + availLabel(c.avail));
      if (i == 0) tops.push_back(n + " " + fmtPrice(c.price));
    }
  top = join(tops, " / ");
}

// -------------------------------------------------------------- alert diff
inline std::vector<Msg> diffApi(const Config& cfg, State& st, const std::string& label,
                                const std::string& date, const VenueResult& res, bool firstRun) {
  std::string key = label + "|" + date;
  auto prevIt = st.seen.find(key);
  bool hasPrev = prevIt != st.seen.end();

  // shows by SessionId, first-seen order kept (later duplicates replace earlier)
  std::vector<std::string> order;
  std::map<std::string, const Show*> now;
  for (auto& s : res.shows) {
    if (!now.count(s.sid)) order.push_back(s.sid);
    now[s.sid] = &s;
  }

  std::vector<const Show*> fresh;
  for (auto& sid : order) {
    const Show* s = now[sid];
    if (!bookable(s->avail)) continue;
    bool wasBookable = false;
    if (hasPrev) {
      auto p = prevIt->second.find(sid);
      wasBookable = p != prevIt->second.end() && bookable(p->second);
    }
    if (!hasPrev || !wasBookable) fresh.push_back(s);
  }

  // updating a running bot: everything already seen counts as known
  if (!st.ever.count(key)) {
    std::set<std::string> seed;
    if (hasPrev)
      for (auto& kv : prevIt->second) seed.insert(kv.first);
    st.ever[key] = seed;
  }
  const std::set<std::string> ever = st.ever[key];

  if (!firstRun) {
    std::vector<const Show*> f2;
    for (auto s : fresh)
      if (!ever.count(s->sid)) f2.push_back(s);
    fresh = f2;
  }

  std::vector<Msg> msgs;
  if (!fresh.empty()) {
    std::string title = res.venue.empty() ? label : res.venue;
    std::string code = fresh[0]->eventCode.empty() ? cfg.eventCode : fresh[0]->eventCode;
    std::string link = bookingUrl(cfg, code, date);
    std::vector<const Show*> neu;
    for (auto s : fresh)
      if (!ever.count(s->sid)) neu.push_back(s);
    std::vector<std::string> banners;

    auto lines = [&](std::vector<const Show*> group) {
      std::stable_sort(group.begin(), group.end(),
                       [](const Show* a, const Show* b) { return showLess(*a, *b); });
      std::vector<std::string> out;
      for (auto s : group) {
        out.push_back("   • " + s->time + " — " + edition(s->name) +
                      (s->screen.empty() ? "" : " · " + s->screen) + " (" + availLabel(s->avail) + ")");
        std::vector<std::string> extra;
        std::string top;
        seatLines(cfg, label, *s, extra, top);
        out.insert(out.end(), extra.begin(), extra.end());
        if (!top.empty()) banners.push_back(top);
      }
      return out;
    };

    std::vector<std::string> parts;
    if (firstRun) {
      parts = {"✅ Available now: " + title, "🎬 Avengers: Doomsday — " + prettyDate(date)};
      auto l = lines(fresh);
      parts.insert(parts.end(), l.begin(), l.end());
    } else {
      parts = {std::string("🆕 NEW SHOW") + (neu.size() > 1 ? "S" : "") + " at " + title,
               "🎬 Avengers: Doomsday — " + prettyDate(date)};
      auto l = lines(neu);
      parts.insert(parts.end(), l.begin(), l.end());
    }
    std::string banner;
    if (!banners.empty() && !firstRun) {
      std::vector<std::string> uniq;
      for (auto& b : banners)
        if (std::find(uniq.begin(), uniq.end(), b) == uniq.end()) uniq.push_back(b);
      banner = "🏆🏆 " + join(uniq, " / ") + " AVAILABLE 🏆🏆\n";
    }
    msgs.push_back({banner + join(parts, "\n") + "\n\n👉 " + link, !firstRun, firstRun});
  }

  std::set<std::string> e = ever;
  for (auto& kv : now)
    if (bookable(kv.second->avail)) e.insert(kv.first);
  st.ever[key] = e;
  auto& seenMap = st.seen[key];
  seenMap.clear();
  for (auto& kv : now) seenMap[kv.first] = kv.second->avail;
  return msgs;
}

// ---------------------------------------------------------------- summaries
inline std::string fmtApiShows(std::vector<const Show*> shows) {
  std::stable_sort(shows.begin(), shows.end(), [](const Show* a, const Show* b) {
    int ta = timeMinutes(a->time), tb = timeMinutes(b->time);
    if (ta != tb) return ta < tb;
    return a->name < b->name;
  });
  std::string out;
  for (auto s : shows)
    out += "\n   • " + s->time + " — " + edition(s->name) + " (" + availLabel(s->avail) + ")";
  return out;
}

inline std::string apiSummary(const std::vector<Entry>& results) {
  std::vector<std::string> lines;
  for (auto& e : results) {
    std::string head = prettyDate(e.date) + " · " + e.label + ":";
    const std::string& st = e.res.status;
    if (st == "ok") {
      std::vector<const Show*> avail;
      for (auto& s : e.res.shows)
        if (bookable(s.avail)) avail.push_back(&s);
      if (!avail.empty())
        lines.push_back(head + " " + std::to_string(avail.size()) + " show" +
                        (avail.size() != 1 ? "s" : "") + " available" + fmtApiShows(avail));
      else
        lines.push_back(head + (e.res.shows.empty() ? " not yet" : " sold out"));
    } else {
      std::string nice = st == "date_not_open" ? "date not open yet"
                         : st == "blocked"     ? "⚠️ blocked"
                         : st == "error"       ? "⚠️ error"
                         : st == "no_code"     ? "not tracked yet (no venue code)"
                                               : st;
      lines.push_back(head + " " + nice);
    }
  }
  return join(lines, "\n");
}

inline std::string seatsSummary(const Config& cfg, const std::vector<Entry>& results) {
  std::vector<std::string> blocks;
  for (auto& e : results) {
    if (e.res.status != "ok") continue;
    const VenueCfg* v = findVenue(cfg, e.label);
    if (!v) continue;
    std::vector<const Show*> shows;
    for (auto& s : e.res.shows)
      if (isSeatShow(cfg, s)) shows.push_back(&s);
    std::stable_sort(shows.begin(), shows.end(),
                     [](const Show* a, const Show* b) { return showLess(*a, *b); });
    for (auto s : shows) {
      Tiers tr = tiersNow(*v, *s);
      if (!tr.any()) continue;
      auto cats = catMap(*s);
      std::vector<std::string> lines;
      if (!tr.t[0].empty()) {
        std::vector<std::string> tops;
        for (auto& n : tr.t[0]) tops.push_back(n + " " + fmtPrice(cats[n].price));
        lines.push_back("🏆🏆 " + join(tops, " / ") + " AVAILABLE 🏆🏆");
      }
      lines.push_back((e.res.venue.empty() ? e.label : e.res.venue) +
                      (s->screen.empty() ? "" : " · " + s->screen) + " · " + prettyDate(e.date) +
                      " " + s->time);
      lines.push_back("🎬 " + edition(s->name));
      for (int i = 0; i < 3; i++)
        for (auto& n : tr.t[i])
          lines.push_back(std::string(TIER_ICON[i]) + " " + n + " (" + fmtPrice(cats[n].price) +
                          ") — " + availLabel(cats[n].avail));
      blocks.push_back(join(lines, "\n"));
    }
  }
  if (blocks.empty()) return "💺 None of the tracked seat classes have seats right now.";
  return "💺 Seats by class right now\n\n" + join(blocks, "\n\n");
}

// admin helper: every seat class seen, per venue, dearest first
inline std::string classesSummary(const std::vector<Entry>& results) {
  std::vector<std::string> labels;
  std::map<std::string, std::vector<std::pair<std::string, double>>> seen;
  for (auto& e : results)
    for (auto& s : e.res.shows)
      for (auto& c : s.cats) {
        auto& v = seen[e.label];
        if (std::find(labels.begin(), labels.end(), e.label) == labels.end()) labels.push_back(e.label);
        bool found = false;
        for (auto& p : v)
          if (p.first == c.name) { p.second = c.price; found = true; }
        if (!found) v.push_back({c.name, c.price});
      }
  std::vector<std::string> lines;
  for (auto& l : labels) {
    auto v = seen[l];
    std::stable_sort(v.begin(), v.end(), [](auto& a, auto& b) {
      return (std::isnan(a.second) ? 0 : a.second) > (std::isnan(b.second) ? 0 : b.second);
    });
    std::vector<std::string> items;
    for (auto& p : v) {
      char buf[32];
      snprintf(buf, sizeof buf, "%g", std::isnan(p.second) ? 0.0 : p.second);
      items.push_back(p.first + " ₹" + buf);
    }
    lines.push_back(l + ": " + join(items, ", "));
  }
  return lines.empty() ? "no classes seen yet" : join(lines, "\n");
}

}  // namespace bms
