// A hover menu under a nav tab, listing that section's pages (the Examples tab). A
// subsection (an example topic, e.g. California earthquakes) is an entry whose own pages
// fly out beside it on hover or keyboard focus; the entry itself opens its first page. Zensical's tabs link only to a section's first page; the
// pages themselves are in the navigation tree every page carries (the mobile drawer),
// so the menu is built from that - zensical.toml's nav stays the one list of pages.
//
// Runs on every page view: Zensical's instant navigation swaps the page (header and
// tabs included) without a reload and announces it on `document$`.

// (In its own scope: a classic script shares the page's globals - `label` clashed.)
(() => {
  const MENU_TABS = ["Examples"];

  const label = (node) => node?.textContent.trim().replace(/\s+/g, " ") ?? "";

  // a menu of a nav section's entries: a page is a link, a subsection a link to its
  // first page with a menu of all of them (one level deep is all the nav has)
  function menuOf(section, className) {
    const items = section.querySelectorAll(":scope > nav > .md-nav__list > .md-nav__item");
    const menu = document.createElement("ul");
    menu.className = className;
    for (const node of items) {
      const link = node.querySelector(":scope > a.md-nav__link");
      const item = document.createElement("li");
      const a = document.createElement("a");
      if (link) {
        a.href = link.href;
        a.textContent = label(link);
        a.classList.toggle("active", link.classList.contains("md-nav__link--active"));
        item.append(a);
      } else if (node.classList.contains("md-nav__item--nested")) {
        const sub = menuOf(node, "mapso-tab-submenu");
        const first = sub?.querySelector("a");
        if (!first) continue;
        a.href = first.href;
        a.textContent = label(node.querySelector(":scope > .md-nav__link"));
        a.classList.add("mapso-tab-menu__topic");
        a.classList.toggle("active", !!sub.querySelector("a.active"));
        item.classList.add("mapso-tab-menu__item--topic");
        item.append(a, sub);
      } else continue;
      menu.append(item);
    }
    return menu.children.length ? menu : null;
  }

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
      const menu = section && menuOf(section, "mapso-tab-menu");
      if (!menu) continue;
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
