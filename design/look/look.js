// ALICE Lumière, look study. ?view=main|focus|prism|p-chat|p-focus|p-prism|p-rooms &mode=light|dark
const Q = new URLSearchParams(location.search), VIEW = Q.get("view") || "main";
document.documentElement.dataset.mode = Q.get("mode") || "light";
// the user's names (22 Dec): ALICE, Scenes, Focus, Prism; Turkish Sahneler, Odak, Prizma
const N = { main: "ALICE", rooms: "Sahneler", room: "Yeni sahne", focus: "Odak", prism: "Prizma", memory: "Hafıza", pc: "Bilgisayar" };
const FACE = "../../alice/app/static/alice.png";
const i = (n) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${I[n] || ""}</svg>`;
const tile = (n, k, big) => `<span class="tile${big ? " big" : ""}" data-k="${k}">${i(n)}</span>`;
const act = (n, l) => `<button class="act" aria-label="${l}">${i(n)}</button>`;
const face = `<span class="face"><img src="${FACE}" alt=""></span>`;

const JOBS = [
  ["needs", "orange", "hand", "PR açıklamasını göndereyim mi?", "4 dk", "Taslak hazır, senin onayını bekliyor."],
  ["run", "blue", "loader-circle", "Portfolyo sitesini telefona uyarla", "şimdi", "Menüyü dar ekranda deniyor.", 3, 5],
  ["run", "blue", "loader-circle", "Aralık giderlerini tabloya geçir", "2 dk", "12 faturadan 7'sini okudu.", 7, 12],
  ["ready", "green", "check", "Kırılan tarih testini düzelt", "38 dk", "İki test de geçiyor."],
  ["ready", "green", "check", "F/A-18C soğuk çalıştırma listesi", "1 sa", "Tek sayfa, yazdırmaya hazır."],
];
const LOTS = [["needs", "orange", "Seni bekliyor"], ["run", "blue", "Çalışıyor"], ["ready", "green", "Bakman için hazır"]];
const jobs = (cur) => LOTS.map(([s, k, t]) => { const r = JOBS.filter((j) => j[0] === s);
  return `<h2 class="lot" data-k="${k}">${t} <small>${r.length}</small></h2><ul class="jobs">` + r.map((j) =>
    `<li data-k="${j[1]}"${j[3] === cur ? ' aria-current="true"' : ""}>${tile(j[2], j[1])}<b class="cut">${j[3]}</b><time>${j[4]}</time><p class="cut">${j[5]}</p>${j[6] ? `<div class="bar">${Array.from({ length: j[7] }, (_, n) => `<i${n < j[6] ? ' class="on"' : ""}></i>`).join("")}</div>` : ""}</li>`).join("") + "</ul>"; }).join("");
const sieve = `<div class="sieve"><button class="chip lit" data-k="blue">Hepsi</button><button class="chip">Öneriler</button><button class="chip">Zamanlanmış</button>${VIEW.startsWith("p-") ? `<button class="chip">Bekleyen</button>` : ""}</div>`;
const add = `<div class="add">${i("plus")}<span class="sp">ALICE'e bir iş ver</span></div>`;

const nav = (cur) => `<nav class="nav">${[["main", "sun", "orange"], ["focus", "list-checks", "blue", 1], ["prism", "triangle", "violet"], ["memory", "brain", "pink"]].map(([n, ic, k, c]) =>
  `<button data-k="${k}"${n === cur ? ' aria-current="page"' : ""}>${i(ic)}<span class="sp">${N[n]}</span>${c ? `<span class="count" data-k="orange">${c}</span>` : ""}</button>`).join("")}</nav>`;
