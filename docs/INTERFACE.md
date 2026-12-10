# Px 3D Gene Interface — Architecture

How the interactive 3D target browser is built, from raw exports to the standalone HTML you
open in a browser. This is the durable map of *how the pieces fit together*; day-to-day state and
decisions live in [`wiki/wiki.md`](../wiki/wiki.md).

> **Scope:** the interface-build path only — `python/Px_interface.py`,
> `plot_3d_interface` + the `_INTERFACE_INJECT` template + the volcano helpers in
> `python/functions.py`, and `config/config.yaml`. Unrelated code (OpenTargets scoring, GSEA/ORA
> enrichment, plate ablation, autoresearch) is out of scope.

---

## 1. Data flow at a glance

```mermaid
flowchart TD
  subgraph load["DATA (Px_interface.py) — load raw"]
    A[df_raw / MS<br/>broad proteomics] --> C
    B[FBX tranches<br/>WT/MLN/KO curated] --> C
    S[serac_df / SAR R2 /<br/>OpenTargets / pharma+BMS] --> C
  end
  C[OUTPUT.combine_datasets<br/>→ measure / mscore / report / plate2date]
  C --> D[OUTPUT.get_iface<br/>→ iface_df, compounds_df, meas, plate2date]
  D -->|IFACE_OVERWRITE writes parquet;<br/>else loads + frees heavy frames| E[OUTPUT.build_interface]
  E -->|~60 kwargs| F[functions.plot_3d_interface]
  F --> G1[Serac_Px_interface.html<br/>Plotly Scatter3d + _INTERFACE_INJECT]
  F --> G2[Serac_Px_interface_data.js<br/>~52 window.__X__ globals, deferred]
  F --> G3[volcanoes_px/*.svg + ring_pos.json]
  F --> G4[srb_png/*.png thumbnails]
  F -->|return_panels| H[panels.json cache]
```

**One dot per gene**, positioned by three axes: **x = SAR predictability (R²)**, **y = OpenTargets
association** (`px.gene_association`: with config `ASSOC_SOURCE: opentarget`, the `px_ms_score_glues` value of a
validation target, else the RDS `opentarget` table; with `ot_cache`, the max `OT_CACHE` overall_score),
**z = MS score**. Hovering a dot opens the compound panel (structures only). **Clicking**
a dot pins the panel and marks the gene with a **green ring**; volcanoes then appear on hovering a
compound row (WT/MLN/KO stems are linked by a cross-plate hover trace). Esc/✕ unpins and reverts the ring.
The peek closes only when the pointer leaves the whole panel, and the row of compound cells keeps its width
at the right edge: the panel is fixed to the right and grows to the left, so the cells stay under the
pointer (2026-10-23; before, they moved and the peek closed on the way to the next compound).

The whole thing is **static + offline**: one HTML, a deferred `_data.js` sidecar, a folder of SVG
volcanoes, and thumbnails. No server; it runs from a `file://` double-click.

---

## 2. The build pipeline (`python/Px_interface.py`)

Three classes: **`PARAMS`** (reads `config.yaml`), **`DATA`** (loads raw inputs), **`OUTPUT`**
(combines + builds + renders).

| Step | Method | What it produces |
|---|---|---|
| Load | `DATA.load_new_df` / `load_old_df` / `load_chemical_lib_df` | `df_raw`, `MS`, `FBX_MEASURE/MSSCORE/REPORT`, `serac_df`, `target2R2_df`, `uc2compound`. Tranches are auto-discovered by their FBX_REPORT, with one listing per folder (`TRANCHE_CSVS`; `params.dbx_glob` / `params.dbx` stream from Dropbox with rclone on the cluster). With `PX_SOURCE: rds`, `load_rds_fbx` reads the Px database + `PX_ARCHIVE_DIR` instead, and `combine_datasets` takes the plate dates from `PX_DATES`; a tranche may **omit a kind** (validation-only: MEASURE+REPORT, no MSSCORE) — `_fbx_csv` returns `None` and `_load_fbx` skips it (with a `> note:` line). A tranche may also **omit the `plate` column** — `_ensure_plate` reconstructs it from the uniquecontrast (`…_complement_Pw144VM_BIND` → `Pw144VMBIND`) |
| PNGs (opt-in) | `DATA.download_cdd_pngs` | downloads from CDD Vault the library PNGs that `SRB_PNG_DIR` does not have, when `UPDATE_PNGS` is true (no-op otherwise) |
| Combine | `OUTPUT.combine_datasets` | `measure`, `mscore` (both per-compound, one row per (gene,uniquecontrast)), `report`, `plate2date` — FBX wins on shared uniquecontrasts |
| Validation lists | `OUTPUT.get_de_validated` | `validated_targets`/`devalidated_targets`, `validated_compounds`/`devalidated_compounds` (FBXO31 ligase-dependent vs not) |
| Render inputs | `OUTPUT.get_iface` | **the render inputs** — `iface_df`, `compounds_df`, `meas`, `compound_table`, `plate2date` |
| Render | `OUTPUT.build_interface` | delegates to `plot_3d_interface`; owns colour dicts + the panels.json cache |

### The render inputs (`get_iface`)

- **`iface_df`** — one row per gene: `R2` (SAR), `association_score` (`px.gene_association`) + top
  `disease_area` (`OT_CACHE` therapeutic areas, ranked by `PRIORITY_DISEASE_AREAS`), `ms_score` + `ms_source` (`px.gene_ms_score`: the
  validation score of a validation target, else the highest FBX score, else the April-May score; see
  `docs/data_transform.md`). Genes with `R2 > PHARMA_R2_CUTOFF`
  that are in the pharma/BMS lists get `disease_area = 'pharma'`/`'BMS'`.
- **`compounds_df`** — one row per (gene, compound, plate) significant-**down** hit, plus report
  metadata, SMILES, `molecule_batch_id`, **validation-stem completion rows** (`is_completion=True`):
  a gene significant in a stem's WT but not its KO gets a ride-along KO row *iff* the compound was
  actually run there and the gene was measured (else the condition is correctly omitted), and
  **primary-screen attach rows** (`is_primary=True`): for each validation hit, the compound's broad
  primary-screen volcano — the non-validation contrast where the gene has the highest MS score (else
  its strongest-logfc measurement) — is flagged (an existing hit row in place, else a ride-along
  added), so the client can render it as the stem's leading cell and link it into the hover-trace.
  **Validation-target rows** (`is_target=True`, 2026-10-12): a validation REPORT names the gene(s) that
  each experiment tests in its `target` column (`;`-separated, e.g. `STAT2;PDCD2L`). Each (target gene,
  contrast) that has no row yet, and that the contrast measured, gets a not-significant row at the
  gene's mean logfc (`validation_target_rows`). Thus the gene's panel shows every tested compound, also a
  negative result. The key is the contrast, so each batch of a compound (e.g. `-001` and `-002`) shows.
  These rows also have `is_completion=True` (not a hit: no export, no dot size, no MS-slider filter).
- **`meas`** — the volcano source (unified `measure`, noisy plates dropped, 0.0 p-values floored).
- **`plate2date`** — `{plate: date}` for the date-nested Plates filter. A plate with no date is not in it
  (`PX_KEEP_UNDATED`, or a plate name that differs from the `PX_DATES` name).
- **`compound_table`** (2026-11-12) — the rows of the Compound tab: one per (`molecule_batch_id`, gene) that
  a validation report names in `target` (`tested_target_pairs`, on the validation plates only). The batch id
  comes from the `compounds_df` rows of the contrast, so a contrast with no panel row gives no row. Saved as
  `compound_table.parquet`; a checkpoint from before 2026-11-12 has none, so the tab stays empty until a build
  with `IFACE_OVERWRITE: true`.
