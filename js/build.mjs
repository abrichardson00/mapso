// Build the widget into src/mapso/map/widget/static/: one ESM bundle (MapLibre and
// mapbox-gl-draw included, so the widget needs no CDN) and one stylesheet.
import { build } from "esbuild";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";

const out = new URL("../src/mapso/widget/static/", import.meta.url);
mkdirSync(out, { recursive: true });

// MapLibre's worker messaging (src/util/actor.ts) drops any message whose `origin` field
// differs from the receiver's `location.origin`. In a sandboxed iframe WITHOUT
// allow-same-origin - which is how marimo-studio serves its views - the page's
// location.origin is still "http://host:port" while its blob workers report "null", so
// every worker reply is silently dropped and the style never finishes loading (a blank
// map, no error). `self.origin` is the document's real (security) origin: "null" on both
// sides there, and identical to location.origin everywhere else. The dist file builds the
// worker blob from this same source text, so one replacement patches both sides.
const ACTOR_ORIGIN_PATCHES = 6;
const patchMaplibreOrigin = {
  name: "patch-maplibre-origin",
  setup(b) {
    b.onLoad({ filter: /maplibre-gl[\\/]dist[\\/]maplibre-gl\.js$/ }, (args) => {
      const src = readFileSync(args.path, "utf8");
      const count = src.split("location.origin").length - 1;
      if (count !== ACTOR_ORIGIN_PATCHES) {
        throw new Error(
          `maplibre-gl origin patch: expected ${ACTOR_ORIGIN_PATCHES} 'location.origin' in ${args.path}, found ${count} - re-check src/util/actor.ts for this version`,
        );
      }
      return { contents: src.replaceAll("location.origin", "self.origin"), loader: "js" };
    });
  },
};

await build({
  entryPoints: ["src/index.js"],
  plugins: [patchMaplibreOrigin],
  bundle: true,
  format: "esm",
  minify: true,
  target: "es2022",
  legalComments: "eof",
  outfile: new URL("widget.js", out).pathname,
});

const css = [
  "node_modules/maplibre-gl/dist/maplibre-gl.css",
  "node_modules/@mapbox/mapbox-gl-draw/dist/mapbox-gl-draw.css",
  "src/widget.css",
].map((p) => readFileSync(p, "utf8")).join("\n");
writeFileSync(new URL("widget.css", out), css);
console.log("built", out.pathname);