const NEW = VIEW.startsWith("p-") ? "" : `<button style="color:var(--ink-2)"><span style="width:22px;display:grid;place-items:center">${i("plus")}</span>${N.room}</button>`;
const rooms = `<div class="rooms"><button>${tile("globe", "aqua")}<span class="sp cut">Portfolyo sitesi</span></button><button>${tile("plane", "blue")}<span class="sp cut">DCS notları</span></button><button>${tile("wallet", "green")}<span class="sp cut">Ev bütçesi</span></button>${NEW}</div>`;
const rail = (cur) => `<aside class="rail"><div class="brand">${act("panel-left", "Kenar çubuğunu gizle")}<b class="sp">ALICE <span>Lumière</span></b>${act("ellipsis", "Diğer")}</div>${nav(cur)}
  <div class="cap"><span class="sp">${N.rooms}</span>${act("search", "Ara")}${act("plus", N.room)}${act("list-filter", "Süz")}</div>${rooms}
  <div class="cap"><span class="sp">Sohbetler</span>${act("plus", "Yeni sohbet")}</div>
  <div class="past"><button>${i("code-xml")}<span class="sp"><b class="cut">Kırılan tarih testini düzelt</b><small>38 dk · dates</small></span></button><button>${i("cloud")}<span class="sp"><b class="cut">Haftayı planla</b><small>Dün · Bulut</small></span></button></div>
  <div class="me"><span class="av">A</span><span class="sp">Ada <small>0.8.0</small></span>${act("mouse-pointer-2", "ALICE Live")}${act("settings", "Ayarlar")}</div></aside>`;

const chat = (phone) => `<div class="day">Bugün 14.25</div><div class="mine">test_dates.py kırılıyor, düzeltir misin?</div>
  <div class="hers">Önce testleri çalıştırıp neyin kırıldığına bakıyorum.</div>
  <div class="folded">${i("chevron-right")}<b>4 adım</b> <em>1 hata</em></div>
  <div class="hers"><p>Düzeldi. <code>days_between</code> yalnız aradaki günleri sayıyordu, artık iki ucu da sayıyor.</p>
  <table><tr><th></th><th>Önce</th><th>Sonra</th></tr><tr><td>Aynı gün</td><td>0</td><td>1</td></tr><tr><td>1 Ocak, 7 Ocak</td><td>6</td><td>7</td></tr></table>${phone ? "" : "<div class=\"code\"><header><span class=\"sp\">python</span><button>" + i("copy") + "Kopyala</button></header><pre>return (end - start).days + 1</pre></div>"}<p>İki test de geçiyor.</p></div>
  <div class="mine">süper, siteyi de telefona uyarla</div>`;
const head = (left, right) => `<header class="head">${left}<div class="who">${face}<p>Menüyü dar ekranda deniyor</p></div><span class="sp"></span>${right}</header>`;
const write = `<div class="write row">${act("plus", "Ekle")}<p class="sp cut" style="padding:0 4px">ALICE'e yaz</p><button class="chip">${i("folder")}dates</button><button class="chip">${i("cpu")}Otomatik${i("chevron-down")}</button><button class="chip">${i("shield")}Sorarak${i("chevron-down")}</button>${act("mic", "Konuş")}<button class="go" aria-label="Gönder">${i("arrow-up")}</button></div><p class="fine">ALICE bir yapay zekadır ve hata yapabilir.</p>`;

const KINDS = [["file-text", "blue", "Belge", "Rapor, mektup, not"], ["globe", "aqua", "Web sayfası", "Tek dosya, her yerde açılır"], ["table", "green", "Tablo", "Hesaplar ve listeler"],
  ["presentation", "yellow", "Sunum", "Anlatmaya hazır slaytlar"], ["chart-line", "orange", "Veri", "Dosyandan grafik ve özet"], ["palette", "pink", "Tasarım", "Afiş, logo, ekran"]];
