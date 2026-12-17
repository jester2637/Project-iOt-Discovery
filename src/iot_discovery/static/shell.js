// App shell: sidebar navigation between views.
// Views are plain sections; this file only shows/hides them and announces the change.
(() => {
  const VIEWS = {
    home: "homeView",
    controls: "controlsView",
    lightning: "lightningView",
    devices: "devicesView",
    areas: "areasView",
    center: "controlCenterView",
    activity: "activityView",
  };
  const STORAGE_KEY = "iot_dashboard_view";
  const tabs = [...document.querySelectorAll(".view-tab[data-view]")];

  function remember(name) {
    try { localStorage.setItem(STORAGE_KEY, name); } catch (_) { /* optional */ }
  }
  function remembered() {
    try { return localStorage.getItem(STORAGE_KEY); } catch (_) { return null; }
  }

  function showView(name, persist = true) {
    if (!VIEWS[name]) name = "home";
    for (const [view, id] of Object.entries(VIEWS)) {
      document.getElementById(id)?.classList.toggle("hidden", view !== name);
    }
    for (const tab of tabs) {
      const active = tab.dataset.view === name;
      tab.setAttribute("aria-selected", String(active));
      tab.classList.toggle("active", active);
      tab.tabIndex = active ? 0 : -1;
    }
    document.body.dataset.view = name;
    if (persist) remember(name);
    window.dispatchEvent(new CustomEvent("iot-view-change", {detail: {view: name}}));
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      showView(tab.dataset.view);
      document.getElementById("main")?.scrollTo?.({top: 0});
      window.scrollTo({top: 0});
    });
    tab.addEventListener("keydown", (event) => {
      const keys = ["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft"];
      if (!keys.includes(event.key)) return;
      event.preventDefault();
      const step = event.key === "ArrowDown" || event.key === "ArrowRight" ? 1 : -1;
      const next = tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length];
      next.focus();
      showView(next.dataset.view);
    });
  }

  window.iotShowView = showView;
  window.iotCurrentView = () => document.body.dataset.view || "home";
  showView(remembered() || "home", false);
})();