- **`silent_df`** (2026-12-09, user request) — the experiments of the batches with no hit, one Compound tab "-" row
  per batch (`silent_experiments`). An experiment has a hit when it has a significant-down gene (`_hit`) and its
  REPORT activity is not `Silent`; a batch with no such experiment is silent. Out: the experiments that `meas` did
  not measure, the compounds outside `chemlib`, the controls and contaminants, and the tested-target batches
  (`compound_table`). The batch id comes from `batch_ids`: the df_raw id of the contrast (`_uc2mbid`), else the
  contrast name when it starts with the compound (the part before `_vs_`, with `-` for `.`), else NaN (the
  compound is then the key). Columns: `molecule_batch_id`, `compound`, `plate`, `uniquecontrast`, `activity` (the
  REPORT value), `n_genes`, the `chemlib` columns. Saved as `silent_df.parquet`; a checkpoint from before
  2026-12-09 has none, so the tab has no "-" row until a build with `IFACE_OVERWRITE: true`.

### `IFACE_OVERWRITE` (the big switch)

`True` → rebuild the four inputs and **save** them to `IFACE_DIR/` (parquet + json).
`False` → **load** them back and free the heavy upstream frames (`df_raw`, `FBX_*`, `measure`…),
so you can re-render fast without re-running the combine. **Coupled with the panels/volcano caches
(§4).**

---

## 3. `plot_3d_interface` (functions.py:3951)

Keyword-only render function (~60 kwargs). Pipeline inside:

1. **Filter + highlight** (`4103+`) — drop NaN-axis / excluded / z-clipped genes (`must_include`
   bypasses all). Corner-distance rank picks the highlight set. **When `range_sliders=True`,
   `highlighted` is replaced by *all* plotted genes** so every gene gets a compound panel (the
   client recomputes the colour/grey split live). This is why the panel build is large — and why
   the panels cache exists.
2. **Compound panels** — either **load from `panels=`** (cache) or **rebuild**: thumbnails +
   `custom[gene]` blobs + `tasks` (volcano render list) + plate/activity lists.
3. **Volcano render pass** (§4) — fills each panel's volcano slot, writes SVGs, accumulates
   `ring_pos`.
4. **Stem trace** — `stem_trace[vk][gene] = [fx,fy,aspect,isHit]` from `custom` + `ring_pos`
   (runs on **both** the fresh-render and the cache path).
5. **Build the figure** — traces in a fixed order (below), `ranges_cfg`, then serialise ~52
   `window.__X__` globals into the deferred `_data.js` and splice in `_INTERFACE_INJECT`.

### Trace-index invariants (load-bearing — the JS depends on this order)

| Index | Trace | Notes |
|---|---|---|
| `0` | grey backdrop (all genes) | `opacity=0`, `visible=True` — anchors the scene autorange (x and y always; z only when the z fit is off or no dot shows). **Never** in `areaTraces`. |
| `1` | area **ring underlay** | larger dot per visible gene in the ring colour, drawn before the fills so the rim = the ring (gl3d caps `marker.line.width`). Repainted by `applyRanges` from the masks. `→ __AREA_RING_TRACE__`. |
| `2..N+1` | one per `disease_area` + a `control` trace | recorded in `area_trace_indices`; **only these are re-sliced by the sliders**. `showlegend` only in D mode. Fills have `marker.line.width=0` (ring comes from the underlay). |
| `N+2` | pin **ring underlay** | pin-overlay rings; repainted by `buildPinTrace`. `→ __PIN_RING_TRACE__`. |
| `N+3` | pin overlay (fill) | empty; driven by search/pins. **Excluded** from `area_trace_indices` so filters never hide a pin. `→ __PIN_TRACE__`. |
| `N+4..N+6` | 3 validation legend proxies | one `[None]` point each (gl3d won't show a legend key for a truly empty trace). The V/D toggle flips `showlegend` between these and the disease traces. `→ __VAL_LEGEND_TRACES__`. |

**Do not reorder these.** Coordinates for the area traces are also emitted as plain arrays in
`__AREA_DATA__` because Plotly stores `gd.data[ti].x` as base64 `{dtype,bdata}`, not JS arrays.

---

## 4. Volcano rendering + cache + stem trace (functions.py:6030+)

Each **experiment/contrast (`uniquecontrast`)** gets ONE small **interactive SVG** base volcano: a
rasterised grey non-significant cloud + vector significant points carrying `<title>` tooltips. The
focal-gene ring + label is **not baked in** — it's drawn client-side, so all the `(gene, experiment)`
cells that share an experiment reuse the same base image.

### One base per experiment + client-drawn ring

The base body depends only on the experiment, not the focal gene, yet each experiment is a focal cell
for many genes. Baking the ring per gene meant ~19 copies of the same (raster-heavy) base on disk —
6.5 GB / 75,780 files on real data, a killer for Dropbox sync. So we store **one base per experiment**
and overlay the ring in the browser:

- **`_volcano_base_svg`** — renders one experiment's base (no ring); returns `(svg, geom)`. Uses a
  **fixed axes rectangle** (`_VOLCANO_AXRECT`) instead of `bbox_inches='tight'`, so the image is
  exactly `size_px` square and a point's image fraction is a closed-form function of its
  `(logfc, nlog10p)`. `geom['xy']` keeps only the **focal genes** (via `focal_genes=`) to bound memory.
- **`_ring_frac(geom, gene)`** — the closed-form `(fx, fy)` (fraction of the square image) for a gene.
- **`_volcano_base_worker`** — module-level base renderer for the loky parallel path (one per
  experiment). The driver writes each base file **keyed by experiment** (`_volcano_base_cache_fname`,
  salt `b1`) and records `positions[vk][gene] = [fx, fy]`, injected into each plate-row as **`pl[9]`**.
- **Client** (`placeRings` / `volEl`): loads the shared base `<object>` and draws a `<circle>` + gene
  label at `pl[9]` on an overlay SVG (`.vringsvg`) — visually identical to the old baked ring, tooltips
  preserved, lazy-loaded. `_apply_ring` / `_volcano_svg_string` (baked overlay) remain for single-shot
  callers (`recompute_volcanoes`, embedded/non-SVG mode).

Result on real data: 75,780 files / 6.5 GB → **~4,056 files / ~350 MB** (~19× fewer). Synthetic
fixture: 2,338 cells → **320 base files**.

### Point colour: `meas.volcano_sig` (since 2026-10-23)

`build_interface` passes `volcano_sig_col='volcano_sig'`. `px.volcano_colour` sets it in `get_iface`: on an
experiment whose REPORT names targets (`target`, the validation exports), only a target with
`adjpval < VOLCANO_TARGET_ADJP` (0.05) colours, at any logfc; every other experiment keeps `significant`
(adjpval < 0.05 and |logfc| >= 1). This is the rule of the reference validation volcano (user decision). The
panel hits still use `significant`, so an off-target hit can show as a grey point in a validation volcano.

### The cache is data-keyed (since 2026-10-23)

`_volcano_base_cache_fname` hashes `'{version}|{vk}|{xlim0}|{xlim1}|{size_px}[|y{ymax}][|d{data}]|{ext}'`.
`data` is `_volcano_data_hash` of the experiment's rows (`genes`, `logfc`, `pvalue`, `significant`; a sum of
row hashes, so the row order does not change it). A data change thus gives a new filename and a new render;
the same data stays a cache hit. Before 2026-10-23 the key had no data, and a rebuild kept old images: the
DG25VDA01WT volcano still showed the p = 0 floor of the old parse after the exact-parse fix. The old files
stay in `volcanoes_px/` (nothing references them). `xlim`/`size_px` must match across runs or filenames
won't align.

### `positions.json` and the base salt `b1`

- Base files are salted **`b1`** (the per-experiment base layout). Old per-`(gene,experiment)` baked
  files (`g2`/`g2v` salts) are a different naming scheme and are simply ignored — delete them.
- **`positions.json`** = `{vk: {gene: [fx, fy]}}`, persisted next to the bases. On a rebuild whose base
  images are already cached (`IFACE_OVERWRITE=true` rebuilds panels but the bases are on disk), it
  supplies each cell's `pl[9]` without re-rendering. A vk re-renders only if its base image **or** its
  positions are missing.