const split = `<div class="split">${KINDS.map(([ic, k, t, d]) => `<button data-k="${k}">${i(ic)}<b>${t}</b><small>${d}</small></button>`).join("")}</div>`;
const FILES = [["file-text", "blue", "Soğuk çalıştırma.docx", "Belge · 1 sa", "<b>Soğuk çalıştırma</b><span>1. Akü anahtarı: ON</span><span>2. APU: ON, yeşil ışığı bekle</span><span>3. Sağ motor: CRANK R</span><span>4. %10 devirde gaz: IDLE</span><span>5. Bleed air: NORM</span>"],
  ["table", "aqua", "Aralık giderleri.xlsx", "Tablo · 2 dk", "<b>Aralık</b><table><tr><td>Market</td><td>6.420</td></tr><tr><td>Elektrik</td><td>1.180</td></tr><tr><td>İnternet</td><td>649</td></tr><tr><td>Ulaşım</td><td>1.350</td></tr></table>"],
  ["chart-line", "violet", "Test süreleri.html", "Veri · dün", '<b>Süre, sn</b><div class="cols"><i style="height:92%"></i><i style="height:80%"></i><i style="height:84%"></i><i style="height:55%"></i><i style="height:41%"></i><i style="height:34%"></i></div>'],
  ["globe", "orange", "portfolyo.html", "Web sayfası · dün", "<b>Merhaba, ben Ada.</b><span>Oyun ve araç geliştiriyorum. Son işlerim aşağıda, kodları açık.</span>"]];

const MORE = [["file-text", "blue", "Proje raporu.docx", "3 gün önce", "<b>Proje raporu</b><span>1. Amaç</span><span>Okulun envanterini tek yerden izlemek.</span><span>2. Yöntem</span><span>Üç hafta, iki sürüm.</span>"],
  ["table", "aqua", "Ekran kartı fiyatları.xlsx", "4 gün önce", "<b>Fiyatlar</b><table><tr><td>Mağaza A</td><td>24.900</td></tr><tr><td>Mağaza B</td><td>23.750</td></tr><tr><td>Mağaza C</td><td>25.400</td></tr></table>"],
  ["presentation", "yellow", "Ağ güvenliği.pptx", "Geçen hafta", "<b>Ağ güvenliği</b><span>Bir parola neden yetmez</span><span>İki adımlı giriş</span><span>Güncellemeler</span>"]];
const F = { doc: [FILES[0], MORE[0]], web: [FILES[3]], sheet: [FILES[1], MORE[1]], deck: [MORE[2]], data: [FILES[2]], art: [] };
const SHELF = [["doc", "file-text", "blue", "Belge", "Yeni belge", "“Kira dilekçesi yaz”"], ["web", "globe", "orange", "Web sayfası", "Yeni sayfa", "“Menü sayfası yap”"], ["sheet", "table", "aqua", "Tablo", "Yeni tablo", "“Notlarımı topla”"],
  ["deck", "presentation", "yellow", "Sunum", "Yeni sunum", "“5 slaytta anlat”"], ["data", "chart-line", "violet", "Veri", "Yeni grafik", "“Bu dosyayı çiz”"], ["art", "palette", "violet", "Tasarım", "Yeni tasarım", "“Kulübe afiş yap”"]];
