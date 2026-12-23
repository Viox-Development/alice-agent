"use strict";
/* Markdown (an answer, a note, a task's result) as the HTML a page may show. Every page that shows an answer uses this
   one set of rules: the desktop (app.js), the phone (m.js), ALICE Live (live.js) and the quick bar (quick.js). It names
   what may stay instead of what must go: nothing in the text loads anything by itself, styles the page, wears one of the
   page's own classes or takes an id its scripts look for. A picture in the text becomes its description; ALICE's own
   pictures are file cards, drawn by the page. Loaded after marked and DOMPurify. */
const MD_RULES = {
  ALLOWED_TAGS: ["a", "abbr", "b", "blockquote", "br", "caption", "code", "dd", "del", "details", "div", "dl", "dt", "em", "h1", "h2", "h3", "h4", "h5",
    "h6", "hr", "i", "ins", "kbd", "li", "mark", "ol", "p", "pre", "q", "s", "small", "span", "strong", "sub", "summary", "sup", "table", "tbody", "td",
    "tfoot", "th", "thead", "tr", "u", "ul"],
  // class: only the ones MD_CLASS names; data-embed: a note inside a note (kasa.js)
  ALLOWED_ATTR: ["align", "class", "colspan", "data-embed", "href", "open", "rowspan", "start", "title"],
  ALLOW_DATA_ATTR: false,
  ALLOW_ARIA_ATTR: false,
};
// a code block's language; what Memory writes for a note inside a note and for one that isn't there (kasa.js, m-kasa.js)
const MD_CLASS = /^(?:language-\S+|kasa-embed|kasa-missing|mk-missing)$/;
function mdAttribute(_node, data) {
  if (data.attrName !== "class") return;
  data.attrValue = data.attrValue.split(/\s+/).filter((c) => MD_CLASS.test(c)).join(" ");
  if (!data.attrValue) data.keepAttr = false;
}
marked.use({ renderer: { checkbox: (on) => (on ? "☑" : "☐"), image: (_href, _title, alt) => alt || "" } });
const mdClean = DOMPurify(window);  // its own instance: the hook is for these rules alone
mdClean.addHook("uponSanitizeAttribute", mdAttribute);
const mdHtml = (text) => mdClean.sanitize(marked.parse(text || ""), MD_RULES);