### Shared y-max per validation stem

So a stem's volcanoes are visually comparable, all volcanoes in one stem — a compound's WT/MLN/KO/BIND
conditions **plus its attached primary-screen volcano** — render on **one shared y-axis max** = the
stem's tallest `-log10 p`. `_stem_shared_ymax(compounds_df, vsrc, suffixes)` computes `{vk: ymax}` for
only the volcanoes that get scaled **up** (the tallest keeps auto-scale, so its cache stays valid and it
is not re-rendered). The override threads through `_volcano_base_worker` → `_volcano_base_svg(ymax_override=)`
(never below the data's own max), and salts the base cache filename (`_volcano_base_cache_fname(…, ymax=)`)
so **only the rescaled stem volcanoes get a new name + re-render** — standalone volcanoes are untouched.
Because `geom['ymax']` drives the client ring fractions too, points, axis, and rings stay consistent.
Server-side by necessity: the scale is baked into the external base SVG (points + ticks) and the ring
fractions, so a client-only rescale can't touch it without desyncing. Tested by `TestStemSharedYmax`.

### Cross-plate hover trace

`stem_trace` (`{vk: {gene: [fx, fy, 1.0, isHit]}}`) is built straight from `custom`'s `pl[9]` (the
same ring positions) for every row that carries a contrast id (`pl[7]`) — the **validation** rows
**and** the **primary-screen** rows (`pl[10]==1`). It works on both the fresh-render and the
panels-cache path (`pl[9]` is persisted in `panels.json`) with no dependency on any on-disk position
file. Injected as **`__STEM_TRACE__`**; the client draws the trace polyline from those fractions +
the `<object>` rect, so it works over `file://` and http **without** reading the SVG's
`contentDocument` (which `file://` blocks). See [`wiki/wiki.md`](../wiki/wiki.md) for the full trace UX.

### Primary-screen cell in the stem

`buildVolcanoHtml` groups validation rows by stem and **prepends the compound's primary-screen
volcano** (`isPrimaryPlate`, `pl[10]==1`) as the stem's left-most `.vcell` (labelled *"primary
screen"*, styled `.vprimary`). Because that cell carries `data-vk` (`pl[7]`) it joins the same
`traceGene` polyline, so hovering the gene links `primary → WT → MLN → KO`. `visPlates` makes the
primary cell visible **whenever its validation stem is** (bypassing its own dated-plate tick); if no
stem is visible it falls back to a normal stacked volcano.

### Volcano gene search files (`gpos/`, 2026-11-04)

The search draws ANY measured gene on a volcano, but the base image holds the not-significant points as one
raster. So the build writes the position of every gene in every volcano image of the page:

- **`_volcano_gene_positions(vsrc, image_vk, genes)`** — the rows and scale of `_volcano_base_svg` (rows with
  a missing gene / logfc / p / colour value dropped, mean logfc and min p per gene, y-max = max(1, 1.05 × top
  -log10 p) or the stem override). Returns uint8 axes fractions × 254 per (image, gene); 255 = not measured.
  `TestVolcanoGeneSearch` checks them against `_ring_frac` on rendered images (within one quantum).
