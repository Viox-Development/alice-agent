const say = (name) => chrome.i18n.getMessage(name);
document.documentElement.lang = chrome.i18n.getUILanguage();
document.getElementById("label").textContent = say("status");
chrome.runtime.sendMessage("state", (s) => {
  const el = document.getElementById("st");
  el.textContent = say(s === "on" ? "on" : "off");
  if (s === "on") el.className = "ok";
});
