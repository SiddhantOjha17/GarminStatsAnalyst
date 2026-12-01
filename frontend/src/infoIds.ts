// Maps from data keys to glossary ids (the backend glossary is the source of truth; a test checks every id here exists).
export const METRIC_INFO: Record<string, string> = {
  rhr: "rhr",
  hrv_overnight_avg: "hrv",
  sleep_h: "sleep",
  sleep_score: "sleep_score",
  stress_avg: "stress",
  body_battery_high: "body_battery",
  skin_temp_dev: "skin_temp",
  steps: "steps",
  spo2_avg: "spo2",
  resp_avg: "respiration",
  vo2max: "vo2max",
};

export const JOURNAL_INFO: Record<string, string> = {
  weight_kg: "weight",
  body_fat: "weight",
  soreness: "soreness",
  mood: "mood",
  rpe: "rpe",
  alcohol: "alcohol",
  caffeine: "caffeine",
  illness: "illness_flag",
};

// insight kind (or "kind:metric") -> glossary id, shown next to the insight title
export const INSIGHT_INFO: Record<string, string> = {
  change_point: "level_shift",
  weekday: "weekday_chart",
  illness: "illness",
  hrv: "hrv_trend",
  "load:acwr": "acwr",
  "load:ramp": "ramp",
  "load:monotony": "monotony",
  "load:intensity_distribution": "intensity_split",
};
