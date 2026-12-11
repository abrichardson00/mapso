// A hover menu under a nav tab, listing that section's pages (the Examples tab: one
// entry per example app). Zensical's tabs link only to a section's first page; the
// pages themselves are in the navigation tree every page carries (the mobile drawer),
// so the menu is built from that - zensical.toml's nav stays the one list of pages.
//
// Runs on every page view: Zensical's instant navigation swaps the page (header and
// tabs included) without a reload and announces it on `document$`.

// (In its own scope: a classic script shares the page's globals - `label` clashed.)
(() => {
  const MENU_TABS = ["Examples"];

  const label = (node) => node?.textContent.trim().replace(/\s+/g, " ") ?? "";

  function addTabMenus() {
    const sections = document.querySelectorAll(
      ".md-nav--primary > .md-nav__list > .md-nav__item--nested",
    );
    for (const tab of document.querySelectorAll(".md-tabs__item")) {
      const name = label(tab.querySelector(".md-tabs__link"));
      if (!MENU_TABS.includes(name) || tab.querySelector(".mapso-tab-menu")) continue;
      const section = [...sections].find(
        (s) => label(s.querySelector(":scope > .md-nav__link, :scope > .md-nav__container > a")) === name,
      );
      const links = section?.querySelectorAll(
        ":scope > nav > .md-nav__list > .md-nav__item > a.md-nav__link",
      );
      if (!links?.length) continue;
      const menu = document.createElement("ul");
      menu.className = "mapso-tab-menu";
      for (const link of links) {
        const item = document.createElement("li");
        const a = document.createElement("a");
        a.href = link.href;
        a.textContent = label(link);
        if (link.classList.contains("md-nav__link--active")) a.classList.add("active");
        item.append(a);
        menu.append(item);
      }
      tab.classList.add("mapso-tab--menu");
      tab.append(menu);
    }
  }

  // this script loads before Zensical's bundle, which defines document$: subscribe once
  // the page has parsed (every classic script has run by then)
  document.addEventListener("DOMContentLoaded", () => {
    if (typeof document$ !== "undefined") document$.subscribe(addTabMenus);
    else addTabMenus();
  });
})();
