/* Runs static/md.js with the real marked and the real DOMPurify over a stand-in document (page_dom.js): what the rules keep and
   drop, not how a browser reads broken HTML. usage: node md_page.js <static>; texts as JSON on stdin, their HTML as JSON out. */
const fs = require("fs"), path = require("path"), { page } = require("./page_dom.js");
const p = page();
for (const f of ["marked.min.js", "purify.min.js", "md.js"]) p.run(path.join(process.argv[2], f));
if (!p.eval("DOMPurify(window).isSupported")) throw new Error("the stand-in document isn't enough for DOMPurify");
p.win.asked = JSON.parse(fs.readFileSync(0, "utf8"));
console.log(JSON.stringify(p.eval("asked.map(mdHtml)")));