const mini = (h, k = "violet") => `<span class="mini" data-k="${k}"><span class="leaf" style="display:block">${h}</span></span>`;
const when = (m) => m.includes("·") ? m.split("· ")[1] : m;
const nm = (f) => `<span class="nm"><b class="cut">${f[2]}</b><small>${when(f[3])}</small></span>`;
const askBar = (t) => `<div class="ask"><p class="sp">${t}</p>${VIEW.startsWith("p-") ? "" : act("mic", "Konuş")}<button class="go" aria-label="Başlat">${i("arrow-up")}</button></div>`;
const shelves = (ph) => SHELF.map(([id, ic, k, t, n, ex]) => `<section class="shelf" data-k="${k}"><h2>${tile(ic, k)}<span class="sp">${t}</span></h2><ul><li class="new">${i("plus")}<span class="nm"><b>${n}</b><small class="cut" style="display:block">${ex}</small></span></li>${F[id].map((f) => `<li>${mini(f[4])}${nm(f)}</li>`).join("")}</ul></section>`).join("");
const words = `<div class="words">${SHELF.map(([id, ic, k, t]) => `<button class="chip${id === "sheet" ? " lit" : ""}" data-k="${k}">${i(ic)}${t}</button>`).join("")}</div>`;
const DAYS = [["Bugün", [["table", "aqua", "Aralık giderleri.xlsx", "Tablo", "2 dk"], ["file-text", "blue", "Soğuk çalıştırma.docx", "Belge", "1 sa"]]], ["Dün", [["chart-line", "violet", "Test süreleri.html", "Veri", "21.40"], ["globe", "orange", "portfolyo.html", "Web sayfası", "18.05"]]], ["Bu hafta", [["file-text", "blue", "Proje raporu.docx", "Belge", "Cumartesi"], ["table", "aqua", "Ekran kartı fiyatları.xlsx", "Tablo", "Cuma"]]]];
const ledger = DAYS.map(([d, r]) => `<h2>${d}</h2><ul>${r.map(([ic, k, n, t, w]) => `<li>${tile(ic, k)}<b class="cut">${n}</b><span>${t}</span><span>${w}</span>${act("ellipsis", "Diğer")}</li>`).join("")}</ul>`).join("");
const say = `<div><p class="line">ALICE bana <button class="word" data-k="aqua">bir tablo${i("chevron-down")}</button> hazırlasın, <span>içinde aralık ayının faturaları olsun</span></p>${words}<button class="btn main">Hazırla${i("arrow-up")}</button></div>`;
const film = [FILES[1], FILES[0], FILES[2], FILES[3], MORE[0], MORE[1], MORE[2]].map((f, n) => `<li${n ? "" : ' aria-current="true"'}>${mini(f[4])}<span class="cut">${f[2]}</span></li>`);
const openHead = (ph) => `<header>${tile("table", "aqua")}<span class="nm sp"><b class="cut">Aralık giderleri.xlsx</b><small>Tablo · 2 dk önce</small></span>${ph ? act("download", "İndir") : `<button class="btn">Aç</button><button class="btn">${i("download")}İndir</button>`}${act("ellipsis", "Diğer")}</header>`;
const top3 = `<div class="top"><h1 class="sp">${N.prism}</h1><button class="chip">Son kullanılanlar${i("chevron-down")}</button>${act("search", "Ara")}</div>`;
const desk = (inner) => `<div class="desk">${rail("prism")}<main class="sheet">${inner}</main></div>`;
const ph = (inner) => `<div class="phone">${pHead}${inner}${foot("prism")}</div>`;
const foot = (cur) => `<nav class="foot">${[["main", "message-circle", "yellow"], ["focus", "list-checks", "blue"], ["prism", "triangle", "violet"], ["pc", "laptop", "aqua"]].map(([n, ic, k]) => `<button data-k="${k}"${n === cur ? ' aria-current="page"' : ""}><span>${i(ic)}</span>${N[n]}</button>`).join("")}</nav>`;
const pHead = head(act("menu", N.rooms), act("blocks", "Bağlantılar") + '<span class="av">A</span>');

