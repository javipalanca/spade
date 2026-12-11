// The entry point of every page: the shell (theme, menu, avatars, live status)
// and the application of the page (if it has one).
import { html, render, BOOT, STATIC, store, startStore, avatarStyle, initials, presenceTone, presenceLabel } from "./lib.js";
import { mountToasts, ErrorBox } from "./ui.js";
import { loadExtensions } from "./extensions.js";

const PAGES = {
  index: () => import("./pages/index.js"),
  messages: () => import("./pages/messages.js"),
  behaviour: () => import("./pages/behaviour.js"),
  contact: () => import("./pages/contact.js"),
  presence: () => import("./pages/presence.js"),
  logs: () => import("./pages/logs.js"),
};

function setupShell() {
  for (const element of document.querySelectorAll("[data-avatar]")) {
    const jid = element.dataset.avatar;
    element.setAttribute("style", avatarStyle(jid));
    element.insertAdjacentText("afterbegin", initials(jid));
  }
  const themeButton = document.querySelector("[data-toggle-theme]");
  const setThemeIcon = () => {
    const use = themeButton && themeButton.querySelector("use");
    if (use) use.setAttribute("href", `${STATIC}/icons.svg#${document.documentElement.dataset.theme === "dark" ? "sun" : "moon"}`);
  };
  setThemeIcon();
  if (themeButton) {
    themeButton.addEventListener("click", () => {
      const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = theme;
      localStorage.setItem("spade-theme", theme);
      setThemeIcon();
    });
  }
  const sidebar = document.getElementById("sidebar");
  const toggle = document.querySelector("[data-toggle-sidebar]");
  if (sidebar && toggle) {
    toggle.addEventListener("click", (e) => {
      e.stopPropagation();
      sidebar.classList.toggle("open");
    });
    document.addEventListener("click", (e) => {
      if (sidebar.classList.contains("open") && !sidebar.contains(e.target)) sidebar.classList.remove("open");
    });
  }
  // the presence of the agent itself, in the menu
  const dot = document.querySelector("[data-own-presence]");
  const showPresence = (presence) => {
    if (!dot) return;
    dot.className = "dot " + presenceTone(presence);
    dot.title = presenceLabel(presence) + (presence && presence.status ? ` — ${presence.status}` : "");
  };
  showPresence(BOOT.agent && BOOT.agent.presence);
  store.listeners.add((batch) => {
    for (const event of batch) if (event.kind === "presence.own") showPresence(event.data);
  });
}

async function main() {
  setupShell();
  mountToasts();
  startStore();
  const extensions = await loadExtensions(BOOT.extensions);
  const root = document.getElementById("spade-app");
  if (!root) return;
  if (BOOT.page === "extension") {
    const name = BOOT.data && BOOT.data.extension;
    const module = extensions[name];
    const Page = module && module.Page;
    render(Page
      ? html`<${Page} data=${BOOT.data || {}} />`
      : html`<${ErrorBox} error=${`The extension ${name} could not be loaded: see the console of the browser.`} />`, root);
    return;
  }
  const loader = BOOT.page && PAGES[BOOT.page];
  if (!loader) return;
  const module = await loader();
  render(html`<${module.default} data=${BOOT.data || {}} />`, root);
}

main();
