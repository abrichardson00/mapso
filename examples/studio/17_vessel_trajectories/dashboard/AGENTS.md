# React starter instructions

Follow the `marimo-studio` skill for notebook ownership, projection selection,
view lifecycle, and validation. This file covers the React project supplied by
this starter.

## Project intent

The vessel trajectories demo of mapso on its docs site: `scripts/build_docs.py` exports
this view with the WASM runtime to `docs/studio/17_vessel_trajectories/`, and
`docs/examples/vessels/dashboard.md` shows it in a full-screen iframe under the docs'
header and tabs. Laid out like the earthquakes dashboard (examples/studio/08_earthquakes):
the description top left, the clicked vessel's tiles top right, the map with its controls
to its right.

- Data: the notebook's map (`map_view`), its controls (`type_filter`, `time_window`,
  `layer_style`) and the plain value it prepares for this view: `vessel_overview` (dict:
  the clicked vessel or null, and the time window; `components/VesselOverview.tsx`).
  The notebook reads its data over HTTP from the mapso-example-data repository, so the
  view's export ships no tile set.
- Look: the docs site's (Zensical's default theme, teal accent). Colours and fonts come
  ONLY from `src/tokens.css`, a copy of `docs/stylesheets/tokens.css` - change that file
  and let the build copy it. Light/dark follows the docs (`src/lib/theme.ts`).
  `style.css`, `lib/theme.ts`, `components/Booting.tsx` and `ThemeToggle.tsx` started as
  copies of the earthquakes view's: keep fixes to them in step.
- No extra dependencies.
- Links leave with `target="_top"` (Studio's router would take them otherwise); the
  "back to docs" link hides when the page is framed by the docs.

## Use the supplied Studio integration

The target array mapped to `<marimo-cell>` in `src/App.tsx` starts with each
enabled notebook cell that may display output, including literal Markdown, in
document order. Edit that array and its surrounding JSX to keep, reorder, group,
or replace targets as the component design develops.

- `src/marimo-studio.d.ts` types the Studio custom elements and attributes for
  React. Keep the reference at the top of `src/App.tsx`. Extend application
  types in a separate declaration when the page introduces its own elements.
- `src/lib/use-marimo-value.ts` adapts an explicit `mo-value` host into React
  state. Keep the host in JSX so Studio can inspect and authorize its selector.

```tsx
import { type MarimoTable, useMarimoValue } from "./lib/use-marimo-value.ts";

type Row = { id: string; label: string };

const { hostRef, value: rows } = useMarimoValue<MarimoTable<Row>>("rows");

return (
  <section>
    <span ref={hostRef} hidden mo-value="rows" />
    <output>{rows?.numRows ?? 0}</output>
  </section>
);
```

Use the supplied declarations as the type contract. A custom-element type error
indicates a missing declaration reference or an invalid attribute.

Eager dataframes arrive as a shared `MarimoTable` backed by Flechette. Use
[https://github.com/uwdata/flechette](https://github.com/uwdata/flechette) as
the table API reference. Keep data columnar with `getChild()`, `select()`, and
`toColumns()`. Call `toArray()` when a component needs row objects.

Treat the table as immutable. `getMarimoDataSource(table)` returns its codec,
fingerprint, and shared Arrow IPC bytes. Copy the bytes before mutating them.

## Add dependencies

Studio builds with the frozen `deno.lock`, so builds never change dependencies.
Add a package with one intentional update from the view root. Run the Deno from
`marimo-studio[deno]` through the Python interpreter of the environment that
runs Studio, so the update and later builds use the same Deno. From marimo code
mode, that interpreter is the kernel's `sys.executable`.

```console
python -m deno add --frozen=false --save-exact \
  npm:d3@7 \
  npm:@observablehq/plot@0.6 \
  npm:arquero@8 \
  jsr:@std/csv@1
```

The command updates `deno.json` and `deno.lock` together. Import the aliases it
writes to `deno.json`:

```ts
import * as d3 from "d3";
import * as Plot from "@observablehq/plot";
import * as aq from "arquero";
import { parse as parseCsv } from "@std/csv";
```

Choose the packages the page actually needs. D3 and Observable Plot render
visualizations, Arquero transforms tabular data, and `@std/csv` parses CSV
through JSR. Deno also accepts registry package subpaths and explicit local
aliases when a package's documentation calls for them.

Keep `minimumDependencyAge` and the frozen lockfile policy intact. Commit both
`deno.json` and `deno.lock` after adding or changing a dependency.

## Work within the React project

- Build with the React 19 and Deno versions pinned in `deno.json` and
  `deno.lock`.
- Keep the application entry in `src/main.tsx` and compose page components from
  `src/App.tsx` or focused modules under `src/`.
- Keep page styles in `src/style.css` or local CSS modules imported by the
  component that owns them.
- Put static files under `public/` and reference them from the page. The
  provider copies that directory into the built artifact.
- Prefer React state and browser APIs already available in the project.

Studio's React build runs type checking before bundling. Treat that build as the
acceptance boundary for declarations, imports, and packaged assets.

## Load remote font stylesheets

Link remote font stylesheets from `src/index.html` with
`<link rel="stylesheet">`. The Deno CSS bundler cannot load Google Fonts through
CSS `@import`. Linked stylesheets require browser network access and a hosting
policy that permits the stylesheet and font origins. Keep a fallback font in the
view's CSS.

## Link custom results to notebook inputs

Keep projection hosts explicit in authored source. Custom regions need every
kernel input, a readable label, and a rendering-source reference such as
`{"path":"src/App.tsx"}`. Keep these attributes on authored elements outside
native output subtrees. Follow the installed Studio skill's
`references/projections.md` for the shared contract:

```python
import marimo_studio

print(marimo_studio.agent.skill().file("references/projections.md").read_text())
```

## Maintain project ignore rules

You own this view project's `.gitignore`. When adding libraries, extensions, or
build tools, ignore their generated files, caches, local configuration, and
secrets. Keep authored source, dependency manifests, and lockfiles tracked.
Studio keeps its own build state and lock files out of Git. Check
`git status --short --ignored` after running new tooling and update the view's
ignore rules before committing.