- **`_write_volcano_gene_files`** — one file per image, `volcanoes_px/gpos/<image hash>.<index id>.js`:
  `__vposAdd(image name, y-max, base64 of [gene, 2])`. Only images without a file are computed, so a build
  after a data change writes files for the new images only. `gpos/genes.json` (build-only, not published:
  `PUBLISH_EXCLUDE` `volcanoes_px/*.json`) is the gene index `{id, genes}`: genes are only added at its end,
  so old files stay valid (a gene past a file's length is not measured there); a new index gets a new id.
- **The image → vk map.** A plain plate-row has no vk (`pl[7]` is empty), so the render pass records
  `image_vk` and the step saves `volcanoes_px/image_vk.json`. A build that loads the panels from the cache
  reads that file, or names the images again with `_volcano_image_vk` (data hash + stem y-max).
- `prune_volcanoes.py` also deletes the gpos files that the page does not use (other images, other id).

---

## 5. The client (`_INTERFACE_INJECT`, functions.py:1263-3513)

One `<style>…</style><div>…</div><script>…</script>` blob appended before `</body>`. All logic runs
in a single `DOMContentLoaded` handler that reads the injected globals and paints DOM — it never
fetches and never rebuilds the Plotly figure.

### `applyRanges` is the hub

`recolor3d = applyRanges` — **every** filter / colour / pin / session change funnels through it. It
recomputes a per-point boolean mask, mutates `gd.data[ti].x/y/z/text/customdata/marker` in place,
calls `Plotly.redraw(gd)` (not `restyle` — unreliable on gl3d), then refreshes labels, the pin
overlay, and the count.

```
mask(gene) = soloPins ? isPinned(gene)
           : inSliderRange(x,y)  # SAR + association only; z (MS) is NOT tested on the gene's max
             AND geneHasVisibleCompound   # honours plate + activity + MS-slider ticks per experiment
             AND depAllowed AND confAllowed AND lofAllowed AND valAllowed
             AND (COLOR_MODE≠'V' OR valCatShown[category])   AND not hidden
```

**MS (z) slider filters per compound experiment; the dot positions are fixed.** The dot's z is the gene's
score from `px.gene_ms_score` (2026-10-26) and never moves. The z-slider window (`msLo/msHi`, set in
`applyRanges`) filters each compound experiment by its OWN MS score, carried in each panel plate-row at
**index 8** (`pl[8]`). `msOk(pl)` gates every real plate-row inside `visPlates` + `geneHasVisibleCompound`,
and a tested-target row (`pl[11]`) opens its stem only when it passes `msOk`. A row with **no** score passes
ONLY when the MS filter is fully open. Out-of-range experiments prune from the compound panel / hover /
export like the Plate/Activity ticks, and a gene's dot drops when no in-range experiment remains.
**The per-experiment score (2026-10-26):** a primary or April-May experiment keeps its own `mscore` value
(FBX wins on a shared contrast); a validation target's hits and tested-target rows on its own validation
plates carry its validation score (`px.validation_experiment_scores`); stem completions have none. Because the
z rule differs from the max of the experiments (an FBX score wins over a higher April-May score; a target sits
at its validation score), a dot can show while its z is outside the window. *(A gene-only test of z was
in the code for a few hours on 2026-10-26; the user asked for the per-experiment filter back.)*

**The z axis fits the genes that show (user request 2026-10-26).** `fitZ()` sets `scene.zaxis.range` to
`[R.z.min − pad·span, top + pad·span]`: `top` is the highest dot that shows (area traces that are not
`legendonly`, plus the shown pins), `span = top − R.z.min`, and `pad = R.zFitPad` (config `Z_FIT_PAD`). It
changes `gd.layout` only. `applyRanges` calls it before its `Plotly.redraw`, `redrawPins` calls it through
`fitZHook`, and the `plotly_restyle` handler (a D-mode legend toggle) redraws only when the range changed.
When no dot shows, or `zFitPad` is null (also for a log z axis), the axis uses `autorange` over the
backdrop (all genes). The z values do not change, but the plot stretches when the top changes.

Range sliders snap to a **"nice" step** (`_nice_step`: 1/2/5·10ⁿ, ~100–250 divisions) with the grid ends
rounded to step multiples, so round handle values land **exactly** — MS step = 1 (so "10" filters at
10.0, not ~9.4), association/SAR step = 0.005 (so 0.6 is exact). Set in `_axis_cfg` (`__RANGES__`).

### Volcano gene search + PNG download (2026-11-04)

- **Search bar** `#ifx-vsearch` (under the ligand row) shows while a ligand is click-pinned
  (`syncVolSearch` after each `volPinIdx` change). `vsRender` autocompletes over `__VPOS__.genes`
  (prefix matches first); `pinVolGene` adds to `volPins`, which stays across ligands and genes.
- **Positions load lazily**: `volPinMarks(image)` asks `loadVpos`, which adds a `<script>` for
  `gpos/<hash>.<id>.js` (works on `file://`, unlike `fetch`); `window.__vposAdd` decodes it and calls
  `placeRings` again.
- **`placeRings`** draws, on each `.vwrap` overlay, the focal ring (`pl[9]`), then each pinned gene as a hit:
  a dot in the colour of a significant point (`#ff0051` logfc < 0, `#008bfb` > 0) + its name (the focal gene
  keeps only the ring's label), a `.vpin-hit` circle with a `<title>` (≈ logfc, ≈ p from the quantised
  position and the image's y-max), and "not measured: …" for genes the image lacks.
- **Download** `.vdl` (top right of each `.vwrap`): `saveVolcanoPng` draws the title (`volTitle`: the stem
  label + the cell label), the base image, the ring and the pins on a 1080 px canvas, then `saveBlob`.
  On `file://` the canvas is tainted, so it opens the image instead. Each ubiquitinomics plot (`.uwrap`) has the
  same icon (`VDL_ICON`, 2026-12-09): title line 2 starts with `Ubiquitinomics · `, and the canvas gets the sites
  of `ubiMarks`, which `placeUbi` also uses (the row's gene in red, then the pinned genes; "no site: …").
- The document key handler ignores keys typed in an `<input>` (no paging while typing in a search box), and all
  keys while the Compound tab shows.
- **Shared volcano code (2026-11-12).** `volcanoHtml(t, vps, gene, cmp)` builds the stems and the stacked
  plates; the Explorer passes `visPlates(t)` (through `buildVolcanoHtml`), the Compound tab all of `t[3]`.
  Each `.vwrap` carries its focal gene (`data-g`), which `placeRings` and the PNG use for the ring label.
  `placeRings` and `refreshStems` work on every `.vwrap` / `.vstem` in the page; a hidden one has no size,
  so it is skipped. `wireVolcanoes(root)` starts the hover trace and the rings of new volcanoes.
  `wireVolSearch(bar)` wires one search bar (its own input and list); all bars share `volPins`, and
  `renderVolChips` fills every `.vs-chips`. The CSS selectors are `:is(#hover-img, #cmp-view) …`, which keeps
  the specificity of `#hover-img …`.

### Tabs and the Compound tab (2026-11-12)

- **Tab bar** `#ifx-tabs` (height `--tabh`, 32 px): "Explorer" and "Compound"; the DEV tag sits at its
  right. The fixed Explorer parts (plot, filter panel, compound panel, size legend, pin toggle) start
  `--tabh` lower (`TABH` in JS for the two fallback positions). `showTab(name)` sets `body.tab-cmp`; the
  Compound view `#cmp-view` (z-index 10002) then covers the Explorer, which keeps its state and its WebGL
  scene. `#Tab=Compound` in the hash (alone or with the other keys) opens the tab at load and on `hashchange`.
- **Rows** (`ctBuild`, once, on the first open; about 1 s and 80 MB on the full data). First the tested targets
  of `__COMPOUND_TABLE__ = {cols, rows: [[mbid, gene, compound]], page}`, then every significant pair of the panel
  data: for each entry of `GENE_COMPOUNDS[gene]`, its plate rows grouped by batch key `pl[5] || t[0]` (the compound
  id where the data has no batch id); a batch with a hit row (`!pl[6]`, significant down) gives a row. A tested
  target takes its entry the same way. Per row, bit masks: `st` = the status columns (`Primary` = any row on a
  non-validation plate, any batch; the first version used only the attached primary `pl[10]`; each other column =
  a validation plate with that suffix and the same batch key); `aP` / `aV` = the activity levels of the batch's
  hit rows on primary / validation plates (`ctLevelBit`: the `__ACTIVITIES__` order, then any other level;
  `CT_NOLVL`, bit 30, for a hit with no level). `aV` also takes the levels of the batch's tested-target rows
  (`pl[11]` on a validation plate); a tested target with neither gets `aV = CT_NOLVL`. A ride-along row (`pl[6]`,
  the stem completion or the attached primary) sets only `st`, as in the Explorer's `visPlates`. Thus a tick
  always has its volcano in the open row. A suffix that is not in `__VALIDATION_SUFFIXES__` never
  matches, so it shows a red cross. Default order (`ctOrderDef`): the tested targets in their build order, then
  the other rows by `mbid|gene` (code-unit order, fast). `ctThumb[compound]` = the first image key `t[1]`.
- **"-" rows** (2026-12-09, user request "a hyphen (-) under the gene column"): `plot_3d_interface(silent_df=)`
  adds `custom['-']`, one panel entry per batch of `silent_df`, with one plate row per experiment: `pl[1] = ''`
  (no logfc), `pl[3] = 'Silent'`, `pl[6] = 0`, `pl[9] = null` (no ring), `pl[10] = pl[11] = 0`. The volcano pass,
  `image_vk`, the `gpos/` files and `panels.json` take these entries as any other. The page data writes them to
  `__SILENT__`, not to `__GENE_COMPOUNDS__`, so the Explorer does not change. `ctBuild` reads
  `GC = Object.assign({"-": __SILENT__}, GENE_COMPOUNDS)`, so each batch gives one row with gene "-" (Primary ✓
  from a primary-plate experiment), and only the Silent box shows it (config `ACTIVITY_DEFAULTS` leaves it
  unticked at load). The labels skip an empty logfc; `ctTextOrder` puts "-" with the empty cells, last; an open "-"
  row with ubiquitinomics plots shows no row gene in the legend or the overlay (`ubiMarks`). Config
  `COMPOUND_SILENT_ROWS: false` gives `silent_df=None`, so the page has no "-" row.
- **Report columns** (2026-12-01, user decision): `__COMPOUND_TABLE__ = {cols, rep, rows: [[mbid, gene, compound,
  codes, next_step, comment]], page}`. `rep[j]` = the place of column j in `codes`, or -1 for a plate column; a
  `cols` name is a report column when its lower case is in `fn.REPORT_STATUS_COLUMNS` (wt, ko_1, ko_2, bind_1,
  bind_2, ubi, shared). `codes` holds one character per report column: `Y` (YES), `P` (IN PROGRESS), `N` (NO),
  `-` (none). The build makes them in `tested_target_pairs`: the report rows of a (batch, gene) join, Y if a row
  says YES, else P (the value without its non-letters, upper case = INPROGRESS), else N; the texts join their
  different values with ` | `. `combine_datasets` keeps these columns in `_cols`; `get_iface` merges them
  (`rep_st`) into the validation report rows before `tested_target_pairs`. A report column is never a plate
  suffix (`suf`). `ctCell` draws ✓ / ✗ / `CT_WAIT` (a yellow SVG hourglass) / empty; a significant pair has
  `rv = ""`, so its report cells are empty. `ctRank` sorts a status column in four groups (tick, hourglass, cross,
  empty); `nx` / `cm` (Next step, Comment) sort as text through `ctTextOrder`, with the empty cells last.
- **Filter area** (2026-11-12): the Plates boxes `#cmp-prim` / `#cmp-val` (they replace the Rows boxes
  "tested targets" / "significant pairs", user decision 2026-11-12) and the Activity boxes `#cmp-acts` (start as
  `__ACTIVITY_DEFAULTS__`; the last box, "no level", is `ctTicked[""]` and starts as `__ACTIVITY_NO_LEVEL__`, user
  request 2026-12-09) with "all" / "none" (they set every key of `ctTicked`): `ctVisible` keeps a row when
  `(aP & mP) || (aV & mv)`, where `mP` / `mV` = `tick` (the `ctLevelBit` of each ticked key, so `CT_NOLVL` only when
  "no level" is ticked) when its Plates box is ticked, else 0, and `mv` = `mV` only
  when `r.vt` (a ✓ in a status column other than Primary: `ctRank(r, j) === 0`; set in `ctBuild`) or the row is a
  "-" row (2026-12-09), else 0
  (user request 2026-12-09: the validation box keeps only the rows with a validation ✓; the primary box still
  adds its rows; `ctPlateHit` and the pinned-plate test `r.pv` get `mv` too), and when the
  devalidated box `#cmp-dv` is ticked or `r.dv` is 0 (`r.dv` = the compound is in `cmpDevalidatedSet`, the
  Explorer set from `__DEVALIDATED_COMPOUNDS__`; user request 2026-11-12). `#cmp-dv` starts as the Explorer
  "No" box (`__CMP_VALIDATION_DEFAULTS__`, null = ticked); the `.cmp-dv` elements hide when the set is empty.
  The Explorer keeps a compound that is also in the validated list; the tab does not (no such compound in the
  2026-11-12 build). The Targets toggle `#cmp-hot` (user request 2026-11-12) adds `!ctHotOn || r.hot`: `r.hot` = the
  gene is in `ctHotSet` (from `__HOT_TARGETS__`); "all" (`data-hot="0"`, the start) sets `ctHotOn` false, "🔥"
  (`data-hot="1"`) true, and a click on the border flips it (as the Explorer `.disp-toggle`). The `.cmp-hot`
  elements hide when the set is empty. The toggle and the `|` dividers (`.disp-sep`) use the Explorer Display CSS,
  which the `#cmp-view` selectors share. The search
  `#cmp-search` (150 ms debounce; every word, split on space, comma or `;`, must be in `mbid + " " + gene`). The
  count shows the rows that pass and the rows that the filters hide.
- **Sort**: a text column (`mbid`, `gene`) uses `ctTextOrder(k)`: natural order (digit runs padded to 10) with
  the other text column second, computed once per column (about 0.5 s on the full data) and cached; a second
  click walks it backwards. A status column partitions the passing rows (ticks first, a second click: last),
  so the order stays inside each part.
- **Pages** of `__COMPOUND_TABLE__.page` rows (config `COMPOUND_TABLE_PAGE_SIZE`, default 100). `ctRender()`
  computes the passing rows (`ctVisible`, cached in `ctLast`) and goes to page 1; `ctRender(true)` (◀ ▶) only
  changes the page. **Open** (the `.fp-caret` arrow): `ctToggle` adds a `tr.cmp-detail` with a search bar and
  the volcanoes of the compound for the gene on the ticked plate kinds (`ctDetailHtml`: `volcanoHtml` with the
  rows of `t[3]`: a validation plate when "validation" is ticked, any other plate when "primary" or "validation"
  is ticked; user request 2026-12-09, so "validation" alone has the primary-screen lead cell, as in the
  Explorer). A stacked (non-stem) label marks a ride-along row "not significant". `ctOpen` keeps
  the open rows across pages, searches, sorts and box changes (a render draws them again).
- **Structure popup** `#cmp-img`: a `mouseover` on `td.cmp-mb` shows `ctImgHtml(r.cmp)` (`ctThumb`; path mode
  `__THUMB_DIR__/<key>.png`, else base64; "(no structure)" without an image) right of the cell, kept inside
  the window, at most 320 x 240 px. A `mouseout`, a scroll of `#cmp-scroll` and a render hide it.
- **From the Explorer**: on `showTab("compound")`, a compound that is click-pinned (`volPinIdx`) sets the
  search to its id and the pinned gene, and opens their rows, once per (compound, gene) (`ctCarry`). The boxes
  do not change, so a row that they hide shows in the "hidden" count.
- The Comment column is empty until its database table exists; the "in process" status will also come
  from the database (user decision 2026-11-12).

### Feature blocks (all piggyback on `applyRanges`)

- **Filters** — Plates (date-nested + a validation-stem sub-block), Activity, Controls/Contaminants,
  DepMap / Confidence / LoF / Target-validation / Compound-validation. Each ticklist calls
  `recolor3d` on change.
- **Range sliders** — 3 dual-handle sliders with click-to-edit readouts.
- **Colour V/D toggle** — V = FBXO31 validation (light fill + dark ring via `valFillOf`/`valRingOf`),
  D = disease-area colours. The toggle flips `showlegend` between the disease traces and the 3
  proxy legend traces; in V, `plotly_legendclick`/`doubleclick` on a proxy key is intercepted
  (returns `false`) to toggle/isolate `valCatShown` categories. `syncValLegendFromTicks()` then binds
  each V-mode legend key to its **Target-validation tickbox** — unticking "FBXO31 independent" (or
  "dependent") sets that proxy's `showlegend=false` so the key disappears; re-ticking restores it
  (`rest`/"other" has no box, always shown). Runs on tick change, V/D switch, session load, and init.
- **Labels eye toggle** — `#label-toggle` (open/closed-eye SVG) flips `hideOtherLabels`; when on,
  `refreshLabels()` keeps only FBXO31-dependent (and pinned) gene labels — every "other"/independent
  label is skipped. No re-layout of data, just a `scene.annotations` rebuild. Config `LABELS_ON` sets the
  state on load (see the config list below).
- **Pin search: paste a list** (2026-11-25, user request) — a `paste` listener on `#gene-search`. A pasted text
  with a character outside `[\w.-]` is a list: the page splits it on those characters and matches each name with
  `exactMatch` (genes, then compounds; exact, any case), as Enter does. It pushes the new names into `pinnedGenes`
  / `pinnedCompounds`, then calls `redrawPins()` and `renderBox()` one time (one `Plotly.redraw`, also for 200
  names). The note "N of M pinned · not found: …" goes into `#gene-ac` as an `.ac-empty` line, set with
  `textContent` because the text comes from the clipboard. One name keeps the normal paste and the autocomplete.
  The session file and the Link keep the pins as before. The Hide box has no list paste.
- **PNG button** (2026-11-25, user request) — `#plot-dl`, a `<button>` with the volcano download icon at the end
  of the Display row. A click opens `showSaveFilePicker` at once, because the browser permits the dialog only
  during the click, and the export takes 3 to 4 s on the real data. Then `plotPng()` calls `Plotly.toImage` on a
  figure object: shallow copies of `gd.data`, a JSON copy of `gd.layout` and `config.plotGlPixelRatio = k`, at the
  `gd._fullLayout` size (1500 x 900) and `scale` k, where `k = PNG_DPI / 96` (3.125 at the default 300 dpi). Thus
  the gl3d scene, the `scene.annotations` labels and the legend come out sharp and as shown (camera, filters, V/D
  colours). `drawKey` draws the HTML size key
  (`#size-legend`) from its computed styles and from the rects of its dots and texts. It puts the key above the
  gene legend, as `positionSizeLegend` does, but without the clamp to the window. `trimWhite` cuts the image to
  its non-white pixels (a channel < 245) plus 16 px. `tagDpi` puts a `pHYs` chunk (`PNG_DPI`, in pixels per
  metre) just after the IHDR chunk, so an image program reads 300 dpi and the screen size. A closed dialog makes
  no image. With no dialog (Firefox, Safari) or after another dialog error, `saveBlob` downloads the file.
  `.busy` blocks a second click. The save flow is `savePngHook(only, el)`, shared with the modebar camera. Why a
  button: the layout keeps its explicit size (`plot_3d_interface(width=1500, height=900)`), so `Plots.resize`
  does nothing, and the Plotly modebar sat at the right edge of the 1500 px figure (off screen in a 1920 px
  window; now docked, see the next item).
- **Modebar dock** (2026-11-25, user request) — `positionModebar()` puts the Plotly `.modebar` 6 px above the size
  key (`#size-legend`; else above the gene legend), with the same left edge. It moves the modebar left when the
  modebar would pass the right edge of the window (12 px margin), because the modebar (about 224 px) is wider
  than the key. `positionSizeLegend()` calls it at its end, so the dock follows the key on load, on `resize` and
  on each `plotly_afterplot`. The key is a fixed page element above the plot, so a Plotly tip under a button
  would go behind it. A CSS rule therefore opens the tips of the modebar buttons upward (`bottom: 110%`, arrow
  down). The tip then ends at the bottom of the tab bar (32 px).
- **Modebar camera: the plot only** (2026-11-25, user request) — Plotly's `toImage` camera saved the whole
  1500 x 900 figure (the legend and the empty space) at 96 dpi. Before the display block, the page sets
  `gd._context.modeBarButtons` to Plotly's gl3d default groups with a custom first button (`plotOnly`, the camera
  icon, tip "Save the plot only as a PNG (300 dpi)"). The first relayout (`setMode`/`fitBox` at load) builds the
  modebar again with it. A click calls `savePngHook(true, button)`: `plotPng(true)` sets `showlegend: false`, fixes
  `margin` to the on-screen `_fullLayout._size` (`autoexpand: false`, so the scene keeps its size) and skips the
  size key. The plot region is pixel-equal to the PNG button image (checked headless, 2D and 3D). File name
  `Px_explorer_<2D|3D>_plot_<YYYYMMDD>_<HHMM>.png`. Plotly 3 shows `hoverClosest3d` only on request, so the list
  leaves it out.
- **Leader-line label declutter (2D + labels-off)** — with the labels toggle off in the 2D view,
  `declutterLabels()` spreads the (few) dependent labels so they don't overlap and draws a short arrow
  from each moved label back to its dot. It measures the *rendered* label boxes (gl3d annotations are
  real DOM `text.annotation-text`, and gl3d honours `ax`/`ay` + `showarrow`), then greedily walks them
  top-to-bottom pushing any label that would overlap an already-placed one (same x column) below it,
  and relayouts with `showarrow` + a pixel `ay` offset. Runs a frame after the paint (needs the boxes)
  and re-runs on 2D pan (camera event). 2D-only — 3D reprojects every rotation, so it's left off there.
- **FBXO31-dependent-on-top (2D)** — in the 2D orthographic view the camera looks straight down the
  x (SAR) axis, so x sets only a point's *depth*, not its screen position. `applyRanges` pushes the
  plotted x of dependent genes to just past `R.x.max` (`_depthX`), bringing their full circles in
  front of every other dot. Bumps the plotted copy only (`fx` + ring underlay); `o.x`/mask/hover/labels
  keep the real x. 3D shows the SAR axis, so no bump there (`setMode` re-runs `recolor3d` to apply/drop it).
- **Pins / hide / solo** — a pin overlay trace no filter touches; double-click the master toggle for
  "only pinned" (solo) view.
- **Session save/load** (`.iface`) and **shareable URL hash** — a hash is just a partial session
  replayed through the same `apply()`.

### Cross-block "hooks"

The template is split across many IIFEs. They communicate through no-op function vars declared
up-front (`recolor3d`, `setColorModeHook`, `setMode2DHook`, `buildPinTraceHook`,
`applySessionHook`, `syncPlateUIHook`, `fitZHook`, …) that each IIFE assigns later. **IIFE order is
load-bearing** — e.g. the colour block calls `recolor3d`, which the range block assigns.

---

## 6. The JS ↔ Python contract

Python serialises state into ~52 `window.__X__` globals in the deferred `_data.js`; the template
reads them. Every active global is both set and read (no orphans). Heavy per-gene data lives in
`__GENE_COMPOUNDS__`, keyed by gene name — each trace's `customdata` is just that name.

### Core in-memory shapes

- **`custom[gene]`** → `__GENE_COMPOUNDS__`. A list of entries; entry 0 is
  `['__META__','',meta_str,'','','']`; each compound entry is 6-slot:
  `[compound_id, thumb_token, best_logfc, entry[3], meta_html, sublabel]`.
- **`entry[3]`** — either a list of **plate_rows** (plate-aware) or a scalar volcano token.
- **plate_row (8 slots)** — the join between panels, volcanoes, and the trace:

  | idx | field | notes |
  |---|---|---|
  | 0 | plate | |
  | 1 | logfc str | |
  | 2 | volcano token | filename (path/svg) or base64/data-URI (b64); `''` until the render pass fills it |
  | 3 | activity level | e.g. `'Single (1)'` |
  | 4 | n_genes str | |
  | 5 | molecule_batch_id | export / volcano-label id |
  | **6** | **is_completion** 0/1 | ride-along non-significant validation-stem row; bypasses the activity filter; **excluded** from counts/export/gene-active test |
  | **7** | **vk** (contrast id) | set **only** on validation-suffix plates; used as `.vcell data-vk` and the `__STEM_TRACE__` key |
  | 8 | ms_score | per-compound MS score for the MS slider; a validation target's own validation rows carry its validation score; `null` on completion rows |
  | 9 | [fx, fy] | focal-gene ring position on the shared base volcano |
  | 10 | is_primary 0/1 | primary-screen row: the leading cell of its stem |
  | **11** | **is_target** 0/1 | validation-target row: on a ticked plate it opens its stem like a hit (so a negative result shows), and it keeps its gene in the 3D view; still shown as "not significant" |

- **`area_data[]`** → `__AREA_DATA__`. One `{x,y,z,gene,hover,color}` per colour trace, index-aligned
  with `ranges_cfg.areaTraces`.
- **`ranges_cfg`** → `__RANGES__`. `{x/y/z:{min,max,step,lo,hi,label}, areaTraces:[…], labelMax}`.
  `null` when `range_sliders=False` — the whole slider/count/export/pin machinery is gated on
  `if (R && Plotly)`.
- **`stem_trace`** → `__STEM_TRACE__`. `{vk: {gene: [fx,fy,aspect,isHit]}}`.
- **`gene_size`** → `__GENE_SIZE__`. `{gene: px}` — a **static** dot size: how many DISTINCT
  compounds the gene is a significant (non-`is_completion`) hit in, across ALL plates/activities,
  bucketed by `size_buckets` (`__SIZE_BUCKETS__`, default `[6,8,10,12,15,20]` for counts 1,2,3,4,5,>5).
  Applied per-point via `sizeOf` in both `applyRanges` (`marker.size = ft.map(sizeOf)`) and
  `buildPinTrace`, in **both** colour modes; a matching **size key** (`#size-legend`) is docked above
  the top-right gene legend (`positionSizeLegend`, which nudges `legend.y=0.88` — set in `update_layout`
  and re-applied by `fitBox` — to make room). It is a fixed gene property — the filters change which
  dots *show*, never their size. (The old bottom-left `#axis-legend` + its `__AXIS_LABELS__`/`__AXIS_HELP__`
  globals were removed 2026-07-21; axis meanings live on the range-panel slider labels.) The **SAR (x) axis
  title is shown in 3D only** as a *scene* annotation appended by `refreshLabels` at the bottom x-edge
  (data coords → rides the cube). gl3d always draws that axis on the MS floor and the viewer-facing
  association edge, so the label sits at `z=z_min`, `y=(eye.y·eye.z>0)?y_max:y_min` (calibrated against
  the rendered x-ticks at default/side/below cameras — a single per-axis sign rule fails because gl3d's
  edge choice is coupled across the whole camera). A camera-guarded `plotly_relayout` listener re-runs
  `refreshLabels` on rotate, and `setMode` re-runs it on the 2D/3D toggle. Guarded to 3D (2D looks down that axis).
- **Ring underlay** → `__AREA_RING_TRACE__` / `__PIN_RING_TRACE__` / `__RING_PX__`. gl3d caps outline
  width, so each dot's ring is a larger dot (size `= fill + 2*RING_PX`, ring colour) drawn in a
  dedicated trace *under* the fills. `applyRanges` repaints the area underlay from the masks
  (per-point colour `valRingOf` in V / `#333` in D); `buildPinTrace` repaints the pin underlay. `RING_PX`
  comes from `plot_3d_interface(ring_px=)` ← config `GENE_RING_PX`.

### Session `.iface` / URL-hash keys

`.iface` = `{version, showPins, soloPins, pinnedGenes, pinnedCompounds, hiddenGenes,
hiddenCompounds, filters:{…}, ranges:{x/y/z:[lo,hi]}, mode2d, colorMode, camera}`.
Hash keys: `p=` (exact plate view), `pg`/`pc` (pinned), `hg`/`hc` (hidden), `sp=0` (pins hidden),
`so=1` (solo), `cm=D` (disease colour), `labels=false|true` (Labels eye shut/open; `off`/`0`/`no` also
shut; applied through `setLabelsHook`). Keys ignore case, and `Plate=` / `Plates=` = `p=` (2026-10-12).
The Link button writes `labels=` only when the eye differs from the config default (`LABELS_ON`).
A `p=` entry follows the `SHOW_PLATE` rule (`linkPlates`): `YYYYMMDD` or `YYYY-MM-DD` = the date block
(its non-validation plates); `validationYYYYMMDD` (also with a space, `-` or `_`) = the validation
stems whose earliest plate date it is; `validation` = all validation plates (2026-11-04); any other entry
= a plate name. If no entry matches,
the default plates stay and `#sess-note` names the misses. A key that the hash does not name keeps its
state (pins stay when only `Plate=` changes). A `hashchange` listener applies a new hash in an open
tab; the Link button writes the hash with `history.replaceState`, so it does not re-apply.
`tab=compound` (2026-11-12) opens the Compound tab (`tabFromHash`, outside `parseHash`; the Link button does
not write it).
`other=false|true` (2026-10-27; `off`/`0`/`no` also hide) sets `valCatShown.rest` through `setOtherHook`
(range block): the V-mode "other" genes hide or show, and the "other" legend key dims, as on a legend
click. It acts in V mode only (the mask skips `valCatShown` in D). The Link button writes `other=false`
while `valCatShown.rest` is false. The `.iface` session does not save `valCatShown`.

---

## 7. Invariants & gotchas (read before editing)

- **The base-volcano cache is data-keyed** (`_volcano_data_hash` in the filename, 2026-10-23): a data
  change renders again by itself (§4). `xlim`/`size_px` must match everywhere.
- **`'v2'` salt** couples the render pass and the `stem_trace` lookup — bump both or neither.
- **Trace order** (backdrop → colour/control → pin → 3 val-legend) must not change; the JS uses
  fixed indices (`__PIN_TRACE__`, `__VAL_LEGEND_TRACES__`, `areaTraces`).
- **Never read `gd.data[ti].x`** — coords are base64; read `__AREA_DATA__` instead.
- **`ranges_cfg=None` (no sliders)** silently removes sliders/count/export/pins (all gated on `if (R && Plotly)`).
- **`IFACE_OVERWRITE` couples with the caches** — `True` rebuilds the inputs *and* the referenced
  thumbnail/volcano files; loading `panels.json` while those files are missing yields broken
  thumbnails/volcanoes with no error. The **stem trace builds on both paths** (from `custom` +
  `ring_pos.json`), so `IFACE_OVERWRITE=false` keeps the gene linking.
- **`_data.js` is a deferred `<script src>`** (not `fetch`) on purpose: `fetch()` of a local file is
  CORS-blocked under `file://`; `defer` keeps first paint fast while guaranteeing globals are set
  before `DOMContentLoaded`.
- **gl3d caps `marker.line.width`** — a thick outline is impossible on scatter3d (verified: width
  3.5 vs 8 render identically). Dot **rings are drawn as a larger underlay dot** (fill + `2*RING_PX`,
  ring colour) beneath each fill, in a dedicated ring-underlay trace rendered *before* the fills.
  No z-fighting (fill and underlay share the exact coordinate → trace order breaks the depth tie).
  Fills therefore set `marker.line.width=0`; only the SVG legend swatches still use `marker.line`.
- **Browsers cache `_data.js` by filename** — after a rebuild, hard-refresh (`Ctrl+Shift+R`) or the
  page may serve a stale sidecar.

---

## 8. Colours & config

- `config.yaml`: `ACTIVE_C` (pharma dot), `BMS_C` (BMS dot), `VALIDATION_PLATE_SUFFIXES`
  (`[WT, MLN, KO]`), `GENE_SIZE_BUCKETS` (6 dot px for #significant-compounds = 1,2,3,4,5,>5),
  `GENE_RING_PX` (ring rim thickness in px; underlay dot = fill + 2×this).
- **`SHOW_PLATE` / `--show_plate`** — which blocks of the Plates filter open default-ticked.
  Config `SHOW_PLATE: [20260812, validation 20261006]`, or CLI `--show_plate "20260812, validation 20261006"`
  (overrides the config). A date (`YYYYMMDD`) ticks the plates of that date block. `validation` ticks all
  validation plates. `validation YYYYMMDD` ticks the stems whose earliest plate date it is. The filter shows all
  validation stems in ONE "validation" block with no dates, in plate-number order (`validationGroups`,
  `localeCompare` numeric; 2026-11-04, before: one block per date). A date entry never ticks a validation
  plate. Empty/absent → the single **latest** date only.
  `build_interface` resolves it via `resolve_plate_defaults(plate2date, SHOW_PLATE, VALIDATION_PLATE_SUFFIXES,
  plates)` (normalises YYYYMMDD → the `YYYY-MM-DD` form `plate2date` stores) and passes the result as
  `plot_3d_interface(plate_defaults=)`. The JS ticks a plate when `plate_defaults` lists it. With no list, all
  plates except the validation plates start ticked. `plates` (the panel plates, 2026-12-09) adds the plates with
  no date (`PX_KEEP_UNDATED`): a date entry never ticks them, and a validation plate with no date ticks with its
  stem (`validation`, or `validation YYYYMMDD` when another plate of the stem has that first date), as `linkPlates`.
  The Plates filter shows a primary plate with no date in a "(no date)" block at the end (`buildPlateGroup`).
- **`VALIDATED_TARGET_FILE`** — optional path to a comma/whitespace-delimited gene list (e.g.
  `data/validated.txt`) that **replaces** the CDD-derived validated (FBXO31-dependent) targets at the
  end of `get_de_validated` (genes upper-cased + deduped). Empty/absent keeps the CDD list. Drives the
  V-mode "dependent" colouring, the Target-validation filter, and the dependent-on-top / labels rules.
- **`FBXO31_INDEPENDENT_TICKED`** — default tick state of the target-validation filter's "FBXO31
  independent" box. `false` opens the interface with only "FBXO31 dependent" ticked (independent genes
  hidden on load, still toggle-able via the box/legend); `true`/absent ticks both. `build_interface`
  passes it through as `plot_3d_interface(validation_defaults=None or ['FBXO31 dependent'])`. Target
  filter only — the compound-validation filter is unaffected.
- **`ACTIVITY_DEFAULTS`, `DEPMAP_DEFAULTS`, `CONF_DEFAULTS`, `LOF_DEFAULTS`** — the boxes that start ticked in the
  Activity filter (compound filters) and in the DepMap dependency, Confidence and LoF benefit filters (target
  filters). Give a list of box names, e.g. `[Single, Low]` or `[Selective, Non-essential]`. In a target filter, a
  name matches a box that is equal to it or starts with it. In Activity, a name matches a box that contains it
  (`Single` → `Single (1)`). Case is ignored. An empty list ticks all boxes. When a key is absent,
  the build uses the earlier fixed values: `[Single, Low]`, `[Selective, Non-essential]`, `[High, Med]`, `[Yes]`.
- **`ACTIVITY_NO_LEVEL`** (2026-12-09) — the state of the Compound tab "no level" Activity box when the page opens
  (a hit that has no activity in its report, or a tested target that has no experiment in the page). `true`/absent
  ticks it, so these rows show. `false` unticks it, so the page hides these rows until you tick it. `build_interface`
  passes it as `plot_3d_interface(activity_no_level=)`, which injects `__ACTIVITY_NO_LEVEL__`.
- **`COMPOUND_SILENT_ROWS`** (2026-12-09) — `true`/absent: the Compound tab has a "-" row for each batch with no
  hit, under the Silent Activity box. `false`: `build_interface` passes `silent_df=None`, so the page has no such
  row and no volcano for it.
- **`LABELS_ON`** — the state of the Labels eye toggle when the page opens. `true`/absent shows all gene labels.
  `false` shows only the labels of FBXO31-dependent and pinned genes. The toggle still works in the page.
  `build_interface` passes it as `plot_3d_interface(labels_default_on=)`, which injects `__LABELS_DEFAULT_ON__`.
  The JS starts `hideOtherLabels` and the eye icon from it.
- **`Z_FIT_PAD`** — the margin above the highest gene that shows, as a part of the z span (default `0.05`).
  The page sets the z axis top again at each filter change (see `fitZ` in section 5). `null` fits all genes
  (the backdrop autorange, as before 2026-10-26). `build_interface` passes it as
  `plot_3d_interface(z_fit_pad=)`, which puts it in `__RANGES__.zFitPad`.
- **`VOLCANO_GENE_SEARCH`** — `true`/absent: the build writes the volcano gene-search files (`gpos/`, about
  250 MB on real data) and `__VPOS__ = {id, genes, axrect, xlim}`; `false`: `__VPOS__ = null` and no search
  bar. `build_interface` passes it as `plot_3d_interface(volcano_gene_search=)`.
- **`COMPOUND_TABLE_COLUMNS`** (2026-11-12; report columns 2026-12-01; no MLN 2026-12-07) — the status columns of
  the Compound tab, in order (default `[Primary, WT, KO_1, KO_2, BIND_1, BIND_2, UBI, SHARED]`). A name in
  `fn.REPORT_STATUS_COLUMNS` (any case) takes its value from `px_fbx_glues_report`; `Primary` = the primary screen;
  any other name = a validation plate suffix (add a new suffix also to `VALIDATION_PLATE_SUFFIXES` when its plates
  exist; else the plates count as primary-screen plates). Next step and Comment always follow. `build_interface`
  passes it as `plot_3d_interface(compound_table_columns=)`, with `compound_table=` (the rows), into `__COMPOUND_TABLE__`.
- **`COMPOUND_TABLE_PAGE_SIZE`** (2026-11-12) — rows per page of the Compound tab (default 100). `build_interface`
  passes it as `plot_3d_interface(compound_table_page_size=)`, into `__COMPOUND_TABLE__.page`.
- **`HOT_TARGETS`** (2026-11-12) — a CSV of hot-target genes (column `genes`; the real file also has
  `genes_ori`, which the build does not read). `build_interface` reads it and passes the genes as
  `plot_3d_interface(hot_targets=)`. The build keeps the genes that the page holds (`__GENE_COMPOUNDS__` keys and
  the Compound table genes), matched in any case and written in the page spelling, into `__HOT_TARGETS__`, and
  prints `[hot_targets] N of M hot targets are in the page`. Empty or absent: no list and no Targets toggle.
- **`PNG_DPI`** (2026-11-25) — the resolution of the Explorer PNG exports (the modebar camera and the PNG button),
  in pixels per inch at the on-screen size (default 300). `build_interface` passes it as `plot_3d_interface(png_dpi=)`,
  which injects `__PNG_DPI__`. The page renders at `PNG_DPI / 96` and writes the value into the PNG `pHYs` chunk.
- **`PUBLISH_DEV_URL`** (2026-11-09) — the dev site. `build_interface` passes its URL path as
  `plot_3d_interface(dev_path=)`, which injects `__DEV_PATH__` (`""` when absent). At `DOMContentLoaded`, if
  `location.pathname` starts with it, the page adds "DEV - " to the tab title and a fixed `#ifx-dev` tag at the
  top. The build itself holds no tag, so the promote pushes the same files to production. The publish and
  promote steps are in the README ("Publish the interface").
- **`CONTROLS_ON`** — the state of the "control" compound tickbox (Activity panel) when the page opens.
  `true`/absent shows the `CONTROLS` compounds (since 2026-10-26; before, the build hid them). `false` hides
  them until the box is ticked. `build_interface` passes it as `plot_3d_interface(control_default_on=)`, which
  injects `__CONTROL_DEFAULT_ON__`. A saved session still restores its own state.
- **`NJOBS`** — parallel workers for the volcano render (the only multiprocessing in the build:
  joblib base render + threaded SVG writes). `0`/blank/`<0` → auto `max(1, CPU-2)`; a positive int →
  exactly that many. `build_interface` passes `resolve_n_jobs(params.NJOBS)` to
  `plot_3d_interface(volcano_n_jobs=)`; the threaded overlay-write pool derives from it (`n_jobs*2`,
  capped 64). The `recompute_volcanoes` / `floor_zero_pvalues_and_refresh_volcanoes` utilities and the
  legacy RF / `function_enrichment_all` helpers keep their own `n_jobs` args (not on the build path).
- **Compound PNGs** — thumbnails come from `SRB_PNG_DIR` (real CDD structures; RDKit renders only
  when a PNG is absent). To refresh them, set **`UPDATE_PNGS: true`** and call `data.download_cdd_pngs(params)`
  after `load_chemical_lib_df` and before the build. It takes the library compounds (`serac_df`) that have
  no PNG in `SRB_PNG_DIR`, finds them by name in vault `CDD_VAULT` (`/molecules?names=`, 100 names a call;
  CDD removed the saved-search route `/searches/{id}/molecules` in 2026-12), and gives them to the CDD Vault
  API downloader (`~/CDD_Vault_API`, already on `sys.path`) with the token in `CDD_TOKEN_FILE`. It writes
  `SRB-XXXXXXX.png` into `SRB_PNG_DIR`. A run asks CDD only for the missing PNGs, so a normal run gets only
  the new compounds. A molecule that CDD cannot draw stays missing, and the next run tries it again. PNGs stay local.
- **Build memory** — `MEASURE` is tens of millions of rows (≈65M with the EM_S tranche), so the build is
  RAM-bound. `combine_datasets` downcasts the repeated string columns (`genes`, `uniquecontrast`, `plate`,
  `compound`, `pg`, `source`) of `measure`/`mscore`/`report` to `category` (round-trips through parquet,
  transparent to groupby/isin/`.str`/merge); `get_iface`'s validation-stem `_measured` set is scoped to
  validation-plate contrasts (never the full frame); and **`FREE_UPSTREAM`** (config; default off so tests
  keep the frames) frees the heavy frames as soon as they're absorbed — the `FBX_*`/`MS`/`df_raw` sources,
  **and now the combined `measure`/`mscore`/`report` inside `get_iface`** (`measure` right after `meas` is
  built, `mscore`/`report` after their derivations). The render only needs `meas`, so the full ~65M-row
  frame no longer coexists with `meas` through `get_iface` + the render. Set **`EXPORT_COMBINED: true`**
  (with `PX_PARQUET_DIR`) to dump `Px_MEASURE/MSCORE/REPORT.parquet` in `combine_datasets` before the frames
  are freed — replaces the old notebook cell-6 export that held them resident the whole time.
- `PRIORITY_DISEASE_AREAS` (module constant in `Px_interface.py`) is the **single source of truth**
  for disease-area ranking; `build_interface` asserts `DISEASE_AREA_COLORS` covers it.
- `VALIDATION_COLORS` (fill + ring per category) is defined in `build_interface` and defaulted once
  in `plot_3d_interface`; injected as `__VALIDATION_COLORS__`.

---

## 9. Testing

`tests/make_synthetic.py` generates a deterministic fixture (synthetic data — no real structures);
`tests/test_px_interface.py` runs the whole pipeline end-to-end (19 tests), including a regression
test that the stem trace builds on **both** the fresh-render and the `IFACE_OVERWRITE=false` cache
path. Run: `conda run -n ML python -m unittest tests.test_px_interface`.