const VIEWS = {
  "prism-a": () => desk(`<section class="pz">${top3}${askBar("Ne lazımsa yaz, ALICE hazırlasın").replace('class="ask"', 'class="ask" style="margin-bottom:22px"')}${shelves()}</section>`),
  "prism-b": () => desk(`<section class="pz">${top3}<div class="say">${say}<div class="shape" data-k="aqua"><div class="leaf">${FILES[1][4]}</div></div></div><div class="ledger">${ledger}</div></section>`),
  "prism-c": () => desk(`<div class="bench"><aside class="kinds"><h2>Yeni bir şey</h2>${SHELF.map(([, ic, k, t, , ex]) => `<button>${tile(ic, k)}<span><b>${t}</b><small>${ex}</small></span></button>`).join("")}</aside><section class="open">${openHead()}<div class="big" data-k="aqua"><div class="leaf">${FILES[1][4]}</div></div><ul class="film">${film.join("")}</ul><div class="write row">${act("plus", "Ekle")}<p class="sp" style="padding:0 6px">Bu tabloyu değiştir ya da yeni bir şey iste</p>${act("mic", "Konuş")}<button class="go" aria-label="Gönder">${i("arrow-up")}</button></div></section></div>`),
  "p-prism-a": () => ph(`<section class="pz"><h1 class="title"><span class="sp">${N.prism}</span>${act("search", "Ara")}</h1>${askBar("Ne lazımsa yaz")}${shelves(true)}</section>`),
  "p-prism-b": () => ph(`<section class="pz"><div class="say">${say}</div><div class="ledger">${ledger}</div></section>`),
  "p-prism-c": () => ph(`<section class="open">${openHead(true)}<div class="big" data-k="aqua"><div class="leaf">${FILES[1][4]}</div></div><ul class="film">${film.slice(0, 5).join("")}</ul><div class="words">${SHELF.map(([, ic, k, t]) => `<button class="chip lit" data-k="${k}">${i(ic)}${t}</button>`).join("")}</div><div class="write row">${act("plus", "Ekle")}<p class="sp">Değiştir ya da yeni iste</p><button class="go" aria-label="Gönder">${i("arrow-up")}</button></div></section>`),
  main: () => `<div class="desk">${rail("main")}<main class="sheet two"><section class="talk" data-k="blue">${head("", act("panel-right", "Yan bölme"))}<div class="flow">${chat()}</div>${write}</section>
    <aside class="side"><div class="tabs"><button aria-selected="true">${N.focus}</button><button>Bu sohbet</button><span class="sp"></span>${act("x", "Kapat")}</div><div class="pane">${sieve}${add}${jobs()}</div></aside></main></div>`,
  focus: () => `<div class="desk">${rail("focus")}<main class="sheet list"><aside class="side"><div class="tabs"><h1>${N.focus}</h1></div><div class="pane">${sieve}${add}${jobs("Portfolyo sitesini telefona uyarla")}</div></aside>
    <section class="talk" style="background:none"><div class="page sp" data-k="blue"><div class="tools"><span class="chip state" data-k="blue">${i("loader-circle")}Çalışıyor</span><span class="chip">${i("clock")}6 dakikadır</span><span class="sp"></span>${act("chevron-left", "Önceki")}<span class="chip" style="padding:0">2 / 5</span>${act("chevron-right", "Sonraki")}${act("message-circle", "Sohbeti aç")}${act("check", "Bitti")}${act("ellipsis", "Diğer")}</div>
    <div><h2>Portfolyo sitesini telefona uyarla</h2><p class="why">Menü ve proje kartları 390 piksel genişlikte taşmadan görünecek.</p></div>
    <div class="tools" style="gap:8px"><button class="btn">Sohbeti aç</button><button class="btn">Durdur</button></div>
    <div><h3>ALICE'in yaptıkları</h3><ol class="steps">${[["check", "green", "Bugünkü sayfayı üç genişlikte ölçtü", ""], ["check", "green", "Proje kartlarını tek sütuna aldı", ""], ["loader-circle", "blue", "Menüyü dar ekranda deniyor", "now"], ["clock", "gray", "Yazı boylarını ayarla", "later"], ["clock", "gray", "Son hali sana göster", "later"]].map(([ic, k, t, c]) => `<li class="${c}">${tile(ic, k)}${t}</li>`).join("")}</ol></div>
    <div><h3>Cevap</h3><div class="hers" style="margin-top:12px">Kartlar artık tek sütun. Menü dört bağlantıyla 360 pikselde taşıyordu, açılır menüye çeviriyorum.</div></div></div><div class="write" style="display:flex;align-items:center">${act("plus", "Ekle")}<p class="sp" style="padding:0 6px">Bu iş için yaz</p>${act("mic", "Konuş")}<button class="go" aria-label="Gönder">${i("arrow-up")}</button></div></section></main></div>`,
  prism: () => `<div class="desk">${rail("prism")}<main class="sheet"><section class="prism"><h1>Ne yapalım?</h1><div class="ask">${act("plus", "Ekle")}<p class="sp">Anlat, ALICE dosyayı hazırlayıp buraya koysun</p>${act("mic", "Konuş")}<button class="go" aria-label="Başlat">${i("arrow-up")}</button></div>${split}
    <div class="made"><h2 class="sp">ALICE'in yaptıkları</h2><button class="chip lit" data-k="violet">Hepsi</button><button class="chip">Belgeler</button><button class="chip">Tablolar</button><button class="chip">Sayfalar</button>${act("search", "Ara")}</div>
    <ul class="files">${FILES.map(([ic, k, n, m, h]) => `<li data-k="${k}"><div class="look"><div class="leaf">${h}</div></div><footer>${tile(ic, k)}<span class="sp"><b class="cut">${n}</b><small>${m}</small></span>${act("ellipsis", "Diğer")}</footer></li>`).join("")}</ul></section></main></div>`,
  "p-chat": () => `<div class="phone" data-k="blue"><section class="talk" style="background:none">${pHead}<div class="flow">${chat(true)}</div><div class="write">${act("plus", "Ekle")}<p>ALICE'e yaz</p>${act("mic", "Konuş")}<button class="go" aria-label="Gönder">${i("arrow-up")}</button></div></section>${foot("main")}</div>`,
  "p-focus": () => `<div class="phone" data-k="blue">${pHead}<div class="body"><h1 class="title"><span class="sp">${N.focus}</span>${act("plus", "İş ver")}</h1>${sieve}${jobs()}</div>${foot("focus")}</div>`,
  "p-prism": () => `<div class="phone" data-k="blue">${pHead}<div class="body"><h1 class="title">Ne yapalım?</h1><div class="ask" style="margin-top:6px"><p class="sp">Anlat, ALICE hazırlasın</p><button class="go" aria-label="Başlat">${i("arrow-up")}</button></div>${split}<div class="made"><h2 class="sp">ALICE'in yaptıkları</h2><button class="chip">Tüm türler${i("chevron-down")}</button>${act("search", "Ara")}</div><ul class="rows">${FILES.map(([ic, k, n, m]) => `<li>${tile(ic, k, 1)}<span class="sp"><b class="cut">${n}</b><small>${m}</small></span>${act("ellipsis", "Diğer")}</li>`).join("")}</ul></div>${foot("prism")}</div>`,
  "p-rooms": () => `<div class="phone"><div class="drawer"><div class="brand" style="height:48px;gap:11px" data-k="blue">${face}<b class="sp" style="margin:0">ALICE <span>Lumière</span></b></div><nav class="nav"><button data-k="orange" aria-current="page">${i("sun")}<span class="sp">${N.main}</span></button><button data-k="pink">${i("brain")}<span class="sp">${N.memory}</span></button></nav><div class="cap"><span class="sp">${N.rooms}</span></div>${rooms}<div class="rooms" style="margin-top:auto"><button>${tile("plus", "gray")}<span class="sp">${N.room}</span></button><button>${tile("archive", "gray")}<span class="sp">Arşiv</span></button></div></div></div>`,
};
/* ---- 22 Dec, after "like today's Create, but not the same": six panes of coloured glass, ALICE's light behind them, so each
   lies again on the floor in its own colour. One family, drawn here; the light on the floor is the pane itself, mirrored. */
