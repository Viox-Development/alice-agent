"use strict";
// Text shown in the app, in the user's language (#214). Same rules as alice/i18n.py: source strings are English and
// wrapped in _(), translations come from alice/locales/<lang>.json, a missing one shows the English text, and
// placeholders are {name}:  _("{n} files changed", { n: 3 })
// The server puts {"lang": ..., "locale": ..., "languages": [...]} into the page as <script type="application/json"
// id="alice-i18n">, then (for a language other than English) /static/i18n/<lang>.js, which sets window.ALICE_CATALOG;
// this file is loaded before every other app script so they can all call _().
(function () {
  let data = { lang: "en", catalog: {} };
  try {
    const el = document.getElementById("alice-i18n");
    if (el) data = Object.assign(data, JSON.parse(el.textContent || "{}"));
  } catch (e) { /* a broken block leaves the app in English rather than not starting */ }
  // The catalog itself comes from /static/i18n/<lang>.js, loaded just before this file so the browser can keep it
  // (#1045). If it did not load, the app shows English rather than not starting.
  if (window.ALICE_CATALOG && typeof window.ALICE_CATALOG === "object") data.catalog = window.ALICE_CATALOG;
  const fill = (text, vars) => text.replace(/\{(\w+)\}/g, (m, k) => (vars && k in vars ? String(vars[k]) : m));
  // English says "3 errors" and "1 error"; the texts are written for many, and one is put right as the numbers go in
  // (#1763). A translation is left as it is. The words are those of COUNTED in alice/i18n.py.
  const COUNTED = ("accounts agents answers attempts calls cases changes characters chats checks commands comments commits days deaths "
    + "degrees e-mails emails errors files findings folders hours images items jobs keys kilometres kilos knots "
    + "landings lines members messages metres miles minutes models names notes notifications pages pictures pixels "
    + "points problems projects queries questions recordings records requests results rules samples screenshots "
    + "searches sentences sources starts steps tabs tasks things times tokens tools turns versions wake-ups wakes "
    + "warnings words workflows").split(" ");
  const ONE = { queries: "query", searches: "search", are: "is", were: "was", have: "has", need: "needs" };
  const MANY = new RegExp("\\{(\\w+)\\} (?:((?:[A-Za-z-]+ ){0,2}?)(" + COUNTED.join("|") + ")\\b( (?:are|were|have|need)\\b)?|(agree|disagree|meet)\\b)", "g");
  const one = (text, vars) => text.replace(MANY, (all, k, mid, noun, verb, does) => {
    if (String(vars[k]) !== "1") return all;
    if (does) return `{${k}} ${does}s`;
    return `{${k}} ${mid}${ONE[noun] || noun.slice(0, -1)}` + (verb ? " " + ONE[verb.trim()] : "");
  });
  window.ALICE_LANG = data.lang || "en";
  window.ALICE_LOCALE = data.locale || "en-US";  // dates, numbers, case-insensitive search
  // [[code, own name, has a voice], ...] from alice/locales (#453), for the language pickers in Settings and the setup
  // wizard.
  window.ALICE_LANGUAGES = Array.isArray(data.languages) && data.languages.length ? data.languages : [["en", "English", true]];
  window._ = function (text, vars) {
    const out = (data.catalog && data.catalog[text]) || text;
    return vars ? fill(out === text ? one(text, vars) : out, vars) : out;
  };
  // A language without a voice in alice/locales/languages.toml speaks English; the pickers say so under the choice.
  window.voiceNote = function (code) {
    const x = window.ALICE_LANGUAGES.find((l) => l[0] === code);
    return x && x[2] === false ? window._("ALICE speaks English for now: there is no {name} voice yet.", { name: x[1] }) : "";
  };
  // Static text in the HTML: <a data-i18n>Projects</a> translates the text, data-i18n-attr="title placeholder"
  // translates those attributes; the English in the HTML is the key.
  window.i18nApply = function (root) {
    for (const el of (root || document).querySelectorAll("[data-i18n]")) el.textContent = window._(el.textContent.trim());
    for (const el of (root || document).querySelectorAll("[data-i18n-attr]")) {
      for (const name of el.dataset.i18nAttr.split(/\s+/).filter(Boolean)) {
        if (el.hasAttribute(name)) el.setAttribute(name, window._(el.getAttribute(name)));
      }
    }
  };
  if (data.lang !== "en") document.addEventListener("DOMContentLoaded", () => window.i18nApply());
})();
