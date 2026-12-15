/*
 * The gallery on the landing page (docs/index.md): a stack of example pictures with a
 * panel beside it naming the one in front. The stack keeps the order of gallery.toml: the
 * pictures before the front one are behind it on the left, those after on the right, and
 * it does not wrap around. Clicking a picture behind (or the arrows, the arrow keys, a
 * swipe) brings it to the front. Clicking the front picture opens its example.
 *
 * Its content is assets/gallery/gallery.json, written by scripts/gallery.py from
 * docs/gallery.toml with the pictures it took (a light and a dark one per example; CSS
 * shows the one for the page's scheme). Paths in it are relative to the site root.
 */
(() => {
  const VISIBLE = 2; // pictures shown on each side of the front one


  const el = (tag, cls, attrs = {}) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  };

  const render = (host, examples, root) => {
    const n = examples.length;
    let front = 0;

    const stage = el("div", "mapso-gallery__stage");
    const cards = examples.map((example, k) => {
      const card = el("button", "mapso-gallery__card", { type: "button" });
      for (const scheme of ["light", "dark"]) {
        const img = el("img", `mapso-gallery__img mapso-gallery__img--${scheme}`, {
          src: new URL(example.images[scheme], root).href,
          alt: scheme === "light" ? `${example.title}: a map from the example` : "",
          loading: k === 0 ? "eager" : "lazy",
          draggable: "false",
        });
        card.append(img);
      }
      card.addEventListener("click", () => {
        if (k === front) window.location.href = new URL(example.href, root).href;
        else show(k);
      });
      stage.append(card);
      return card;
    });

    const panel = el("div", "mapso-gallery__panel", { "aria-live": "polite" });
    const count = el("p", "mapso-gallery__count");
    const title = el("p", "mapso-gallery__title");
    const blurb = el("p", "mapso-gallery__blurb");
    const link = el("a", "md-button md-button--primary mapso-gallery__link");
    const nav = el("div", "mapso-gallery__nav");
    const prev = el("button", "mapso-gallery__arrow", { type: "button", "aria-label": "Previous example" });
    const next = el("button", "mapso-gallery__arrow", { type: "button", "aria-label": "Next example" });
    prev.textContent = "←";
    next.textContent = "→";
    prev.addEventListener("click", () => show(front - 1));
    next.addEventListener("click", () => show(front + 1));
    nav.append(prev, count, next);
    const text = el("div", "mapso-gallery__text");
    text.append(title, blurb, link);
    panel.append(text, nav);
    if (n < 2) nav.hidden = true;

    function show(k) {
      front = Math.min(Math.max(k, 0), n - 1);
      prev.disabled = front === 0;
      next.disabled = front === n - 1;
      cards.forEach((card, j) => {
        const d = j - front; // left of the front one if before it, right if after
        card.style.setProperty("--d", d);
        card.style.setProperty("--ad", Math.abs(d));
        card.style.zIndex = String(n - Math.abs(d));
        card.classList.toggle("is-front", d === 0);
        card.classList.toggle("is-hidden", Math.abs(d) > VISIBLE);
        card.tabIndex = Math.abs(d) > VISIBLE ? -1 : 0;
        const example = examples[j];
        card.setAttribute("aria-label", d === 0 ? `${example.link_text}: ${example.title}`
                                                : `Show ${example.title}`);
      });
      const example = examples[front];
      text.classList.remove("is-changing");
      void text.offsetWidth; // restart the fade-in
      text.classList.add("is-changing");
      count.textContent = `${front + 1} / ${n}`;
      title.textContent = example.title;
      blurb.textContent = example.blurb;
      link.textContent = `${example.link_text} →`;
      link.href = new URL(example.href, root).href;
      if (example.external) link.setAttribute("target", "_blank");
      else link.removeAttribute("target");
    }

    host.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") show(front - 1);
      else if (e.key === "ArrowRight") show(front + 1);
      else return;
      e.preventDefault();
    });

    // a horizontal swipe over the stack flicks it along
    let startX = null;
    stage.addEventListener("pointerdown", (e) => { startX = e.clientX; });
    stage.addEventListener("pointerup", (e) => {
      if (startX === null) return;
      const dx = e.clientX - startX;
      startX = null;
      if (Math.abs(dx) > 40) {
        show(front + (dx < 0 ? 1 : -1));
        // the click that follows the swipe must not open the front example
        stage.addEventListener("click", (c) => c.stopPropagation(), { capture: true, once: true });
      }
    });

    host.replaceChildren(stage, panel);
    host.classList.add("is-ready");
    show(0);
  };

  const setup = async () => {
    for (const host of document.querySelectorAll(".mapso-gallery:not(.is-ready)")) {
      const src = new URL(host.dataset.src, window.location.href);
      const root = new URL(host.dataset.root ?? "../../", src); // the site root
      try {
        const response = await fetch(src);
        if (!response.ok) throw new Error(`${response.status} ${src}`);
        const { examples } = await response.json();
        if (examples?.length) render(host, examples, root);
        else host.hidden = true;
      } catch (error) {
        console.error("[mapso] gallery:", error);
        host.hidden = true;
      }
    }
  };

  // like tab-menus.js: re-run after each instant navigation (document$ is Zensical's)
  document.addEventListener("DOMContentLoaded", () => {
    if (typeof document$ !== "undefined") document$.subscribe(setup);
    else setup();
  });
})();