const GLASS = {
  doc: `<rect x="38" y="8" width="46" height="60" rx="6" opacity=".26"/><rect x="46" y="18" width="20" height="5" rx="2.5"/><rect x="46" y="30" width="30" height="3.5" rx="1.75" opacity=".6"/><rect x="46" y="38" width="30" height="3.5" rx="1.75" opacity=".6"/><rect x="46" y="46" width="24" height="3.5" rx="1.75" opacity=".6"/><rect x="46" y="54" width="28" height="3.5" rx="1.75" opacity=".6"/>`,
  web: `<path d="M24 26v36a6 6 0 0 0 6 6h60a6 6 0 0 0 6-6V26z" opacity=".26"/><path d="M30 14h60a6 6 0 0 1 6 6v4H24v-4a6 6 0 0 1 6-6z"/><rect x="32" y="33" width="26" height="27" rx="4" opacity=".6"/><rect x="65" y="35" width="23" height="4" rx="2" opacity=".6"/><rect x="65" y="44" width="18" height="4" rx="2" opacity=".6"/><rect x="65" y="53" width="13" height="7" rx="3.5"/>`,
  sheet: [0, 1, 2, 3].map((r) => [0, 1, 2].map((c) => `<rect x="${24 + c * 25}" y="${12 + r * 14.5}" width="22" height="12" rx="3" opacity="${r === 0 ? 1 : c === 2 && r === 3 ? .8 : c === 0 ? .5 : .26}"/>`).join("")).join(""),
  deck: `<rect x="22" y="12" width="76" height="44" rx="6" opacity=".26"/><rect x="31" y="22" width="30" height="5" rx="2.5"/><rect x="31" y="33" width="22" height="3.5" rx="1.75" opacity=".6"/><rect x="31" y="41" width="26" height="3.5" rx="1.75" opacity=".6"/><circle cx="79" cy="34" r="10" opacity=".6"/><path d="M58 56h4v12h-4z" opacity=".6"/><rect x="44" y="65" width="32" height="3.5" rx="1.75"/>`,
  data: `<rect x="26" y="42" width="14" height="26" rx="4" opacity=".3"/><rect x="44" y="30" width="14" height="38" rx="4" opacity=".5"/><rect x="62" y="36" width="14" height="32" rx="4" opacity=".7"/><rect x="80" y="12" width="14" height="56" rx="4"/>`,
  art: `<circle cx="49" cy="33" r="21" opacity=".45"/><path d="M72 18 97 64a3 3 0 0 1-2.600 4H49.600A3 3 0 0 1 47 64z" opacity=".6"/>`,
};
const KIND6 = [["doc", "blue", "Belge", "bir belge", "içinde soğuk çalıştırma adımları olsun"], ["web", "orange", "Web sayfası", "bir web sayfası", ""], ["sheet", "aqua", "Tablo", "bir tablo", "içinde aralık faturaları olsun"], ["deck", "yellow", "Sunum", "bir sunum", ""], ["data", "violet", "Grafik", "bir grafik", ""], ["art", "pink", "Tasarım", "bir tasarım", ""]];
const pane6 = ([id, k, t], on) => `<button class="gl${on ? " on" : ""}" data-c="${k}"><svg viewBox="0 0 120 104" aria-hidden="true"><defs><linearGradient id="f${id}" x1="0" y1="70" x2="0" y2="102" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#fff" stop-opacity=".62"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient><mask id="m${id}" maskUnits="userSpaceOnUse" x="-60" y="68" width="240" height="40"><rect x="-60" y="68" width="240" height="40" fill="url(#f${id})"/></mask></defs><g id="g${id}">${GLASS[id]}</g><g mask="url(#m${id})"><use href="#g${id}" transform="matrix(1 0 -.62 -.56 43 107)"/></g></svg><b>${VIEW === "p-prism-e" && id === "web" ? "Sayfa" : t}</b></button>`;
const six = (sel) => `<div class="six">${KIND6.map((x) => pane6(x, x[0] === sel)).join("")}</div>`;
const card4 = (f) => `<li data-c="${f[1]}"><div class="view"><div class="leaf">${f[4]}</div></div><footer><span class="nm sp"><b class="cut">${f[2]}</b><small>${f[3]}</small></span>${act("ellipsis", "Diğer")}</footer></li>`;
const RECENT = [FILES[1], FILES[0], FILES[2], FILES[3], ...MORE];
const ownHead = (t) => `<div class="own"><h2 class="sp">${t}</h2>${VIEW.startsWith("p-") ? `<button class="chip">Tüm türler${i("chevron-down")}</button>` : ["Hepsi", "Belge", "Tablo", "Web sayfası", "Sunum"].map((x, n) => `<button class="chip${n ? "" : " lit"}">${x}</button>`).join("")}${act("search", "Ara")}${act(VIEW.startsWith("p-") ? "list" : "arrow-down-up", "Sırala")}</div>`;
const askBox = (phone) => `<div class="askb"><p class="sp">${phone ? "Bana bir tablo hazırla…" : "Bana bir tablo hazırla, içinde aralık faturaları olsun"}</p>${act("mic", "Konuş")}<button class="go" aria-label="Başlat">${i("arrow-up")}</button></div>`;
// the box lets the light through: one ray per kind, from the box's edge down to its pane
const rays = (w, h, from, to, sel) => `<svg class="rays" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><defs>${KIND6.map(([id, k]) => `<linearGradient id="r${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--c-${k})" stop-opacity="${id === sel ? .5 : .24}"/><stop offset="1" stop-color="var(--c-${k})" stop-opacity="${id === sel ? .16 : .03}"/></linearGradient>`).join("")}</defs>${KIND6.map(([id], n) => { const a = (w - from) / 2 + n * from / 6, b = n * w / 6 + (w / 6 - to) / 2; return `<path d="M${a} 0H${a + from / 6}L${b + to} ${h}H${b}z" fill="url(#r${id})"/>`; }).join("")}</svg>`;
const sayBox = (phone) => `<div class="askb say2" data-c="aqua"><p class="sp">ALICE bana <u>bir tablo</u> hazırlasın, <span>içinde aralık faturaları olsun</span></p><div class="sb">${act("plus", "Dosya ekle")}<span class="sp"></span>${act("mic", "Konuş")}<button class="go" aria-label="Başlat">${i("arrow-up")}</button></div></div>`;
Object.assign(VIEWS, {
  "prism-d": () => desk(`<section class="pd"><div class="openg"><h1>ALICE ne yapsın?</h1>${askBox()}${six("")}</div>${ownHead("Son dosyaların")}<ul class="cards">${RECENT.slice(0, 7).map(card4).join("")}</ul></section>`),
  "prism-e": () => desk(`<section class="pd pe"><div class="beam"><h1>Bugün ne yapalım?</h1>${sayBox()}${rays(1000, 96, 560, 96, "sheet")}${six("sheet")}</div>${ownHead("Son dosyaların")}<ul class="cards wide">${RECENT.slice(0, 7).map(card4).join("")}</ul></section>`),
  "p-prism-d": () => ph(`<section class="pd"><div class="openg"><h1>ALICE ne yapsın?</h1>${askBox(true)}${six("")}</div>${ownHead("Son dosyaların")}<ul class="cards">${RECENT.slice(0, 4).map(card4).join("")}</ul></section>`),
  "p-prism-e": () => ph(`<section class="pd pe"><div class="beam"><h1>Bugün ne yapalım?</h1>${sayBox(true)}${rays(358, 54, 250, 46, "sheet")}${six("sheet")}</div>${ownHead("Son dosyaların")}<ul class="cards">${RECENT.slice(0, 4).map(card4).join("")}</ul></section>`),
});
document.getElementById("stage").innerHTML = VIEWS[VIEW]();
