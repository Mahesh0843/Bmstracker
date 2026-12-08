// What to track. Edit this to change theatres, dates or the movie.
#pragma once
#include "logic.h"

// Seconds between checks (random in this range, like the Azure bot).
#define POLL_SECONDS_MIN 210
#define POLL_SECONDS_MAX 270
#define HEARTBEAT_HOURS 6

// 1 = skip TLS certificate checks (works everywhere, small risk on shared Wi-Fi).
// 0 = verify certificates with the built-in root bundle.
#ifndef TLS_INSECURE
#define TLS_INSECURE 1
#endif

inline bms::Config makeConfig() {
  bms::Config c;
  c.city = "hyderabad";
  c.movieSlug = "avengers-doomsday";
  c.eventCode = "ET00439706";
  c.movieMatch = "doomsday";
  c.language = "english";
  c.dates = {"20261217", "20261218"};

  bms::VenueCfg v;
  v.label = "Prasads";
  v.codes = {"PRHN"};
  v.tierKeys[0] = {"gold"};
  v.tierKeys[1] = {"executive"};
  c.venues.push_back(v);

  v = bms::VenueCfg();
  v.label = "Allu Cinemas";
  v.codes = {"ALUC"};
  v.tierKeys[0] = {"platinum"};
  v.tierKeys[1] = {"gold"};
  c.venues.push_back(v);

  v = bms::VenueCfg();
  v.label = "AMB Cinemas";
  v.codes = {"AMBH"};
  v.tierKeys[0] = {"platinum"};
  v.tierKeys[1] = {"gold"};
  v.tierKeys[2] = {"lounger"};
  c.venues.push_back(v);

  v = bms::VenueCfg();
  v.label = "AAA Cinemas";
  v.codes = {"ACAS"};
  v.tierKeys[0] = {"recliner"};
  v.tierKeys[1] = {"gold"};
  v.tierKeys[2] = {"lounger"};
  c.venues.push_back(v);
  return c;
}
