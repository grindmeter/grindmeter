/* Formats de durée du dashboard (pur : testé avec node, voir tests/test_timefmt.py).
   - heures : « 319 h 05 » (« 42 min » sous l'heure) ;
   - jours  : « 13 j 7 h 5 min » (on part de la première unité non nulle) ;
   - équivalent sous la tuile : « soit 13 j 7 h », au-delà de 30 jours « soit ≈ 1 mois 4 j »
     (1 mois = 30 jours ; arrondi à l'heure, puis au jour pour les mois). */
"use strict";
(function (root) {
  const WORDS = {
    fr: { day: "j", month: "mois", approx: "soit", sep: " " },
    en: { day: "d", month: "mo", approx: "i.e.", sep: " " },
  };
  const words = (lang) => WORDS[String(lang || "fr").slice(0, 2)] || WORDS.fr;

  function fmtHours(sec) {
    const m = Math.round((sec || 0) / 60);
    if (m < 60) return `${m} min`;
    return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
  }

  function fmtDays(sec, lang) {
    const w = words(lang);
    const m = Math.round((sec || 0) / 60);
    const d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), min = m % 60;
    if (d) return `${d} ${w.day} ${h} h ${min} min`;
    if (h) return `${h} h ${min} min`;
    return `${min} min`;
  }

  /* Équivalent en jours / mois (null si rien d'utile à ajouter). */
  function equivalent(sec, mode, lang) {
    const w = words(lang);
    const hours = Math.round((sec || 0) / 3600);        // arrondi à l'heure
    if (hours <= 720) {                                  // 30 jours ou moins
      if (mode === "days" || hours < 24) return null;  // en mode jours, c'est déjà la valeur principale
      const d = Math.floor(hours / 24), h = hours % 24;
      return `${w.approx} ${d} ${w.day}${h ? ` ${h} h` : ""}`;
    }
    const days = Math.round(hours / 24);
    const months = Math.floor(days / 30), rest = days % 30;
    return `${w.approx} ≈ ${months} ${w.month}${rest ? ` ${rest} ${w.day}` : ""}`;
  }

  function fmt(sec, mode, lang) { return mode === "days" ? fmtDays(sec, lang) : fmtHours(sec); }

  const api = { fmt, fmtHours, fmtDays, equivalent };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.TimeFmt = api;
})(typeof window !== "undefined" ? window : globalThis);
