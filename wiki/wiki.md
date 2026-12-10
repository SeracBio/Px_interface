# Px_interface — project wiki
_Durable, aggregate memory of this repo — read at session start. Aggregate only: no SMILES / compound IDs._

## Where we are now
- **Focus:** building the per-gene 3D Px interface (`Serac_Px_interface.html`) via `fn.plot_3d_interface`.
- **1Password and the site login: research (2026-12-09, STE; user: 1Password with the login popup "did not
  work"; a colleague proposes a dedicated `/dev/login` page with a fixed login box; research only, no change).**
  The site has nginx Basic Auth on the full server (`aws-vpn/user_data.sh.tftpl`, `auth_basic` at server level).
  1Password fills forms in the page, not the browser's sign-in box (staff: the box is not part of the page). Only
  "Open & Fill" from the toolbar, with the exact protected URL in the item, skips the box (staff, 2025-03-19);
  filling a box that is already open broke in several 2025 versions (user reports: Chrome, Edge, Firefox).
  **What 1Password needs on a page** (official developer guide, `1password.dev/web/compatible-website-design`):
  username and password inputs in one `<form>` with a `method`, unique `id` / `name`, `<label for>`,
  `autocomplete="username"` / `"current-password"`, a submit button (it calls `element.click()`), no fields that
  a script adds or removes, no hidden form; `data-1p-ignore` opts out. Support page (2026-10-30): a "Sign in"
  prompt at the top of a login page, then automatic sign-in; no fill without a user action. Forum answers: no
  certificate check (the self-signed certificate does not block it). **Implication:** a login page helps only with
  a cookie login on the server: `/dev/login` without Basic Auth; a small service (Python standard library on
  AL2023) checks the same `.htpasswd` and sets a signed Secure HttpOnly cookie; nginx `auth_request` on
  `/dev/Px_interface/`, a missing cookie -> 302 to `/dev/login`. The `auth_request` module in the AL2023 nginx
  build is not confirmed (`nginx -V`). Dev first; production keeps Basic Auth. **Built (user: "yes please";
  NOT applied, NOT committed; tests 189 OK; `terraform validate` OK):** no `auth_request` after all: nginx
  `map $cookie_px_dev $px_dev_ok` (`include /etc/px-login/token.map`) + `if ($px_dev_ok = 0) { return 302
  /dev/login?next=$request_uri; }`; `location ~ ^/dev/log(in|out)$` -> `px-login` (`aws-vpn/px_login.py`, stdlib,
  127.0.0.1:8081, `User=nginx`); password check = nginx itself on `127.0.0.1:8082/check` (`auth_basic` +
  `empty_gif`; `return` would skip the check), so no Python `crypt` (absent in the ML env). Session key: python3
  `secrets.token_hex(32)` at each boot pass (`/etc/px-login/token` 0640 root:nginx, `token.map` 0600). Cookie
  `Path=/dev/; Max-Age` = `dev_login_hours` (new variable, default 12) `; Secure; HttpOnly; SameSite=Lax`. The
  form keeps `location.hash` in `next`; `safe_next` keeps only `/dev/Px_interface/...` without CR/LF. ec2.tf
  passes `px_login_py = base64gzip(file(...))` and `login_hours`; rendered user data 11,170 B of 16,384.
  `publish_interface` EC2 check: `401*|302*/login?next=*` (was `= 401`). Apply replaces the EC2
  (`user_data_replace_on_change`): both sites down a few minutes. AL2023 SELinux is permissive by default.
  Tests `TestDevLogin` (5). Not tested against the AL2023 nginx build (no local nginx; a podman test needs an
  image download: asked). **Applied by the user 2026-12-09 14:48 UTC: both sites down.** `nginx -t` on the new EC2:
  "could not build map_hash, you should increase map_hash_bucket_size: 64" (the 64-character key does not fit the
  default 64-byte bucket); the boot pass fails and repeats every 15 s, so nginx never starts ("refused to
  connect"). Fix `map_hash_bucket_size 128;` before the map: `nginx -t` OK on the EC2 with temp copies in /tmp
  (SSM; the rest of the config and `empty_gif` pass too; nginx.conf has no other map_hash line). Template and
  `test_user_data` updated. Lesson: test an nginx change with the real nginx build before an apply. **Hot-fix
  (user: "Option A please", 15:34 UTC):** SSM wrote `/etc/nginx/conf.d/00-map-hash.conf` (`map_hash_bucket_size
  128;`); the boot pass passed on attempt 8; nginx, px-login active. curl on the EC2: production 401; dev page 302
  to `/dev/login?next=...` (also with a wrong cookie); form 200 (post, username, current-password, submit); wrong
  password 401; check server without header 401; logout 303. Sites down about 14:48-15:34 UTC. The next
  `terraform apply` replaces the EC2 with the fixed template (no `00-map-hash.conf` there): do it at a quiet time.
  **Second apply (user, 15:48 UTC, fixed template):** the new EC2 has no hot-fix file; the boot pass passed on
  attempt 1. Times (UTC, CloudTrail + journal): terminate 15:48:53, new EC2 15:49:14, boot pass start 15:49:27,
  nginx 15:54:59. Sites down about 6 min. Most of it is the S3 copy before nginx starts (production 751 MB, 20,223
  files; dev 1,009 MB, 27,708 files; about 6 MB/s on the t3.micro). This time increases with the interface size.
  Only a user data change (template, `px_login.py`, `login_hours`, AMI) replaces the EC2; a publish or a
  reboot does not. curl checks: the same results as the hot-fix. Not built (options only): start nginx after
  the production copy; more S3 concurrency; a persistent EBS volume; `px_login.py` outside the user data.
  User: "It works!" (1Password signs in on `/dev/login`).
- **Login page look + production login (2026-12-09, STE; user request: the look of `images/AWS_login_edited.pdf`
  with `images/serac_biosciences_cover.jpeg` and `images/serac_logo_combined_rgb-1200x1081.jpg`; user choices
  "One upload to S3" and "Production too"; built; tests 189 OK; `terraform validate` OK; **applied by the user:
  new EC2 launched 19:07 UTC; user: "It works great"**; NOT committed).** The mockup is one raster (Adobe Express, 3059x1328, about 1.95 px per CSS px): white page; the
  cover photo as a full-width band (height fit, one photo: diff 0.8/2.9 against a scaled copy) with a white strip
  behind the card; card 300 px fields, about 6/14 px inside, 3 px black border, logo about 46 px wide at the top
  right. **Built:** `px_login.py` serves both sites from `SITES` (prefix '' production: title "Serac Px
  interface", home `/Px_interface/`, cookie `px`, Path `/`; prefix `/dev`: "(dev)", `/dev/Px_interface/`,
  `px_dev`, Path `/dev/`); the same session key for both, separate cookies (a sign-in opens one site only);
  `safe_next(prefix, url)`, `cookie(prefix, value, seconds)`; `#error:empty` hidden; the page loads
  `/login/cover.jpg` and `/login/logo.jpg` (fallback: a light blue band, alt "Serac"). Template: `map $cookie_px
  $px_ok` beside the dev map; `/Px_interface/` gets `auth_basic off` + `if ($px_ok = 0) { return 302
  /login?next=$request_uri; }`; `location ~ ^(/dev)?/log(in|out)$`; `location /login/ { auth_basic off; }`; the
  boot pass syncs S3 `login/` to `/var/www/webapp/login/`. The images are too large for the user data (the
  photo is 6.2 KB even as AVIF q30), so the user uploads them once (`aws s3 cp` x2, `aws-vpn/instructions.md`
  Step 8); `aws_s3_object` cannot do it (the bucket policy denies GetObject/HeadObject outside the VPC).
  Variable `dev_login_hours` renamed `login_hours` (not in tfvars). User data 12,218 B of 16,384. Unknown paths
  keep server-level Basic Auth. Health check and monitoring do not test the 401. Preview: local px_login + headless
  Chrome (CDP; `websockets` is in the `molscribe` env now, not in `ML`): matches the mockup; production, error and
  375 px phone views OK. The user applied without the offered `nginx -t` pre-test; the new box works.
- **Compound tab: a hit with no activity level, drawn as not significant (2026-12-09, STE; user question with a
  screenshot: a GNAS row of a -001 batch on Pw99 shows with every activity box unticked, and its volcano ring
  sits inside the ±1 lines; no code change; scratchpad `gnas_check.py`, flags and counts only).** Two causes.
  (1) The REPORT of that experiment (Pw99, plate date 2026-05-29) has no `activity`, so its hits have no level
  (`CT_NOLVL`); `ctVisible` always ORs `CT_NOLVL` into `tick`, so no Activity box hides such a hit when its plate
  kind is ticked (the step 2 rule; changed the same day: the "no level" box, below). Build of 14:34: 1,560 of 423,700 `compounds_df` rows have no level (170
  experiments, 99 plates); on Pw99, 1 of 46 experiments. (2) That experiment has 3 `meas` rows named GNAS:
  1 with `significant` 1, |logfc| >= 1, p < 0.05 (the hit row: `compounds_df` takes single rows); 2 not
  significant. `_volcano_base_svg` merges the rows of a gene (mean logfc, min p, max flag), so the drawn point
  has |logfc| < 1. The point is not red in any case: `volcano_sig` is 0 on all 3 rows, because the REPORT names
  a target for this experiment (`volcano_colour`: targets only); the volcano has 1 red gene (8,162 genes, 8,410
  rows). A target and no activity look like a validation experiment, but "Pw99" has no validation suffix, so the
  page counts it as a primary plate. Options offered (not built): a "no level" Activity box; a hit rule on the
  merged gene point (as the volcano draws it); one point per protein row.
- **Compound tab: a PLCB1 row with every activity box unticked, and a red point labelled "not significant"
  (2026-12-09, STE; user question with a screenshot: a PLCB1 row of a -002 batch; its open row shows Pw96 "not
  significant" with a red point inside the ±1 lines; no code change; scratchpad `row_check.py`, `hit_lfc.py`,
  `plate_rule.py`, `nolevel_plates.py`, flags and counts only).** (1) The row shows for the GNAS cause (1): the
  batch has 1 hit on a plate without a validation suffix, Pw147 (2026-06-23, the primary-screen attach row), and
  that REPORT has no `activity` -> `CT_NOLVL`. (2) The red point is not the GNAS cause (2): each experiment has 1
  PLCB1 row, so no merge. Pw96 is a context row, not a hit: the Pw96 REPORT names PLCB1 as a target. A target
  colours red at adjpval < 0.05 at any logfc (`volcano_colour`), but the label reads `significant` (0 here).
  Pw124VDWT shows the same mismatch. (3) The `significant` flag of `meas` does not follow the ±1 lines on all
  plates; the dashed lines are the `fc_thresh=1.0` default of `_volcano_base_svg`. Build of 14:34: 283,995 of
  412,358 hit rows (68.9 %) have |logfc| < 1, on 1,388 experiments and 91 of 392 plates (dates 2026-06-23 to
  2026-08-17). On those 91 plates the median of the smallest hit |logfc| is 0.05, so the flag has almost no logfc
  limit there. The other 301 plates (2026-04-16 to 2026-10-07) have no hit inside ±1. Pw147 and Pw144VMWT are in
  the 91; Pw96, Pw124VDWT and Pw99 are not. (4) Plates without a validation suffix: 331 no-level hit rows (46
  experiments, 38 plates), 179 of them on 16 plates that carry target rows; 20 such plates carry target rows
  (e.g. Pw94 and Pw96 of 2026-05-29, Pw147), so their REPORTs look like validation REPORTs (a lower bound: a
  target that is a hit adds no target row). Options offered: a "no level" Activity box (the user chose it; built,
  next entry); a logfc limit on the hit rule (config); the label "target, not a hit" on a target context row.
- **Compound tab: the "no level" Activity box (2026-12-09, STE; user request "please let s have a no level
  activity box then", after the GNAS and PLCB1 questions; built; tests 190 OK; NOT built into the page, NOT
  published, NOT committed).** The last Activity box, "no level" (`ctTicked[""]`; `ctLevelBit("")` = `CT_NOLVL`),
  is for a hit that has no activity in its REPORT and for a tested target that has no experiment in the page
  (`aV = CT_NOLVL`). `ctVisible` builds `tick` from the ticked keys only (`tick = 0`, no forced `CT_NOLVL`), so
  "none" hides every row. "all" / "none" set every key of `ctTicked`. Start state: config `ACTIVITY_NO_LEVEL`
  (default `true`, so the page opens as before) -> `plot_3d_interface(activity_no_level=)` ->
  `__ACTIVITY_NO_LEVEL__`. The Explorer keeps its rule (a plate row with no activity always passes, `!pl[3]`).
  Changed: functions.py (the box, `ctVisible`, "all" / "none", the injection), Px_interface.py, config, README,
  `docs/INTERFACE.md` (filter area, config item), tests (`test_compound_table_page`, new
  `TestFilterDefaults.test_no_level_box_from_config`). Headless check, synthetic pages only, page = a separate
  node count (scratchpad `ct_nolevel.js`): validation fixture `tmp_vdir/out_test`: load 220, all 428, all but "no
  level" 423, none 0, only "no level" 5; `ACTIVITY_NO_LEVEL: false` page `tmp/out_filter_defaults`: the box starts
  unticked, load 215 = the count. Page code only: the build cell `dad5785b`, then the publish cell `5b1e9c4a` (to
  start the box unticked, set `ACTIVITY_NO_LEVEL: false` and reload the config before the build).
- **Compound tab: "-" rows for the batches with no hit (2026-12-09, STE; user request "can we also [show] the silent
  compounds ... a hyphen (-) under the gene column ... generate the volcanoes for these as well"; answers: "no-hit
  batches at all", under the "Silent" box, unticked at load, controls and contaminants out "for now"; built; tests
  192 OK; NOT built into the page, NOT published, NOT committed).** Rule (`silent_experiments`, Px_interface.py):
  an experiment has a hit when it has a significant-down gene (`_hit`) and its REPORT activity is not `Silent`; a
  batch with no such experiment gets one "-" row. Out: experiments that `meas` did not measure, compounds outside
  the library, controls, contaminants, tested-target batches (`compound_table`). Batch id: `batch_ids` (the df_raw
  id of the contrast, else the contrast name when it starts with the compound, else the compound); `_ride_along`
  uses it too. Checkpoint `silent_df.parquet` (a checkpoint from before 2026-12-09 has none: no "-" row until an
  `IFACE_OVERWRITE` build). Page: `custom['-']`, one entry per batch, plate rows `pl[3] = 'Silent'`, `pl[6] = 0`,
  no logfc, no ring; the volcano pass, `image_vk`, `gpos/` and `panels.json` take it as any entry; the data goes to
  `__SILENT__`, not `__GENE_COMPOUNDS__` (the Explorer does not change); `ctBuild` adds it as gene "-". The
  "validation" box keeps a "-" row with a validation-plate experiment (`mv`); the gene sort puts "-" last; an open
  "-" row with ubiquitinomics plots shows no row gene in the legend or the overlay (`ubiMarks`; else "no site: -").
  Config `COMPOUND_SILENT_ROWS` (default `true`). Real-data scale (an estimate from the contrast names, scratchpad
  `silent_scope*.py`): about 998 batches and about 1,041 experiments (new volcanoes), 6 batches on validation
  plates only; `gpos/` grows by about 35 MB per site. Headless check, synthetic page `tmp_vdir/out_test` (scratchpad
  `headless_silent.py`; the fixture's last compound has no significant gene): load 220 rows, Silent unticked; pin
  "-": 0 rows; Silent ticked: 1 row, Primary ✓; open: 9 volcanoes (stems Pw10 and Pw11, 4 primary plates stacked),
  all files load; a pinned gene marks all 9; sort up "-" last, down first; "validation" only 1 row; "primary" only
  1 row with 4 volcanoes; no script error. Ubiquitinomics on a scratch page (`build_ubi_silent.py`,
  `headless_ubi_silent.py`): the "-" row shows only "significant up" and no "no site" note; a pinned gene shows in
  the pin colour; a normal row keeps its red sites. Known limit: a "-" experiment on a plate that the Explorer
  plate list does not hold (a plate with no hit) cannot pass the "Explorer plates" box or a plate pin. User steps:
  the data and build cells (build `dad5785b`) with `IFACE_OVERWRITE: true`, then the publish cell `5b1e9c4a`.
- **Compound tab: "validation" also shows the primary volcanoes in an open row (2026-12-09, STE; user request
  "When the validation box is ticked ... show the primary volcanoes even when the primary plates are unticked
  ... when the primary is ticked but validation not, just show the primary plates"; built; tests 189 OK; NOT
  built into the page, NOT published, NOT committed).** "primary plates" = the "primary" box of the Plates line.
  `ctDetailHtml`: a validation plate needs "validation"; any other plate needs "primary" OR "validation"
  (`isValidationPlate(pl[0]) ? wV : wP || wV`); the Explorer plates box and the pinned plates still restrict.
  `volcanoHtml` then puts the primary-screen volcano (`pl[10] === 1`) at the left of each validation stem, as in
  Explorer; other primary plates stack below. The row filter does not change. Validation tooltip, README, INTERFACE.md
  and the test line updated. **Headless check** (synthetic `tmp_vdir/out_test`, 4 validated rows open; old-rule copy
  with only that line changed): validation only, old: 6 stems, 12 validation cells, 0 primary; new: + 6 primary-screen
  lead cells + 1 stacked primary volcano, equal to "both ticked" for 4 of 4 rows; primary only: 5 rows, 5 primary
  volcanoes, 0 validation (old = new); no JS error (scratchpad `open_row_check.py`). Page code only: the build cell
  `dad5785b`, then the publish cell `5b1e9c4a`.
- **Compound tab: the validation box shows only the validated rows (2026-12-09, STE; user request "when the
  validation box is ticked, can you only show the rows that have the columns ticked? and no row with Primary only
  ticked?"; user choice "Primary adds its rows"; built; 184 tests OK; headless check OK; NOT in the 08:38 build
  (functions.py changed at 08:43: re-run the build cell); NOT published, NOT committed).** `ctBuild` sets `r.vt` = a ✓ in a status column other than Primary (`ctRank(r, j) === 0`: a report
  YES, or the plate bit of a suffix column). `ctVisible` gives the validation kind `mv = r.vt ? mV : 0`, also in
  `ctPlateHit` and the pinned-plate test `r.pv`. The primary box still adds the rows with a primary hit: both boxes
  = primary hits + validated rows; untick primary for the validated rows only. A row with only crosses or
  hourglasses after Primary does not show under validation. **Real build of 2026-12-09 (counts):** 35
  tested-target rows, all with a YES; about 401,800 hit rows that are not tested targets (395,000 with a primary
  hit, 7,137 with a validation hit, 6,787 with validation hits only: before, these showed under validation with
  empty report cells and often a Primary ✓). **Headless check**, fixture page (6 tested targets, codes YYYPNYY x2,
  YNPNNNN x2, NNNNNNN x2): validation only 4 rows, all with a validation ✓, 0 Primary-only; both 220 = 216 + 4;
  primary only 216; no JS error (scratchpad `val_box_check.py`). Tests: lines in `test_compound_table_page` and
  `test_compound_search_chips`. Page code only: the build cell `dad5785b` (`%autoreload`) and the publish cell are
  enough; no `IFACE_OVERWRITE`.
- **Compound tab: the Primary column and the primary box use different rules (2026-12-09, STE; user question: a
  tested-target row with a Primary ✓ leaves when "validation" is unticked; no id; flags and counts; no code
  change; scratchpad `ct_primary_check.py`).** The column (`pbit` in `ctBuild`) = any primary-plate volcano of the
  molecule for the gene: any batch, also a not-significant (ride-along) one. The box (`aP`) = a significant
  primary hit of the row's own batch. The row of the question: its batch has only a WT validation experiment; its
  Primary ✓ comes from the primary hit of the other batch. All 10 rows of that batch leave with only "primary".
  **08:38 build:** 10 of 35 tested-target rows have a Primary ✓ but no own primary hit (3: another batch has the
  hit; 7: only a not-significant primary volcano); hit rows 5,845 of 401,755 (599 / 5,246). With only "primary"
  and all activity levels: 20 tested-target rows now; 23 with the box per molecule; 30 with the box = the ✓.
  Options offered: one rule "significant, any batch" for the column and the box; the box follows the ✓; the
  column per batch; no change. **User decision 2026-12-09: no change** ("Got it, this is fine thank you!"); the
  open row also keeps all batches of the molecule.
- **Showing the undated experiments: config `PX_KEEP_UNDATED` built (2026-12-09, STE; user question "can we start
  showing also experiment that do not have dates? what is the implication for the current visualization?", then
  user decision "Agreed, please have a new config key PX_KEEP_UNDATED (true/false)"; counts, plate names and dates
  only; 184 tests OK; config `true`; rebuilt 2026-12-09, data + output 08:31, build 08:38: "429 / 428 database
  experiments without a date kept" (measure / report), 374 plates mapped, 35 tested-target rows; NOT committed;
  scratchpad `undated_effect.py`, `undated_ms*.py`).** **Built:** `load_rds_fbx` skips the scope filter when the key is on (absent = false; the
  print says "kept"); `combine_datasets` is unchanged. `resolve_plate_defaults(..., plates)` gets the panel
  plates, so `SHOW_PLATE: validation` ticks the validation plates with no date too, as `#Plate=validation` does
  (on the 2026-12-09 build: 61 -> 63 plates, + `Pw240VD_KO/WT`; `validation 20261006` unchanged at 38). Tests
  `TestRdsSource.test_keep_undated_experiments`, `TestResolvePlateDefaults.test_undated_plates`. The 5 primary
  plates with 1 experiment each stay in (user gave no answer on the drop list). **Side finding: plate names that
  differ by an underscore.** The 2026-12-09 build already has 4 panel plates with no date: `DG41A02Pw290`,
  `DG41B02Pw192`, `Pw240VD_KO`, `Pw240VD_WT` (1 experiment each; `PX_DATES` dates them as `DG41_A02_Pw290`,
  `DG41_B02_Pw192`, `Pw240VDKO`, `Pw240VDWT`, 2026-10-06). Of the 34 new plates with no date, 3 match a dated plate
  without the underscores (`Pw240VD_KO/WT` -> 2026-10-06, `Plate50Pw6` -> 2026-04-29). A plate-name match without
  underscores is a possible follow-up (not built). **Implications (before the build):** After rule B
  the build skips 428 database experiments: 18 have no plate in the name (`_with_plate` drops them anyway) and 410
  have a plate (+5.5% on the 7,498 kept). By plate name, 405 are validation and 5 are primary. **Validation:** 61
  join 14 plates that have a date (`Pw192VD_KO/WT` 20 + 20 at 2026-10-07; `Pw145VDKO/WT` 3 + 3, `Pw124VD`,
  `Pw156VD`, `Pw122VDR2`, `DG26VDB01` at 2026-10-06; `Pw144VMKO/WT` at 2026-08-17). 344 sit on 29 plates with no
  date, mostly `Pw234`-`Pw241` `VD_KO/VD_WT` (about 24 each; main table, so no validation report row, no target
  and no Compound tab row), plus `DG22VD*`, `DG26VDA02WT`, `Pw122VDKO/WT`, `Pw144VMMLN`, `Pw146VD*`, `Pw173VD*`,
  `Pw176VDWT`, `Pw241VDKO/WT`. **Primary:** 5 plates with no date and 1 experiment each (`DG37A02`, `Plate50Pw6`,
  `Plate53`, `Plate56`, `Pw243`): possibly tests or partial uploads. Main-table activity: 76 Silent (`get_iface`
  drops them); 290 have a significant-down gene. Measure rows +3.3 M (build `meas`: 99.6 M). **Page:** the Plates
  filter already puts an undated primary plate in a "(no date)" block at the end (`buildPlateGroup`) and every
  validation plate in the validation block (no dates there). New plates start unticked (`SHOW_PLATE` works by
  date), so the default view gains only the 19 experiments on the 2026-10-06 stems. **The z axis is global:**
  `gene_ms_score` takes the highest FBX score of a gene over all experiments, ticked or not. Keep all: 339 of
  11,359 gene dots rise (median x1.73), 4 change from April-May to FBX, 0 new dots. Keep only the undated
  experiments on dated plates (rule A, 61): 20 dots rise (median x1.31). A date entry (`#Plate=YYYYMMDD`,
  `validation YYYYMMDD`) cannot select a plate with no date; a plate name can. To fix with either option:
  `resolve_plate_defaults` knows only dated plates, so `SHOW_PLATE: validation` misses the undated validation
  plates that `#Plate=validation` ticks. Code for "keep all": a config key (absent = false) in `load_rds_fbx`;
  `combine_datasets` needs no change.
- **Undated database experiments: rule B built (2026-12-09, STE; user decision "let s try with option B please",
  after two user questions about batches that the interface does not show; no id here; flags, counts, plate names
  and dates only; 182 tests OK; NOT rebuilt, NOT published, NOT committed).** **Cause:** the build skips a database
  experiment that `PX_DATES` and the CDD Date do not date (`load_rds_fbx` scope). Batch 1 has 4 validation
  experiments (WT and KO on `DG45VD_A01` and `DG58VD_A01`). Batch 2 has 1 (WT on `DG58VD_A01`; the database has no
  KO experiment of it). All 5 have measurements, significant-down genes and a report target. `PX_DATES` does not
  date them, and CDD lists the two batches only on the primary plates `DG45_A01` and `DG58_A01` (Date 2026-07-24).
  These two primary plates are in no report table for any compound (`px_fbx_report`, the `_284busy` /
  `busy_validation` / protac / trim68 / ubr reports, the archive) and have no row in `px_fbx_measure` (full scan):
  a question for the data owner. Before the rebuild, the page shows the two batches only in `__UBI__`, which no row
  opens. **Rule B (`fn.cdd_pair_value`):** the exact (batch, plate) pair, then the `PwNN` in the name, then the DG
  plate at the start of the name (regex `^(DG\d+)(?:VD)?_?([A-H]\d{2})`: `DG45VDA01KO` / `DG45VD_A01_KO` ->
  `DG45_A01`, `DG38_A01_Pw193` -> `DG38_A01`). Still no batch-only fallback. Test
  `TestCddDates.test_dg_plate_at_the_start_of_the_name`. **Effect in the real flow** (main + glues + archive report,
  scratchpad `rule_b_flow.py`): CDD dates 2,451 -> 2,462 experiments (+11, none lost, no day changed), so the line
  "> RDS report: … database experiments without a date skipped" goes 439 -> 428. +9 validation (`DG45VDA01KO` 1,
  `DG45VDA01WT` 1, `DG58VDA01KO` 3, `DG58VDA01WT` 4; all 5 of the two batches; day 2026-07-24). +2 primary on
  `DG38_A01_Pw193`: CDD lists 40 batches of this plate under `Pw193` (2026-10-07) and 1 only under `DG38_A01`
  (2026-10-12), no batch under both, so the two names are one plate; `PX_DATES` dates the other 40 experiments, and
  the plate keeps its `PX_DATES` day 2026-10-06. The glues names `DG32A01` / `DG33A01` match too, but their
  main-table copy already had a date (a glues-only diff gives 13, the flow +9). **Plates in the page:**
  `DG45VDA01KO/WT` exist (2026-10-06; `SHOW_PLATE` "validation 20261006" ticks them). `DG58VDA01KO/WT` are new: they
  take the CDD day 2026-07-24 and start unticked. **Still undated** (per table): 62 of 192 `px_fbx_glues_report`
  experiments (23 batches; before: 71, 27; 18 of the 62 have no plate in the name) and 368 of 7,768 `px_fbx_report`
  experiments (before: 370; corrected: most sit on validation plates, only 5 undated experiments in all are on
  primary plates, see the item above). Rule A (not built): keep an undated experiment on a plate that has a date. MS_ML keeps its old function (outside this repo, not changed). Scratchpad
  `batch_trace*.py`, `rule_b_*.py` (an id only as an argument, never in a file). **KO question (user, same day):
  batch 2 has no KO experiment anywhere**: not in `px_fbx_glues` / `px_fbx_glues_backup` (the 7 digits in any name
  form), the 6 measure tables (full scans, 31 s for `px_fbx_measure`), `px_fbx_report` and the 5 other report
  tables, or the archive. **The status columns of `px_fbx_glues_report` (`wt` … `shared`) hold one value per
  molecule** (29 molecules, 6 with 2+ batches, 0 differ), so a Compound tab row (`tested_target_pairs`, one per
  batch and gene) can show KO statuses without a KO experiment of its batch. The other batch of that molecule has 3
  KO experiments: `Pw177VMKO` in the page; `Pw145VDKO` and `Pw173VDKO` (with their WT pairs) have no date (CDD
  lists that batch only on its primary plate). `Pw173VDKO/WT` are in no build: no experiment on them has a date.
  Scratchpad `ko_check*.py`. **After the `PX_KEEP_UNDATED` rebuild (08:38; user question "we should now see … the
  KO volcano"):** the open row of batch 2 shows 4 validation stems: its own WT on `DG58VDA01WT` (2026-07-24, rule
  B) and 3 stems of the other batch, `Pw145VD` (WT + KO, 2026-10-06, new), `Pw173VD` (WT + KO, no date, new),
  `Pw177VM` (WT + KO + BIND, 2026-08-17). The gene is not significant in the 3 KO volcanoes and significant in the
  WT ones. The primary-screen cell (`Pw106`, other batch) leads each stem. Cause: `ctDetailHtml` shows every plate
  entry of `r.t`, the molecule's entry for the gene (all batches); the stem label names the batch. Scratchpad
  `ko_page_check.py`.
- **Compound tab: download of the ubiquitinomics plots (2026-12-09, STE; user request "make the ubiquitinomics plot
  downloadable just like the proteomics plots"): built; 181 tests OK; `node --check` OK; headless check OK on the
  synthetic page; NOT published, NOT committed.** Each `.uwrap` has the volcano icon (`.vdl`; the SVG is now
  `VDL_ICON`, shared with `volEl`). `saveVolcanoPng` makes both PNGs (1080 x 1170): for a plot, title line 1 = the
  row's gene, line 2 = `Ubiquitinomics · ` + the plot title (batch · time point), file
  `<gene>_Ubiquitinomics_<batch>_<time>.png`; the sites come from the new `ubiMarks(wrap)` (the row's gene in red,
  then the pinned genes; `miss` -> "no site: …"), which `placeUbi` also uses, so the PNG shows what the screen shows.
  Page code only: the build cell `dad5785b` (`%autoreload`) and the publish cell are enough; no `IFACE_OVERWRITE`.
- **Compound tab: no MLN column (2026-12-07, STE; user request "remove the MLN column from the compound view"):
  built; 180 tests OK; headless check OK on the synthetic page; NOT published, NOT committed.** Config
  `COMPOUND_TABLE_COLUMNS` and the two code defaults (`build_interface`, `plot_3d_interface`) are now `[Primary, WT,
  KO_1, KO_2, BIND_1, BIND_2, UBI, SHARED]`. The MLN plates stay validation plates (`VALIDATION_PLATE_SUFFIXES`):
  their volcanoes still show in Explorer and in an open row, and they still count for the "validation" box. To
  show the column again, add `MLN` to the list. The build reads the list when it renders the page, so a build
  with `IFACE_OVERWRITE: false` is enough, after a new run of the params cell `056e1d60`.
- **Compound PNGs: the CDD download is fixed (2026-12-04/05, STE; user questions about one compound that
  shows an RDKit drawing; counts only; NOT committed).** **Folders:** `SRB_PNG_DIR` = `data/srb_png` (in the
  repo, git-ignored): 9,596 CDD PNGs (600 x 600), all dated 2026-10-19; it held 14,840 on 2026-10-09, so a
  refill on 2026-10-19 lost about 5,200 files. The old `/home/gtamo/MS_ML/data/srb_png` holds 12,514 CDD PNGs
  (600 x 600, 2026-05-11 to 06-30). Of the 14,981 library compounds (`serac_df` cache), 7,623 have no PNG in
  `data/srb_png`; the MS_ML folder has 4,092 of them. `output/interfaces/srb_png/` holds 595 RDKit drawings
  (170 x 110; drawn 2 on 2026-10-23, 118 on 11-25, 475 on 12-01); the MS_ML folder has 308 of them. **Error
  (2026-12-05, `UPDATE_PNGS: true`, cell `190d9d03`):** HTTP 404 on `/vaults/7108/searches/23196193/molecules`.
  The saved search is gone (not in the 60 saved searches), and the route gives 404 for the existing searches
  too: CDD removed it (as `/collections/{id}/molecules` on 2026-11-16, see `get_library._in_collection`).
  `/molecules?names=` works (1 of 1, 100 of 100; no match = 200 with empty `objects`). **Fix:**
  `download_cdd_pngs` takes the library compounds without a PNG, asks `/molecules?names=` (100 names a call),
  keeps the molecules whose name it asked, and gives them to the same `download_all` (600 px, 12 workers).
  Config `CDD_SEARCH` removed; `docs/INTERFACE.md` updated; test `test_asks_cdd_by_name_for_missing_pngs`
  replaces the search-mock test; 180 tests OK. Live check (scratchpad folder `png_live`, not `data/srb_png`):
  2 names asked, 1 found, 1 PNG 600 x 600, 0 errors; a second run downloads nothing. The first real run asks
  for about 7,600 PNGs (2–4 a second in October, so about 30–60 min). After it, the build needs
  `IFACE_OVERWRITE: true`: with false it loads `panels.json` and skips the thumbnail copy. Open: the
  `~/CDD_Vault_API` CLI (`--search`) uses the same removed route (outside this repo; not changed). Method:
  file names, sizes, dates, the 24-byte PNG header and API status codes only; no image opened.
- **Compound tab search chips (2026-12-04, STE; user request "pin several compounds, genes but also plates in the
  search term, as in the Explorer PIN/HIDE"): built; 180 tests OK; headless check OK on the synthetic page; NOT
  published, NOT committed.** User decisions: **any chip** (a row shows when it matches one chip of any kind; not
  AND across kinds), **pin only** (no hide chips), **a date = the plates of its date block** (no validation plate;
  also typed as YYYYMMDD). Suggestions: genes, batches, compounds (all batches; only when not a batch id), plates,
  dates; up to 12, exact then prefix then substring; Enter / click pins; a pasted list pins every exact name (any
  case) and names the misses. A plate chip = a significant hit of the row's batch on the plate, of a ticked kind
  and level (`ctPlateHit(r, mP, mV, set)`, shared with the "Explorer plates" box). An open row shows only the
  pinned plates when it matched through a plate chip (`r.pv`); a row matched through a gene / batch / compound chip
  keeps all its volcanoes (the first version restricted any row with a volcano on a pinned plate: a non-significant
  or other-batch volcano then hid the row's own hits; fixed). The typed text still filters live (AND of words), and
  the boxes, the toggle and the "Explorer plates" box still apply. A compound opened from Explorer sets the text
  and clears the chips (with "any chip", a compound chip + a gene chip would give their union). The chips are not
  the Explorer pins and no link holds them. Code (functions.py): `#cmp-sw` / `#cmp-ac` / `#cmp-chips`,
  `ctNameList`, `ctSuggest`, `ctExact`, `ctKey`, `ctChipsDraw`, `ctPin`, `ctChipSets`, `ctDatePlates`, `ctAcDraw`;
  test `test_compound_search_chips`.
- **Compound tab "Explorer plates" box (2026-12-03, STE; user request "show compounds associated to specific
  plates"): built; 179 tests OK; headless check OK on the synthetic page; NOT published, NOT committed.** Before,
  a `Plate=` link and the Explorer Plates filter changed only Explorer. User decisions: a box next to primary /
  validation, unticked at the start (all plates, as before); ticked = a row needs a hit of its own batch (or a
  tested-target experiment on a validation plate) on a ticked Explorer plate, of a ticked kind and level; an open
  row shows only the volcanoes of these plates. A link with a matched plate ticks the box; `cp=0` (the Link button
  writes it when the box is off) unticks it. No ticked Explorer plate = no row, as in Explorer. Link fix: entries
  are trimmed and a plate name matches in any case (before, `Plate=A, B` missed " B"). The user's example plates
  (DG31_A01, DG31_A02, DG30_B02) are in the build of 2026-12-02 17:02, dated 2026-07-24; the newest plate date of
  that build is 2026-10-07 (a newer screen without a date is skipped: see the `> RDS measure` line of the data
  cell). Page code only: a build from the checkpoint is enough. Code (functions.py): `ctPlateHit`, `ctPlateKey`,
  `ctPlKey`, `cmpPl` / `cmpPlN`, `sess.cmpPlates`, `cp=0`; tests `test_compound_explorer_plates`, lines in
  `test_plate_link_wired` and `test_compound_table_page`.
- **`px_fbx_glues_report` reloaded on 2026-12-02 (STE; aggregates only; scratchpad `glues_*.py`, not durable).**
  Now 192 rows (ids 1-192), one per experiment, 29 molecules, 35 batch ids. `target_` is gone and `target` is filled
  in every row: 174 rows name one gene, 18 rows name two (2 batch ids, 2 molecules). Each status is one word per row
  (YES / NO), never ';'. `_glues_report` still fits: its `target_` step does nothing now, and all 192 batch ids have
  the full form. **Two-gene rows: no change (user proposal 2026-12-02: one row per gene).** The build keeps one
  report row per experiment (`load_rds_fbx` newest insert, `combine_datasets` `rep_fbx`, `get_iface` `rep`) and
  splits `target` at ';' at each use (`volcano_colour`, `validation_target_rows`, `tested_target_pairs`,
  `validation_experiment_scores`). One row per gene, in the table or in the loader, keeps one gene per experiment:
  on this table the Compound tab drops from 37 to 35 (batch, gene) rows. A row per gene helps only when a status
  differs between the genes of a row; no row has that.
  **Cause of "no volcano of this compound for this gene" on a two-gene row (user report, build of 2026-12-01):**
  the `target_` of that batch joined its two genes with ':', not ';'. The build splits at ';' only, so the Compound
  tab row had one gene with the joined name, which no experiment measures: no panel row (`ctBuild` finds `r.t` by
  batch + gene), so no volcano. It was 1 of the 30 rows; the other 29 had a panel row. The 2026-12-02 table writes
  that batch with ';'. Both genes of all 18 two-gene rows are measured alone (36 of 36); 4 of the 18 experiments
  are in the PX_DATES scope and on a validation plate (2 per batch). **Guard added (user decision 2026-12-02):**
  `_glues_report` reads ':' as ';' (a gene symbol has neither); docstrings + README updated; new
  `test_glues_report_colon_separator` (fails without the guard); 166 tests OK. The 2026-12-02 table has no ':',
  so the guard changes nothing in the current build.
  **Removed:** the 38 molecules without a target on 2026-12-01. Their 79 old validation experiments left
  px_fbx_glues and px_fbx_glues_report; 7 are in the main FBX tables, 72 are in no table and not in the archive
  (77 of the 79 have a PX_DATES date). A build with `IFACE_OVERWRITE: true` loses them, also the KO volcano of the
  row of the 2026-12-01 question (its KO experiment is in no table now). **New:** 120 experiments that the old
  exports do not hold (not renames: 0 shared (batch, plate) pairs); 88 have no PX_DATES date (the build skips them
  unless the CDD dates add them); 22 have no plate in the name. Of the 72 experiments in both, 65 name the same
  genes as the old exports. Open (user): is the removal intended (table owner)? To keep the 72 from the Dropbox
  exports, `build_px_archive` is a possible path (not checked; CAUTION: it rewrites PX_DATES and the archive files).
- **Ubiquitinomics in the interface (2026-12-01, STE; user request): built 2026-12-02; 178 tests OK; headless check
  OK on the synthetic page; NOT published, NOT committed.** User decisions: Compound tab only; in an open row, an
  UBIQUITINOMICS bar and a row of plots under the proteomics volcanoes, and a PROTEOMICS bar over the volcanoes (user
  picture 2026-12-02); compound-against-DMSO experiments, every time point, shortest first; title = batch + time;
  labels only on the sites of the row's gene (red), the other site names on hover; the gene search as for the
  proteomics volcanoes; axes logfc against log10(se_coeff). Decisions of 2026-12-02: (b) show the 2 Bz experiments,
  with " · Bz" in the title; the report time ('15min') wins over the `_60` in their names. The bars and the section
  show only when the batch of the row has plots; a row of another batch shows as before. Open for the user and the
  table owner: the Bz time conflict (cell `eefcf55c` lists the rows for the owner). The user rebuilt with
  IFACE_OVERWRITE true on 2026-12-02 17:02 (the ubi checkpoint exists); the user runs the publish. Code, files and counts: see "Px database: the
  ubiquitinomics tables" -> "In the interface". Notebook `vignettes/MS_Interface.ipynb` (applied 2026-12-02; the
  other cells kept their outputs): `eefcf55c` = the report rows whose experiment name holds a time point (the Bz
  conflict); `532e871c` = the report check (`px_ubiquitinomics_glues_report`, the first ROWS rows); `49067db7` = one
  experiment plot (the user's version, not changed).
- **Validation plates and targets lost from the dev build of 2026-12-01 06:11 — fixed, rebuilt on dev 07:01, NOT promoted (STE; user
  report "I don't see the validated targets / the KO plates and MLN").** Cause: the new `px_fbx_glues_report` (the
  validation report sheet) has no `srbnumber`; its batch ids are in `molecule_batch_id`. `DATA.uc2compound` reads
  `srbnumber`, so all 151 glues experiments lost their compound and `get_iface` dropped their hits. Build log:
  `validation targets: added 0`, `validation MS score on 0 target experiment rows`, `Compound tab: 0 tested-target
  rows`. Checkpoint (counts only): 0 panel rows on the 38 default-ticked plates of 2026-10-06 (21 KO, 17 WT), 0 on
  the 5 BIND plates of 2026-08-17 and on 4 of its 5 KO and 4 of its 5 WT plates. The one MLN plate (2026-06-01, from the archive)
  kept 580 rows; its block starts unticked (SHOW_PLATE = the 2026-10-06 block). My dry run of the same morning checked
  `target_` only, so its estimate "about 30 report rows" was wrong: the build gave 0. **Fix:** `_glues_report`
  (Px_interface.py) takes `target_` where `target` is empty and reads `molecule_batch_id` as `srbnumber`, in the
  loader and in the CDD-date step. Real table after the fix: 151 of 151 experiments get a compound, all in the
  chemical library, 74 with a target (2026-08-17: BIND 16, KO 17, WT 17; 2026-10-06: KO 49, WT 42; no MLN). New
  `test_glues_report_of_2026_12` (the old loader reproduces the three zero lines and fails); 165 tests OK. The new
  tables `px_fbx_report_busy_validation` (326 experiments, DG43 / DG44 plates) and `px_fbx_report_284busy` do not
  hold these experiments (0 of 151); the build does not read them. The user rebuilt (06:56) and published to dev:
  `validation targets: added 13`, `validation MS score on 34 target experiment rows (29 genes)`, `Compound tab: 30
  tested-target rows (29 molecule batches)`. **Target loss measured (same day, user question on a row with a KO
  volcano but no KO_1 / KO_2 tick):** the old Dropbox validation exports (20260817, 20261006) name a target for all
  151 experiments of the table; `target_` names one for 74. Lost: 77 experiments of 38 molecules (all the molecules
  without a target); 6 of the other 74 name other genes than the exports. Why such a row shows a KO volcano but no
  KO_1 / KO_2 tick: see "How to read a Compound tab row" under Interface conventions.
  2026-12-02: the reloaded table holds none of these 38 molecules (see the first item).
- **Compound tab v2, step 1 (2026-12-01, STE; user request): built and tested, NOT published.** Final user
  decision: keep one row per (Molecule-Batch ID, gene) (a per-molecule table was "very difficult"); add the report
  columns WT, KO_1, KO_2, BIND_1, BIND_2, UBI, SHARED, Next step, Comment; a status is ✓ if any row of the batch
  says YES, else the yellow hourglass for IN PROGRESS, else ✗; keep Primary and MLN (plates; MLN removed 2026-12-07,
  see the top item); keep the hit rows,
  the filters and the volcano drop-down. Config `COMPOUND_TABLE_COLUMNS: [Primary, WT, KO_1, KO_2, BIND_1, BIND_2,
  UBI, MLN, SHARED]`; `fn.REPORT_STATUS_COLUMNS` / `REPORT_TEXT_COLUMNS`; codes Y / P / N / - per report column in
  `__COMPOUND_TABLE__.rows[i][3]`, `rep` = their places. Checks: 164 tests OK (new `test_report_columns`, updated
  compound-table tests; the fixture reports disagree on purpose); headless synthetic page: codes as expected, hit
  rows empty, status / text sorts, no JS error. The live page needs a build with `IFACE_OVERWRITE: true` (an old
  checkpoint prints a note and leaves the cells empty). Earlier plan (per-molecule rows, Batch `001;002`) dropped.
  **Real-data dry run (counts only, 2026-12-01):** `tested_target_pairs` on px_fbx_glues_report gives 30 (batch,
  gene) rows, 29 batches, 30 genes; wt / ko_1 / ko_2 all YES; bind_1 4 YES / 26 NO; bind_2 26 / 4; ubi 10 / 20;
  shared 17 / 13; no next step or comment. The 2026-11-25 page had 81 report rows for 66 molecules, so the table
  reload of `target_` probably lost the targets of the 38 molecules without one: a full build now would drop to
  about 30 report rows. Told the user to check with the table owner first. (Corrected the same day: the real build
  gave 0, because the table also lost `srbnumber`; see the top item.)
  The first design asked for: one row per molecule with Molecule, Batch (e.g. `001;002`), Target, WT, KO_1, KO_2,
  BIND_1, BIND_2, UBI, SHARED, Next step, Comment; IN PROGRESS = a yellow hourglass; only Next step and Comment
  may be empty. `px_fbx_glues_report` on 2026-12-01 (aggregates only; scratchpad scripts `rds_report_check*.py`):
  151 rows, one per contrast, no re-upload; 67 molecules, 69 molecule-batch ids. All the new columns exist:
  wt, ko_1, ko_2, bind_1, bind_2, ubi, shared are NOT NULL; next_step, comment, source are nullable and empty in
  every row. Status values: YES / NO only (no IN PROGRESS yet); wt, ko_1, ko_2 are YES in every row.
  **`target` is NULL in every row; the genes sit in a new column `target_`** (74 rows, 29 molecules, 30 genes,
  2 rows ';'-separated, one value per molecule; 38 molecules have none). ubi differs between the rows of 11
  molecules and shared of 34, with no pattern by condition. `batch` text: `-N` in 131 rows (6 differ from the
  batch of their molecule_batch_id) or `-001;-002` in 20 rows. **Risk:** 149 of the 151 contrasts come from the DB
  (none in the archive), so a build with `IFACE_OVERWRITE: true` gives no target to `volcano_colour`,
  `validation_target_rows`, `tested_target_pairs` and `validation_experiment_scores`. A build that loads the saved
  inputs is not affected. **Fixed 2026-12-01 (user decision 1): `load_rds_fbx` takes `target_` where `target` is
  empty** (new `test_glues_report_target_from_target_`; a check with an unknown column name keeps 0 of 7 targets).
  User decisions 2026-12-01: Batch = every batch number of the `batch` texts, 3 digits, `001;002` (19 molecules
  have two or more); statuses as ✓ / ✗ / yellow hourglass; keep the Primary and MLN columns (MLN removed 2026-12-07); keep the filters and
  the volcano drop-down. Still open: the ubi / shared rule, the molecules without a target, the hit rows. For the
  user: local lists `report_ubi_shared_differ.csv` (39 molecules, 91 rows: ubi only 5, shared only 28, both 6) and
  `report_molecules_without_target.csv` (38 molecules) in the session scratchpad, never printed here. The built
  page of 2026-11-25 has 81 report rows (66 molecules) and 384,714 rows in all (19,897 shown with the default
  filters): nearly every row is a hit row from the panel data.
- **Pin search: paste a list (2026-11-25, STE; user request "BRAF, EGFR"): built and tested, NOT published.**
  A paste into "search or paste a list to pin…" with a separator (any character outside `[\w.-]`) pins every gene
  or compound that `exactMatch` finds (exact, any case, as Enter), with one `Plotly.redraw`. A note in the
  dropdown gives "N of M pinned · not found: …". One name keeps the autocomplete. Synthetic checks with a real
  clipboard + Ctrl+V: a 5-name list with a lower-case name, a missing name and a repeat gives "3 of 4 pinned";
  the same paste again adds no duplicate; a compound + a gene pins both; 200 names pin with one redraw (1.2 s
  for the whole step, which includes a fixed 1 s wait); no JS error. 162 tests OK (new
  `test_pin_search_pastes_a_list`).
- **Explorer plot PNG exports + modebar dock (2026-11-25, STE; user requests): the user found the PNG button
  "great", the dock "awesome" and the plot-only camera "very good". NONE of it is published yet.**
  Camera = the plot only (user: the snapshot icon took "the whole screen rather than simply the MS score vs
  association score", and asked for "dpi > 200"): before the display block, the page sets
  `gd._context.modeBarButtons` to Plotly's gl3d default groups with a custom first button `plotOnly` (camera icon);
  the load relayout builds the modebar again with it. A click calls `savePngHook(true, button)`: `plotPng(true)`
  hides the legend, fixes the margins to the on-screen `_fullLayout._size` (`autoexpand: false`) and skips the size
  key. Both exports now render at `PNG_DPI / 96` (new config `PNG_DPI`, default 300, so 3.125x) and carry a `pHYs`
  chunk (`tagDpi`), so image programs read 300 dpi at the screen size. Plotly 3 shows `hoverClosest3d` only on
  request, so the list leaves it out (the same buttons as before). Synthetic checks (289 genes, all filters, one
  pin): camera 2D 1891 x 1867 and 3D 2737 x 2676; PNG button 2D 2800 x 1867 and 3D 2960 x 2708; all 300 dpi,
  chunks IHDR, pHYs, sRGB with valid CRCs; the plot region is pixel-equal in the two images; the page does not
  change; the dock does not change; no JS error. In 3D the image cuts the cube where the screen view cuts it.
  161 tests OK (new `test_modebar_camera_saves_plot_only`).
  Modebar dock (user: "the action panel is
  a little bit too far right ... pin it on top of the legend div"): `positionModebar()` (called at the end of
  `positionSizeLegend`, so on load, resize and each afterplot) puts the Plotly modebar 6 px above the size key,
  with the same left edge, kept 12 px inside the window. The key is a fixed page element above the plot, so the
  modebar tips (below the buttons by default) went behind it: a CSS rule opens them upward. Synthetic checks:
  1920 px window, left edge = key left edge, gap 6 px, also in 3D and after a resize; 1500 px window, moved
  43 px left (the modebar is 224 px wide, the key 181 px); the "Zoom" tip ends at the tab bar (32 px); no JS
  error. 160 tests OK (new `test_modebar_docked_above_size_key`).
  PNG button: `#plot-dl` at the end of the Display row (Axes | Color | Labels | icon). The save
  dialog opens at the click, then `plotPng()` makes the image: `Plotly.toImage` on a figure object
  (`plotGlPixelRatio` and scale k, the full 1500 x 900 layout), the HTML size key drawn above the gene legend,
  then a cut to the non-white pixels plus 16 px. Why a button: Plotly's own camera saved the whole 1500 x 900
  figure at 96 dpi, with the empty margins and without the size key (the camera now saves the plot only, above).
  Checks at the first version (k = 3): synthetic 2D 2688 x 1792 and 3D 2842 x 2601, the same as the screen; the
  camera and the page do not change; a closed dialog makes no image; no dialog gives a normal download; it also
  works on `file://`. Real local test page (timings and sizes only, image not opened, page removed after):
  12,285 points, 470 labels; dialog at 0 s; 2D 3.1 s (802 KB), 3D 3.8 s (1 MB); no JS error. Before the change
  of order, the dialog came 3.4 / 4.4 s after the click, near the 5 s limit of Chrome for a dialog after a
  click. New test `test_plot_png_button`.
  Next for the user: re-run the build cell `dad5785b`, publish to dev, check, promote.
- **CDD dates for the undated database experiments (2026-11-19, STE; the port of the MS_ML change, user
  request): code and tests done. The page changes after a build with `IFACE_OVERWRITE: true` + publish.**
  Cause: `PX_DATES` (written one time on 2026-10-21 by `build_px_archive`) knows only the experiments of the
  last Dropbox build, and the database has no date, so `load_rds_fbx` skipped every newer database experiment
  (1,194 on 2026-11-19). New config `PX_DATES_FROM_CDD: true` (absent = false, so the synthetic test configs
  never call CDD) and `CDD_PX_PROTOCOL: 121861`. With the key on, `load_rds_fbx` also keeps a database
  experiment that `PX_DATES` does not date, when the CDD `Date` readout dates its (batch, plate) pair (the
  exact pair, then the `PwNN` plate in the name; `fn.fbx_dates` / `fn.cdd_pair_value` / `fn.cdd_px_sources`,
  the same helpers as MS_ML), and keeps the days in `DATA.CDD_DATES`. `combine_datasets` (rds) gives a plate
  that `PX_DATES` does not date the earliest CDD day of its experiments; a plate that `PX_DATES` dates keeps
  that date, and `PLATE_DATE_OVERRIDES` still wins. A new main-table experiment gets the formula MS score.
  **Real data** (counts only, without the measure table): 823 experiments get a CDD day, so the skipped
  database experiments drop from 1,194 to 371. The 823 sit on 21 plates: 1 that `PX_DATES` dates (it keeps
  its date) and 20 new ones (2026-08-18: 18 plates, 2026-10-07: 2; no plate has two days; 1 has VM / KO / MLN
  / Eval in its name). The newest plate day becomes 2026-10-07, but `SHOW_PLATE: ['validation 20261006']`
  keeps the default tick. The CDD `Date` is a batch date, not the screen day (corrected the same day; see the
  next item). **Tests:** 158 OK (new: `TestCddDates` ×4, and
  `TestRdsSource.test_cdd_dates_undated_experiment` with a fake CDD; `test_undated_experiment_skipped` still
  holds with the key off). Not needed here: the glues-plate bug that is open in MS_ML, because
  `_ensure_plate` fills the plate of a glues row from its contrast name.
- **Publication dates of the Px plates: what RDS, Dropbox and CDD hold (2026-11-19, STE; user question;
  read-only, counts only).** (1) **Dropbox** is the only source with publication dates: each `Data_Prototype` /
  `JSC_Demo` tranche folder is named by its export day, and its files arrived 0 to 3 days later (`20261006`:
  files of 2026-10-08/09). Dropbox stops at `20261006`; `tmp` is empty, and `dedup_20270724` is a copy of the
  2026-07-24 tranche. `PX_DATES` holds these days. (2) **RDS** has no date: no date or time column in any
  table, and `track_commit_timestamp` is off (Postgres 18.3), so `pg_xact_commit_timestamp` fails. Only the
  insert order is left: `px_fbx_report` came in 64 insert transactions (`xmin`), and the undated plates (the
  Pw189–Pw249 group, Pw230, 16 `…VD_WT` / `…VD_KO` plates) went in after the 2026-08-14 plates and before the
  2026-10-06 DG plates. (3) **CDD:** the `Date` readout (Text, required, added 2026-03-25) is a batch date that
  the upload files give a group of plates: 2026-05-19 (3,171 rows; every plate of the tranches 2026-06-16 to
  2026-07-14, 28 to 56 days before their export; the same day as the Dropbox folder `20260519_FBXOscreening`),
  2026-07-24 (2,831), 2025-07-31 (1,136 = every BMS row), 2026-08-18 (1,084), 2026-10-07 (883: the 2026-10-06
  tranche, one day after). Four 2026-08-12 plates and two 2026-08-14 plates carry 2026-08-18, after their
  export. The run dates are upload days (four runs on 2026-11-16 loaded 10,395 of the 10,973 rows again); the
  source file names carry a day (`20261007_SERAC_newscreening_CDDVault_updated.csv`, …). **So** no source gives
  the publication day of a plate that never reached Dropbox. The CDD batch date (2026-08-18 for the Pw2xx group)
  falls in the window of the RDS insert order, so those plates sort in the right place. A real date needs an
  upload timestamp in the database (a `created_at` column with `DEFAULT now()`, or `track_commit_timestamp =
  on`); it would date new uploads only.
- **Volcano gene search + PNG download (2026-11-04, STE): built and published from the notebook; the user
  checked it ("worked beautifully").** User requests: (2) a gene search under a click-pinned ligand that shows any gene on its volcanoes
  as if significant; (3) a download icon at the top right of each volcano. User choices: the hit look (red
  logfc < 0 / blue > 0 + name; hover = approx. logfc and p; "not measured" note); the pins stay across ligands
  and genes; PNG as shown (title, ring, pins); the extra data is OK. Facts (real `meas.parquet`, counts only):
  80.2 M rows, 9,074 contrasts, 13,265 distinct genes, median 8,394 rows per contrast; the page uses 7,171
  volcano images. Design: the base image rasterises the grey cloud, so the build writes one position file per
  image, `volcanoes_px/gpos/<hash>.<index id>.js` (uint8 axes x/y per gene of an only-growing index
  `gpos/genes.json`, 255 = not measured; ~35 KB each, ~250 MB in all), computed only for images without a
  file; the page loads a file by `<script>` only while a gene is pinned (`__VPOS__ = {id, genes, axrect, xlim}`).
  A plain plate-row has no vk (`pl[7]` empty), so the image→vk map comes from the render pass and
  `volcanoes_px/image_vk.json`, or `_volcano_image_vk` on a cached panel build. Config `VOLCANO_GENE_SEARCH`
  (default true). `prune_volcanoes.py` also deletes unused gpos files (local + S3; the box sync follows). PNG:
  canvas 1080 px + title, `saveBlob`; on `file://` the canvas is tainted, so the icon opens the image. Tests:
  `TestVolcanoGeneSearch` (positions = `_ring_frac` on rendered images within one quantum; index only grows;
  files written once), `TestRender.test_volcano_gene_search_files`, `TestPruneVolcanoes.test_prune_gene_search_files`.
  Headless Chrome, synthetic `tmp_vdir` build: the bar shows only after a ligand pin; the pinned focal gene's
  dot sits 0.51 px from its ring; pins stay on the next ligand; PNG 1080x1170 saved; no JS error.
- **Open: a redone experiment (analysis 2026-11-04, from the code of `load_rds_fbx`; no decision yet).** The
  page changes only after a build with `IFACE_OVERWRITE: true` + publish. A redo under the SAME contrast: the
  newest insert of each (contrast, gene, pg) row wins, so the volcano, hits, panel and report update; the
  data-keyed volcano + gpos files render again; `px_ms_score_glues` follows the newest insert per target.
  Limits: (1) a redo under a NEW contrast is skipped until `PX_DATES` dates it (since 2026-11-19, with
  `PX_DATES_FROM_CDD`, also when CDD dates its (batch, plate) pair), and the old one stays; (2) a
  redone glues (validation) experiment keeps the old FBX-export MS score of its hits (the formula runs on the
  main table only); (3) the per-row rule keeps old rows whose (gene, pg) the new run lacks (did not occur in
  the 336 past re-uploads: every row had its pair); (4) the plate date stays the `PX_DATES` date. Offered to
  the user: fix (2) with the formula on the glues rows; fix (3) after a count-only check of how a redo arrives.
- **Tabs "Explorer" | "Compound" (2026-11-12, STE): step 1 (tested targets) published by the user and checked
  ("works great"); step 2 (significant pairs, filter area, pages) checked by the user ("works fantastically");
  step 3 (Plates boxes primary / validation, devalidated box, structure popup) and the Targets 🔥 toggle built
  and tested; the user committed them (`1d1d27a`, "added hot target list"); the publish state is not known.**
  Both stay in one page under `/dev/Px_interface/` (a separate `/dev/Px_compound/` needs a new nginx location,
  S3 prefix, boot pull and publish target, and each tab click would parse the 108 MB `_data.js` again).
  - User decisions: rows = the tested targets of the validation reports, one per (Molecule-Batch ID, gene);
    columns Molecule-Batch ID, gene, Primary, WT, KO, MLN, BIND, UBI, Comment (config `COMPOUND_TABLE_COLUMNS`);
    status = a green tick or a red cross only (the "in process" hourglass will come from an RDS table later);
    Comment empty for now; tab names Explorer | Compound. Defaults (Claude, stated to the user): the table
    ignores the Explorer filters; an open row shows all volcanoes of the compound for the gene (all batches).
  - Facts (page data, counts only, 2026-11-12): 385,085 (gene, compound) hit pairs; 4,070 with a
    validation-plate row (146 compounds, 2,295 genes, mostly off-target genes); plates 254 primary, 23 WT, 28 KO,
    1 MLN, 5 BIND, 0 UBI; of 3,526 validation pairs with a primary row, 57 used another batch for the primary.
  - Build: `px.tested_target_pairs(rep on the validation plates, contrast -> batch id from compounds_df)` ->
    `IFACE_DIR/compound_table.parquet` (a fifth render input) -> `__COMPOUND_TABLE__ = {cols, rows}`. The page
    computes the status from the panel rows (Primary = `pl[10]`, any batch; a suffix = a validation plate, same
    batch), so a tick always has its volcano in the open row. Shared volcano code: `volcanoHtml`,
    `wireVolcanoes`, `wireVolSearch` (one per bar, shared `volPins`), `placeRings` / `refreshStems` over the page,
    `data-g` on each `.vwrap`; CSS `:is(#hover-img, #cmp-view)`. Tab bar `--tabh` 32 px moves the Explorer down;
    the DEV tag sits in the bar. Carry-over: a click-pinned compound opens in the tab (search + its rows for
    the pinned gene). `#Tab=Compound` opens the tab.
  - Checks: 152 tests OK (`test_compound_table`, `_checkpoint`, `_page`, `TestTestedTargetPairs`); headless on
    the `tmp_vdir` fixture (6 rows, 3 batches x 2 targets): carry-over (4 rows, 2 open), status 111000, 12
    volcanoes with rings, PNG icons and 2 search bars, a pin shows in all 3 bars and on all 12 volcanoes,
    search/sort/open/close, Escape keeps the Explorer pin, the link, production path without DEV; no JS error.
  - Step 2 (user request 2026-11-12): a filter area (Activity), all significant pairs, 100 rows per page. User
    choices: no batch-id change (a row without a batch id shows the compound id: 1,377 of 7,139 hit contrasts,
    287,772 hit plate rows; the FBX `srbnumber` holds it, shape SRB-9999999-999, but the build does not use it);
    Activity boxes start as in the Explorer (`ACTIVITY_DEFAULTS`); Rows boxes "tested targets" / "significant
    pairs" (replaced in step 3), tested targets first; significant = down only (the panel hits). Claude: Primary
    = any row on a primary-screen plate (any batch), else a primary-screen hit shows a cross; a row with no
    activity level in its data always shows (step 3: only the hits count).
  - Step 2 build: no new data; the page builds the rows from `__GENE_COMPOUNDS__` (batch key `pl[5] || t[0]`,
    a hit = `!pl[6]`) with bit masks; config `COMPOUND_TABLE_PAGE_SIZE: 100` -> `__COMPOUND_TABLE__.page`.
    Real data (local test page from the last build, timings/counts only, removed after): 373,970 rows; Low +
    Single 18,987 rows (190 pages); first open 0.9 s, +80 MB heap; a box, page or search change 16-40 ms; a
    first text sort 0.4-0.5 s, then about 30 ms; no JS error. Synthetic (`tmp_vdir`, page size 50): 1,143
    rows = a separate count; pages, Rows boxes, all/none, natural sort both ways, an open significant row,
    carry-over search "compound gene" with both batches open; 152 tests OK.
  - Row groups (user question 2026-11-12; `node` over the real `_data.js`, counts only): the Rows boxes are OR
    groups, and a status tick shows an experiment of the batch for the gene, not the group. Of 81 tested
    targets, 54 are also significant (46 on a validation plate, 8 on primary only), so "tested targets" off
    hides only 27. 3,993 other significant rows have a validation tick, each from a hit on a validation plate
    of that batch (KO+WT 2,765, KO 606, KO+MLN+WT 515, with BIND 104); the stem completion adds the sibling
    ticks. They come from 143 batches; 80 have no tested-target row (all have a batch id, none has a target on
    another batch: most likely an empty `target` in their reports, not checked). Claude proposed separate groups
    and a target mark; the user chose step 3 instead.
  - Step 3 (user decision 2026-11-12): Plates boxes `#cmp-prim` / `#cmp-val` (two boxes, not the Explorer
    Plates tree), both ticked at load; status columns unchanged; the structure image on hover over the
    Molecule-Batch ID (`#cmp-img`, the Explorer PNG, at most 320 x 240). Rules: a row is primary / validation
    when the batch has a hit on that plate kind; a tested target is always validation (also the 27 negative
    results, as the Explorer shows them). Activity counts only hits and tested-target experiments (`aP` / `aV`,
    `CT_NOLVL` = no level), not ride-along rows, as in `visPlates`. An open row shows only the plate rows of the
    ticked kinds: "validation" alone has no primary-screen lead (the Explorer adds it; the user asked for none).
    Real data (counts/timings only, test page removed): Low + Single both 17,919 (step 2 rule: 18,987), primary
    16,475, validation 1,501; all levels 373,970 / 370,194 / 4,074; no level 971; first open 0.9 s; a box
    change 37 ms; popup image 240 x 240; no JS error. Synthetic: page counts = a separate count (948 / 216 / 743;
    1,143 / 424 / 743; 11); open row both = primary lead + WT/MLN/KO, primary = 1 stacked, validation = WT/MLN/KO;
    152 tests OK.
  - Devalidated box (user request 2026-11-12): "Compounds: devalidated" (`#cmp-dv`), ticked at load (as the
    Explorer "FBXO31 independent" box); unticked hides the rows of the compounds in `__DEVALIDATED_COMPOUNDS__`
    (serac_df `Px_Ligase_dependent(yes/no)` = 0 with a target of interest). Real (counts only): 423 compounds,
    126,798 rows, 0 tested targets, 0 compounds also in the validated list; Low + Single both 17,919 -> 16,609;
    all levels 247,172 (primary 244,193, validation 3,269). Synthetic: page = a separate count (875; 1,048 /
    385 / 687); with an empty list the box does not show; no JS error; 152 tests OK.
  - Targets toggle (user request 2026-11-12): "Targets [all | 🔥]" at the end of the filter line, in the Explorer
    Display pill style (`.disp-toggle`, CSS shared with `#cmp-view`), with `|` dividers (`.disp-sep`) between the
    sections. "all" (the start) = no filter; "🔥" = only the rows whose gene is a hot target, so the hot targets
    and their compounds. Source: config `HOT_TARGETS` (the user added it), a CSV with `genes_ori` and `genes`;
    the build reads `genes` (89 genes, all upper case; 18 differ from `genes_ori`; 70 in the page against 54 for
    `genes_ori`), matches in any case (109 page genes hold lower case) and keeps the page genes ->
    `__HOT_TARGETS__`. Real (counts only, last build): 70 of 89 in the page, 69 with Compound rows, 0 tested
    targets; Low + Single 17,919 -> 204 rows (196 batches); all levels 3,941 rows (1,056 batches; primary 3,910,
    validation 38). Synthetic fixture CSV (`tests/make_synthetic.py`, with one lower-case name and one gene
    outside the panel): page = a separate count (948 -> 17; all levels 21 / 8 / 14, without devalidated 20);
    with an empty list the toggle and its divider do not show; no JS error; 153 tests OK. The count text now says
    "hidden by the filters".
  - Next for the user: re-run the params cell `056e1d60` (it reads the new `HOT_TARGETS` key), then the build
    cell `dad5785b` (no data reload: the build reads the CSV), publish to dev, check, promote.
- **Dev site on the same EC2 (user decision 2026-11-09: "yes to all", procedure A). LIVE: the user ran the
  `terraform apply`; seen 2026-11-12: production and dev both answer 401 without the password.** `https://advantedge.seracbio.com/dev/Px_interface/` from S3
  `dev/interfaces/` into `/var/www/webapp/dev/Px_interface/` (config `PUBLISH_DEV_URL/_S3_PREFIX/_WEBROOT`).
  - Publish (CLI `--output_dir <PUBLISH_DEV_URL>`, notebook cell `5b1e9c4a`) goes to dev only;
    `--output_dir <PUBLISH_URL>` stops the CLI. `publish_interface(..., promote=True)` (CLI `--promote`, notebook
    cell `c4e8a1d7` with `PROMOTE = False` so "Run All" never promotes) runs a dry-run `aws s3 sync` of the local
    build against the dev prefix, stops if it lists a file, then pushes to `interfaces/` and the prod folder.
    Reason: an S3-to-S3 copy from the cluster fails (object reads only through the VPC endpoint).
  - The EC2 sync first runs `curl https://127.0.0.1<path>` and stops unless it gets 401 (no password -> no copy).
  - **nginx before this change asked for the password only in `location /Px_interface/`: a file in another
    folder of `/var/www/webapp` showed without it.** The template now has `auth_basic` (and `index`) in the
    server block, plus `location /dev/Px_interface/` and a boot pull of `dev/interfaces/`.
  - DEV tag: `__DEV_PATH__` (the path of `PUBLISH_DEV_URL`); at `DOMContentLoaded` the page adds "DEV - " to the
    title and a fixed `#ifx-dev` tag, only under that path. `prune_volcanoes.py --target dev|prod` (default dev).
  - Checks: 148 tests OK (`test_dev_tag`, `test_promote`, `test_promote_refuses_changed_build`, new dev asserts);
    headless synthetic: title + 1 tag under `/dev/Px_interface/`, none under `/Px_interface/`; the new nginx
    block passes `nginx -t` on the live EC2 (temp folder, no change); live now: prod 401, dev 404; disk 2.9 of
    30 GB used, prod folder 751 MB. `terraform plan`: only `aws_instance.main` replaced (user_data), 1 add, 1 destroy.
  - After the apply (prod and dev 401: seen 2026-11-12): the first dev publish (uploads the full build to
    `dev/interfaces/`), check the page, then promote. Claude did not check the dev publish or the promote.
- **One "validation" dropdown in the Plates filter (2026-11-04, STE): built and published; the user checked
  it ("works").** User request: no dates for validation plates. All stems (real build: 28 stems, 57
  plates, before in 3 date blocks 2026-06-01 / 08-17 / 10-06) sit in one block, in plate-number order (user
  choice; `localeCompare` numeric). User choice: keep the date entries and add `validation` (no date) = all
  validation plates, in `SHOW_PLATE`/`--show_plate` (`resolve_plate_defaults`) and in `#Plate=` (`linkPlates`).
  `validation YYYYMMDD` still ticks the stems first dated then (the dropdown box shows partly ticked).
  Tests: `test_one_validation_block_wired` (replaces `test_validation_blocks_by_date_wired`),
  `TestResolvePlateDefaults.test_validation_ticks_all_validation_plates`, a line in `test_plate_link_wired`.
  Headless Chrome, synthetic `tmp_vdir` build: 1 block, 5 stems in order, `#Plate=validation` ticks all
  and no primary plate, no JS error. Page code + driver only: build with `IFACE_OVERWRITE: false`, publish.
- **Link key `#Other=false` (2026-10-27, STE): published with the later notebook builds (2026-11-03/04).**
  User request: a link that shows only the FBXO31-dependent genes. `Other=false` (also off/0/no; any case)
  hides the V-mode "other" genes as the "other" legend click does (`valCatShown.rest`, `setOtherHook` in the
  range block, the session `apply()`); with `FBXO31_INDEPENDENT_TICKED: false` only the dependent genes stay.
  `Other=true` shows them; the Link button writes `other=false` while hidden. V mode only (D ignores
  `valCatShown`); the `.iface` session does not save it. Test `TestRender.test_other_link_wired`. Headless
  Chrome, synthetic build: 0 "other" dots and the key dimmed with `#Other=false`, Link keeps it, `#Other=true`
  restores 281 dots, no JS error. The page code changes only: build with `IFACE_OVERWRITE: false`, publish,
  no prune.
- **The z axis fits the genes that show (2026-10-26, STE): built and published; the user checked it
  ("works fantastically well", 2026-10-27).** User request: the top of the MS axis sits a little above the highest gene that shows. Before,
  Plotly fit all 11,342 genes (top 218; EFNA1 211.7, NUDCD2 210.9, LOX 206.8), but the default view
  (validation 20261006) tops at about 93 (built page, scratchpad `page_zrange.py`, counts only). Code: JS
  `fitZ()` in the range block: range = `[R.z.min - pad*span, top + pad*span]`, top = the highest dot that shows
  (not `legendonly`) or shown pin; called by `applyRanges`, `redrawPins` (`fitZHook`) and the `plotly_restyle`
  handler; no dot -> autorange. `plot_3d_interface(z_fit_pad=)` -> `__RANGES__.zFitPad`; config
  `Z_FIT_PAD: 0.05` (`null` = all genes, as before). Tests `TestRender.test_z_fit_pad`,
  `TestFilterDefaults.test_z_fit_off_from_config`. Headless Chrome, synthetic build: the range is correct
  after load, ticks, the x slider, a pin (link and search box), the pins toggle and a D-mode legend hide; no
  JS error; no z value moves.
- **New association (y) of a gene dot (2026-10-26, STE): built and published (page 16:22); the user checked
  the page.** User decision: `px_ms_score_glues.associationscore` for a validation target, else the
  RDS `opentarget.associationscore` (the FBX MSSCORE exports and `px_fbx_msscore` via its join hold the same
  values: checked), else 0. Config `ASSOC_SOURCE: opentarget` (`ot_cache` = the old y, the max `OT_CACHE`
  overall_score; absent = `ot_cache`). Code: `px.gene_association`; `data.VAL_ASSOC` (rds: `px_ms_score_glues`;
  dropbox: the per-target MSSCORE `associationscore`); `data.OT_ASSOC` (read in `load_new_df` only with
  `opentarget`). The disease-area colours keep `OT_CACHE`; `MS_Prioritization` still filters on `OT_CACHE`.
  Real tables, no build: 11,014 of 11,343 interface genes get a value (329 at 0: multi-gene `;` groups and old or
  alias symbols), range 0.001-0.897, all 40 targets = their `px_ms_score_glues` value. Most dots move down
  (the value is lower than `OT_CACHE` for 10,080 of 10,553 genes).
- **Fixed (2026-10-26): the page showed no dots and no target filters after the new-score build.** Cause: one gene
  dot with no name. Rows with the symbol 'NA' read as missing, and with pandas 3 `astype(str)` keeps NaN (the old
  `groupby` dropped it), so `gene_ms_score` made a NaN gene. `__AREA_DATA__` then held `NaN`, which is not JSON:
  `JSON.parse` stopped the data script at payload 10 of 35, so the dots and the 24 later payloads (DepMap,
  confidence, LoF, validation categories) never loaded. Fix: `gene_ms_score` drops rows with no gene; `_jsp`
  (functions.py) writes with `allow_nan=False`, so such data now stops the build. Test
  `TestGeneMsScore.test_row_without_gene_dropped`; 136 tests OK. Check script: scratchpad `page_nan.py <interfaces dir>`
  (names the payloads that are not strict JSON). The user rebuilt and published (page 16:22): the page works.
- **New MS score (z) of a gene dot (2026-10-26, STE): built and published (page 16:22); the user checked it.**
  User decisions: (1) a validation target sits at its validation score (`px_ms_score_glues`, 40 targets, 11.6-100,
  KDM1B at 100); (2) other genes: the highest FBX score, else the April-May (legacy) score, else 0; an FBX score
  wins also where the legacy one is higher (3,946 genes, e.g. BCL6 FBX 76.6 vs legacy 263.2); (3) raw scale
  (0-212, no scaling); (4) re-analysed experiments use the database score (RDS formula, as before); (5) the MS
  slider filters each experiment by its own score (`pl[8]`, `msOk`, as since 2026-07-22) and the dot positions
  stay fixed; a validation target's hits and tested-target rows on its own validation plates carry its validation
  score (`px.validation_experiment_scores`); a primary reference plate keeps its own score. (A gene-only z test
  was in the code for a few hours: I misread the user's answer; the user asked for the per-experiment filter
  back the same day.) A tested-target row now opens its stem only inside the MS window. Code:
  `px.gene_ms_score` (get_iface; `iface_df.ms_source` + the hover name the source), `data.VAL_MSSCORE` (rds:
  `px_ms_score_glues`; dropbox: the per-target MSSCORE of a validation folder), `load_old_df` without the
  [0, 100] clip (it stops if df_raw still has p = 0 on a significant-down row). 132 tests OK. Checked: the 40 targets =
  the targets of the 151 validation contrasts, each measured on every contrast that names it, all 40 on the
  interface validation plates (12 have no significant-down own contrast). Headless Chrome on the synthetic
  build (per-experiment filter): no JS error, no dot moves, lower handle 5 -> 110 of 291 dots. User steps done:
  df_raw rebuilt, build + publish, `DFRAW_OVERWRITE: false` again, volcano prune applied.
- **RDS as the Px source (2026-10-21, STE): built, verified against the last build, and published (last
  publish 2026-10-26).** User
  decisions: `px-seracbio-prod` is the database (`seracbio-prod` is deleted); the plate dates come from
  `data/PX_dates.csv` until RDS has a datestamp (2026-11-19: CDD dates the experiments and the new plates that
  it lacks, `PX_DATES_FROM_CDD`); first reproduce the last build (only its experiments); on a
  conflict RDS wins. Code: config `PX_SOURCE` (`rds` | `dropbox`; the user set `rds` on 2026-10-22), `RDS_*`, `PX_DATES`,
  `PX_ARCHIVE_DIR`; `DATA.load_new_df` dispatches to `load_rds_fbx` / `load_dropbox_fbx`; `combine_datasets`
  takes the plate dates from `PX_DATES` in rds mode; `px.build_px_archive` (one time) writes `PX_DATES` +
  `data/px_archive/fbx_{measure,report,msscore}`; `fn.rds_query` (any SQL text; COPY CSV, read-only, verify-full, exact
  p-value parse; 2026-10-26) + `fn.rds_table` (one table), `fn.ms_score_rows`. Rules in rds mode: newest insert (max `id`) per row; the glues copy wins
  on a contrast in both tables; the MS score is the formula on the MAIN table only + the archived MSSCORE rows
  of every other experiment (a glues contrast keeps the score of an older FBX export, as in the last build).
  The two CDD Vault exports moved to `data/px_archive/`, so rds mode reads nothing from Dropbox. The RDS build
  of the interface inputs takes 12 min (Dropbox 20 min). Tests: 106 OK (`TestRdsTable`, `TestRdsSource` with a
  fake database built from the tmp_vdir exports, `TestExactPvalueParse`). **Verified:** the same 9,074
  experiments; R2, association, disease area and plate dates equal; every other difference is database data
  (log 2026-10-21, "Verified"). **Follow-ups:** (1) **decided (user, 2026-10-26): use the RDS copy** of the 27
  validation experiments (folder 20261006 (validation)) whose database copy agrees with no Dropbox file (one, on
  Pw166, is the old 07-24 analysis); the rds build already reads that copy, so no code change;
  (2) **closed (user, 2026-10-26: "it is all good, the cell was edited")**: no apply into
  `vignettes/RDS_extraction.ipynb`. The user works in `RDS_extraction.claude.ipynb`, which holds outputs now:
  read it only through `nb_edit.py checkout` (that writes `RDS_extraction.claude.claude.ipynb`). Its cells:
  ee23985d, 78044839, 5c1e7a90, the query cell eac4b03b (`fn.rds_query(SQL, ...)`), 5e4b6f85 (the 13 Dropbox FBX
  MSSCORE csv stacked into `fbx_ms`), 8f8f9afb (the legacy ms score `leg_ms`, 2026-10-26) and short user cells;
  (3) the user rebuilt from RDS on 2026-10-23 (`IFACE_OVERWRITE: true`); (4) the volcano cache is data-keyed
  since 2026-10-23 (fixed: 1,654 images were older than their data; the new bases are built and published);
  (5) validation volcanoes colour only the report targets (adjpval < 0.05), user decision (log 2026-10-23);
  (6) **volcano prune applied (2026-10-26, on user request, after the 16:22 build and publish):**
  `conda run -n ML python python/prune_volcanoes.py output/interfaces --s3 --apply` (local, then S3
  `delete_objects`, then the box `aws s3 sync --delete` of `volcanoes_px/` only). It deleted 9,382 unused of
  16,553 SVGs in each of the three places (local 341 MB); 7,171 remain in each, and a new dry run shows 0 unused
  and 0 missing. Run it again after a publish that changes volcano data (dry run first). It stops if S3/the box
  hold another `data.js`, or if the page is older than `python/functions.py`. The CLI loads all data again even with
  `IFACE_OVERWRITE: false`. The bucket denies object reads outside
  the VPC (`DenyObjectReadOutsideVpc`), so the script reads sizes from the listing; deleted files stay as old
  versions for `interface_noncurrent_days`. README "Publish the interface" has the AWS and Dropbox commands.
  `python/nb_edit.py` copied from ADME_ML, extended: `apply` inserts a cell that the live notebook lacks.
  Facts: log entry 2026-10-21.
- **The work runs on the cluster ("bizon") since 2026-10-19 (STE).** The cluster has no Dropbox client, so config
  `DROPBOX_BACKEND: rclone` streams the Dropbox paths with the MS_ML remote (`dropbox:`, team `root_namespace`)
  and path mapping. `load_params` binds `params.dbx` / `dbx_glob` / `dbx_push` (README "Dropbox access"; log
  entry 2026-10-19). A copy of `output/interfaces` to Dropbox (13,088 small files) hits the Dropbox write limit
  (`too_many_write_operations`, 2026-10-23); the README command now has `--checksum --transfers 32` (not tested).
  **Setup done (the 3 OPEN items of 2026-10-19; checked 2026-10-26, file presence and versions only):**
  `GENE_RESEARCH` = `data/20260623_10Kgenes_research.json` (present); `boto3` 1.43.94 in the `ML` env; `aws`,
  `terraform` 1.15.7 (same as the laptop) and the Session Manager plugin; `~/.aws`, `~/.serac_aws`,
  `~/.px_db_password`, `~/.px_db_dev_password`, `aws-vpn/backend.hcl` and `aws-vpn/terraform.tfvars` present.
  **CAUTION:** without `aws-vpn/terraform.tfvars`, `aws-vpn` uses its defaults, and 4 network defaults
  (`vpc_cidr`, `private_subnet_cidr`, `on_premises_cidr`, `allowed_cidr`) differ from the example values, so a
  plan can replace the VPC; without `~/.px_db_password` the RDS password falls back to `""`. `aws-rds/tfplan` is
  an old laptop plan (still on disk): never apply it. `aws-vpn/bootstrap` has its state on the laptop only (no
  state file on the cluster): do not run it on the cluster. The cluster reaches the AWS APIs and the Terraform
  registry, it is on the VPN path (resolves and reaches the box), and the S3 policy blocks only object reads
  from outside the VPC, so an upload from the cluster is allowed.
- **OPEN TO-DO (2026-10-05): security batch B on the AWS box** — step 3 (new login, bcrypt cost 05) done 2026-10-09;
  step 4 is in the template since 2026-11-09 (`fetch_param` runs `install -m 0600 /dev/null "$2"` first) and went
  live with the dev-site EC2 replacement (seen 2026-11-12); left: optional `limit_req` (5) and per-person logins (6). Details: log entry "Signals agent handoff: SSM and password
  hardening for Px" (2026-10-05).
- **CANCELLED (user decision, 2026-10-26): S3 item 3, the move to SSO + MFA** (plan: 2026-09-23 entry). The user:
  the shared 1Password password plus the VPN into the VPC is enough. Items 1 + 2 (old versions expire after 7
  days; object reads only through the S3 gateway endpoint) are live (checked 2026-10-12). The CLI keeps the IAM
  user's long-lived key. Status summary: log entry 2026-10-12.
- **Architecture doc:** [`docs/INTERFACE.md`](../docs/INTERFACE.md) — full map of how the build fits together
- **Data-transform doc:** [`docs/data_transform.md`](../docs/data_transform.md) — how `measure`/`mscore`/`report` (+ `df_raw`/`MS`/FBX) are derived from the raw files
  (pipeline → `plot_3d_interface` → volcano cache → `_INTERFACE_INJECT` JS → the JS↔Python `__X__` contract +
  invariants). Created 2026-07-21 from a multi-agent audit; read it before non-trivial interface edits.
- **Audit + simplification pass (2026-07-21, multi-agent):** `functions.py` **7023→6048 lines (−14%)**.
  - **Dead code deleted** (verified zero callers): `plot_target_3d`, `_HOVER_INJECT`, `_build_gene_patents_html_map`,
    `plot_volcano_significant`, `load_fbx_tranche` (+ its `FBX_DFRAW_COLS`/`FBX_MS_COLS`). The legacy patents panel
    is gone for good — live target links come via `__GENE_RESEARCH__` (`renderResearch`).
  - **Simplifications** (~16, behaviour-preserving): dedup'd heavy computes in `combine_datasets`/`get_iface`,
    `_dep0/_dep1` in `get_de_validated`, module-level `_fbx_csv`, `PRIORITY_DISEASE_AREAS` constant + assert,
    `BMS_C`→config, `_uc2mbid` hoist, area_order set membership, single `_hover_text`, removed unused `import hashlib`.
  - **Correctness fixes:** stem-trace `_ext` now matches the render/`ring_pos` extension; `recompute_volcanoes` /
    `floor_zero_pvalues_and_refresh_volcanoes` gained `plate_validation_suffixes` so they salt validation volcanoes
    `v2` (previously refreshing a WT/MLN/KO volcano was a silent no-op); JS activity filter uses `!pl[3]` (Python
    injects `''`, not `undefined`, for missing activity).
  - **Perf/size:** injected coords rounded to 4dp (smaller `_data.js`); slider drags coalesced to one `applyRanges`
    per animation frame (`scheduleApply`); shared `saveBlob` helper for CSV/session export.
  - **Not done (opt-in, need browser QA):** `renderChipBox`/stem-grouping dedup + single-pass `applyRanges`.
  - All 18 tests green throughout. NOTE: JS changes are static-checked only (no headless browser in this env) —
    hard-refresh + eyeball after rebuild.
- **Volcano render dedup (2026-07-24).** The volcano body (grey cloud + significant points + axes) depends
  only on the experiment (`uniquecontrast`), not the focal gene, but was re-rendered once per
  `(gene, experiment)` cell — the dominant build cost (~10 CPU-s/image; the run was ETA ~80 min for 14.8k
  cells at ~2.9/s on 30 workers, fully CPU-bound). Now the **base is rendered once per unique experiment**
  (`_volcano_base_svg` → `(svg, geom)`) and each focal gene's **ring+label is overlaid by string injection**
  (`_apply_ring`, position computed analytically) — no matplotlib per gene. Synthetic fixture: 2,338 cells →
  **320 base renders**; overlay ~6.8k/s. Base switched to a **fixed axes rectangle** (`_VOLCANO_AXRECT`)
  instead of `bbox_inches='tight'` so images are `size_px`-square and the axis→image mapping is closed-form
  (also ~2× faster savefig). Cache salt bumped `''`/`'v2'` → **`'g2'`/`'g2v'`** (validation), so old
  tight-bbox images regenerate uniformly on next build (cheap now). `_volcano_svg_string` kept as a
  base+ring composition for single-shot callers. Also fixed a latent double-`<title>` bug (SubElement +
  insert added the same node twice). 26 tests green (4 new `TestVolcanoDedup`). Remaining ideas from the
  perf triage (not done): vectorised sig scatter is now in the base; browser-side ring overlay not needed.
- **Overlay writes parallelised + `NJOBS` config knob (2026-07-24).** After the base dedup, the tail cost
  was writing ~75k tiny SVGs to `/mnt/c` (WSL2 9p, ~25ms/file, serial → ~37/s, ETA ~33 min). File writes
  release the GIL, so the overlay+write now runs on a **ThreadPool** (`min(64, n_jobs*2)`) — threads share
  the in-memory bases (no IPC); `custom`/`ring_pos` mutation stays on the main thread. Added **`NJOBS`** to
  `config.yaml` (`0`→auto `CPU-2`, positive→exact; this box has 32 CPUs→30); `build_interface` resolves it
  via `resolve_n_jobs()` and passes `volcano_n_jobs`, which also drives the write pool. The only
  multiprocessing on the build path is the volcano render — RF/`function_enrichment_all` are legacy (uncalled),
  `recompute_volcanoes`/`floor_*` are manual utils keeping their own `n_jobs`. For a *much* bigger win the
  volcano dir could live on local ext4 instead of `/mnt/c` (offered, not done).
- **Build memory reduction (2026-07-24).** MEASURE is ~47.7M rows; the build was peaking ~30 GB (into swap).
  Fixes: **(1)** `combine_datasets` frees `FBX_MEASURE` before the section-1 concat and `del`s the `fbx_std`/`dr_std`
  intermediates right after, then frees `FBX_MSSCORE/REPORT`+`MS` at the end; `get_iface` frees `df_raw` at its end —
  all gated by **`FREE_UPSTREAM`** (config; default off so tests/inspection keep the frames). `self.measure/mscore/report`
  are KEPT (the notebook still exports them to `Px_MEASURE/MSCORE/REPORT.parquet`). **(2)** `meas` (the render source /
  `meas.parquet`) slimmed to 6 cols `[uniquecontrast, genes, plate, logfc, pvalue, significant]` — halves the second
  47M-row frame; `pvalue` stays float64 (float32 underflows `-log10(p)`). **(3)** The volcano-render dedup was itself a
  hog: `base_by_vk`'s `geom['xy']` stored EVERY measured gene's position per experiment (~10k) though `_apply_ring` only
  needs the **focal** genes (~16/exp). Now the driver passes `focal_by_vk` to `_volcano_base_svg(focal_genes=)` so `geom['xy']`
  keeps only focal genes (~500× smaller `base_by_vk`); the per-experiment `sub_cache` is `del`'d before the write fan-out.
  `Px_MEASURE.parquet` is unaffected (that's `self.measure`, full 11 cols — only `meas` was slimmed).
- **Build memory reduction, round 2 (2026-07-24).** After round 1 the *`get_iface`* build still peaked ~28 GB
  (the two `molecule_batch_id`/`Silent-activity` prints mark the spot). Two more fixes, both always-on:
  **(4)** `combine_datasets` now downcasts the repeated string columns `[genes, uniquecontrast, plate, compound,
  pg, source]` of `measure/mscore/report` to **`category`** (int codes + one copy of each value vs a Python `str`
  per cell over 47.7M rows) — ~10× smaller `self.measure`, a smaller `meas` copy, and smaller parquet exports.
  Round-trips through parquet (verified) and is transparent to groupby/isin/`.str`/merge. **(5)** the validation-
  stem `_measured` set in `get_iface` was `set(zip(meas['genes'], meas['uniquecontrast']))` over all ~47.7M rows
  (~3–4 GB of tuples) though the completion loop only queries **validation-plate** contrasts — now scoped to
  `rep`'s val-plate `uniquecontrast`s first (tiny). Stem-trace count unchanged (1,904/199 on the fixture), all
  24 pipeline+render tests green.
- **Build memory reduction, round 3 (2026-08-13).** The EM_S tranche grew combined MEASURE to ~65M rows
  and the build went into swap again. Root realisation: `self.measure`/`mscore`/`report` were held resident
  through all of `get_iface` **and** the render solely to feed the cell-6 parquet export — which was
  **commented out** — while the render only ever uses `meas`. Fix (Phase 1): under `FREE_UPSTREAM`,
  `get_iface` now frees `self.measure` right after `meas` is built (its last use is the p-value floor) and
  frees `mscore`/`report` after their derivations (`ms_gene`/`ms_per_uc`/`rep`), so the ~65M-row frame no
  longer coexists with `meas`. The optional export moved to `combine_datasets` behind **`EXPORT_COMBINED`**
  (default off, `PX_PARQUET_DIR`) — writes the three parquet dumps while the frames are complete, then they
  can be freed. Guarded by `TestMemoryFreeing` (frames None after get_iface, render still builds, export
  written). **Also (same round):** two full-`meas` groupbys in the completion/primary passes were building
  frame-sized objects to serve a handful of rows — `_mean_logfc` (completion) grouped all ~65M (gene,uc)
  pairs though only the ~2.7k `_add` rows use it → scoped to the `_add` experiments; and the primary attach's
  `_pm`/`_prim_logfc`/`_prim_measured` covered *all non-validation* contrasts (≈60M-entry Series + 60M-tuple
  set) though the loop only queries the **validation genes** → scoped `_pm` to `_val_genes`. Same trap as the
  earlier `_measured` scoping; counts unchanged (1,158 completion / 726 pairs; 24+709 primary on the fixture).
  Phase 2 (batch the render's `volcano_source` from `meas.parquet` per-experiment) and Phase 3 (stream the
  combine union) remain **not yet done** — pending a re-measure of the new peak.
- **FBX export column drift — silent tranche drop (2026-08-13).** A tranche's `FBX_MEASURE` had its key
  column exported as **`contrastunique`** instead of **`uniquecontrast`** (the `20260813` tranche, 75 `EM_S…`
  plates). On `pd.concat` across tranches the mismatched name became all-NaN `uniquecontrast`, so every one
  of those rows failed the `uc2compound` map → dropped from `compounds_df` with **no error**: the plates got
  a correct date via the (properly-named) `FBX_REPORT` and showed in `plate2date`/`meas`, but appeared
  **nowhere** in the interface (max date stuck at the previous tranche). Symptom to watch for: a new tranche's
  plates missing from the interface though its date shows. Diagnosis: compare `FBX_MEASURE` headers across
  tranches (`pd.read_csv(f, nrows=0).columns`) or check `meas`'s `uniquecontrast` null-rate per plate. **Fix
  applied: renamed the column in the CSV header in place** (14-byte swap, `contrastunique`↔`uniquecontrast`
  are same length, data untouched). Considered a code-side alias-normalise on load but chose the data fix.
- **Primary-screen volcano attached to validation stems (2026-07-24).** For a validation-plate hit
  (e.g. an ARG1 hit on WT+KO), the interface now also shows that compound's **broad
  primary-screen volcano** and links the gene across `primary → WT → MLN → KO` on hover. `get_iface`
  adds a pass after stem-completion: for each validation `(gene, compound)`, pick the compound's
  non-validation contrast where the gene has the **highest MS score** (tie-break strongest/most-negative
  logfc); flag an existing hit row `is_primary=True` in place, else add a ride-along row. Note MS score
  is absent on the `df_raw` broad side, so in practice the logfc tie-break decides. Plate-row schema
  gained **`pl[10]` = is_primary** and `pl[7]` (contrast id, previously validation-only) is now set for
  primary rows too, so `stem_trace` picks them up automatically. Client: `buildVolcanoHtml` prepends the
  primary as the stem's **left-most `.vcell`** (labelled "primary screen", `.vprimary`); `visPlates`
  shows it whenever its stem is visible (bypassing its own dated-plate tick), else falls back to a
  stacked volcano. Tested (data-level `is_primary` flag + render-level `pl[10]`/`STEM_TRACE`); fixture
  gained a deterministic Pw00 primary hit for SRB-0000006/G_00000. 26 tests green. **Visually verified in
  headless chromium** (CDP recipe below): the stem renders `[primary screen | WT | MLN | KO]` with the
  primary leftmost + blue "primary screen" label, and the hover-trace polyline links G_00000 across all
  four (horizontal across primary/WT/MLN, dropping to KO where it's not significant). The primary also
  attaches to *each* of a compound's stems (Pw10 + Pw11 both showed it). A gene **not significant** in the
  primary still shows its **location** (ring) there — same `pl[9]`/placeRings path as the KO completion cells.
- **Base-dedup cache invalidation for grown focal sets (2026-07-24).** Bug found while adding the above:
  the volcano base-dedup skipped re-rendering a cached `vk` (`vk not in positions`), so **primary-screen
  genes newly attached to an already-cached base never got a ring position** — on a *rebuild over an
  existing `volcanoes_px`*, the non-significant primary genes' locations silently went missing (493/709 on
  the stale synthetic cache; **709/709 on a clean build**). Fix: `render_vks` now also re-renders a `vk`
  when its focal set isn't a subset of the cached `positions[vk]` keys, and `_write_base` records **every**
  focal gene (measured → `[fx,fy]`, absent-here → `null`) so the subset check terminates (no perpetual
  re-render — verified: rebuild re-renders only the grown vks, a 2nd rebuild renders 0). **Consequence:
  rebuilding on real data will re-render the experiments whose focal set grew (the newly-attached primary
  genes) — you do NOT need to clear `volcanoes_px`.** Guarded by `test_nonsignificant_primary_shows_location`.
- **Opt-in compound-PNG refresh (2026-07-24).** Thumbnails are served from `SRB_PNG_DIR` (real CDD
  structures; RDKit only fills gaps — last real build: 11,015/11,015 from the library, 0 rdkit). New
  `DATA.download_cdd_pngs(params)` refreshes that dir from CDD Vault, reusing the `~/CDD_Vault_API`
  downloader (already on `sys.path` alongside `get_df`) — `make_session` + `list_molecules_in_search`
  + `download_all`, no subprocess (2026-12-05: CDD removed the saved-search route; the listing is now
  `/molecules?names=` for the library compounds without a PNG, and `CDD_SEARCH` is gone; see "Where we are now"). Gated by **`UPDATE_PNGS`** (default false = no-op); config keys
  `CDD_VAULT` (7108), `CDD_SEARCH` (23196193 = SRB library), `CDD_TOKEN_FILE` (`~/.cdd_token`); output
  = `SRB_PNG_DIR`. Resume-safe (skips existing → normal runs fetch only new compounds); filenames
  `SRB-XXXXXXX.png` (prefix kept, `strip_prefix=False`) = exactly what `_build_thumb` looks up. Tested
  (no-op + mocked-call, no network). PNGs stay local; only the token leaves.
- **Base-render loky closure bug (2026-07-24).** The base-dedup path (`if _sig and _external`) dispatched
  `delayed(_render_base)(vk)` where `_render_base` was a **closure over `sub_cache`** (the ~meas-sized dict of
  ALL experiments). loky pickles the dispatched callable to every worker, so it shipped the whole dict ~per
  worker → swap explosion + ~26 s/vol (memory-thrash, not render). Fixed to dispatch the module-level
  `_volcano_base_worker` with each per-experiment subframe as an **explicit arg** (evaluated in the parent),
  mirroring the correct fallback path; `del sub_cache` right after. **Rule: never `delayed()` a closure that
  captures a large frame — pass the slice as an arg.**
- **Volcano base-dedup + client-drawn ring (2026-07-24).** The baked-ring model wrote one SVG per
  `(gene, experiment)` — 75,780 files / **6.5 GB** on real data, each embedding its own copy of the
  (raster-heavy) grey cloud, ~19× duplicated across a shared experiment. Killer for Dropbox sync. Now:
  **one base SVG per experiment** (`_volcano_base_cache_fname`, salt `b1`; the base has no ring), and
  the focal-gene **ring + label are drawn client-side** (`placeRings`/`volEl`/`ringFor` + `.vringsvg`
  overlay) at `pl[9] = [fx, fy]` — the closed-form ring fraction (`_ring_frac`) injected per plate-row.
  `positions.json` = `{vk: {gene:[fx,fy]}}` persists positions so a rebuild with cached bases fills
  `pl[9]` without re-rendering. `stem_trace` now reads `pl[9]` from `custom` (cache-independent; no more
  `ring_pos.json` dependency). Result: **75,780 → ~4,056 files, 6.5 GB → ~350 MB (~19×)**; synthetic
  2,338 cells → 320 bases. Visuals unchanged (ring + tooltips preserved), lazy-loaded, `file://`-safe.
  29 tests green (+`test_volcano_base_dedup`); headless-Chromium load shows no JS errors. `Px_MEASURE`
  etc. unaffected. NOTE: old `g2`/`g2v` per-gene files are ignored — delete `volcanoes_px/` before the
  next build so only the ~4k `b1` bases remain. Client ring is static-checked + math-verified; hard-refresh
  + eyeball the actual overlay after rebuild.
- **Shared y-max per validation stem (2026-08-14).** So a stem's volcanoes are visually comparable, all
  volcanoes in one stem — a compound's WT/MLN/KO/BIND conditions **plus its attached primary-screen
  volcano** — render on **one shared y-axis max** = the stem's tallest `-log10 p`. Server-side by
  necessity: the y-scale is baked into the external base SVG (points + axis ticks) **and** the client
  ring fractions (`geom['ymax']` in `_ring_frac`), so a client-only rescale would desync the rings and
  misrender the ticks (confirmed by reading the render path — the base is an external `<object>`, not
  reachable/rescalable from JS). `_stem_shared_ymax(compounds_df, vsrc, suffixes)` returns `{vk: ymax}`
  for only the volcanoes scaled **up** — the tallest keeps auto-scale, so **only the rescaled stem
  volcanoes get a new cache name (`_volcano_base_cache_fname(…, ymax=)`) and re-render**; every standalone
  volcano is untouched (no re-render). The override threads `_volcano_base_worker` →
  `_volcano_base_svg(ymax_override=)` (never below the data's own max), so points/axis/rings stay
  consistent. Only PATH 1 (`if _sig and _external`, the real interface) applies it; the non-external /
  non-significant `else` fallback stays auto. End-to-end verified: stem `SRB-0000006/Pw10`'s KO/MLN/WT
  auto-scale to different y-maxes but share **6.3** with the override. Tested by `TestStemSharedYmax`
  (grouping + skips-tallest + `_volcano_base_svg` honours the override).
- Extracted from `MS_ML` (2026-06-23) so the interface lives on its own. The engine
  `python/functions.py` is the **whole** MS_ML module (carries some unused ML/signature/cytotox
  helpers); the driver is `vignettes/MS_Interface.ipynb`. `Rdkit_tools`/`Statistics_tools` imports
  were dropped (they were unused); `get_df` still comes from the sibling `CDD_Vault_API` repo via
  `sys.path` → `~/CDD_Vault_API/python`.

## Compound prioritization / selection reconciliation — `vignettes/MS_Prioritization.ipynb` (2026-07-22)
Notebook to reproduce the interface's compound selection outside the browser and produce a deliverable table.
- **Changed 2026-10-26:** with config `ASSOC_SOURCE: opentarget` the interface's y-axis is `px_ms_score_glues` >
  RDS `opentarget` (see "Where we are now"); this notebook still filters on `OT_CACHE`, so it no longer matches.
  **KEY GOTCHA — the interface's association (y) axis is the OpenTargets `overall_score` per gene
  (`OT_CACHE`, max per gene), NOT `mscore['association_score']`** (one value per gene from the RDS `opentarget`
  table, lower than OT for most genes, and empty on the legacy rows: log 2026-10-26). This was the whole reconciliation blocker. At `ms_score>10 & assoc>0.6`: 5,127 genes clear ms>10;
  adding assoc>0.6 gives **839 genes via `mscore.association_score`** vs **1,723 via OT** (the interface uses OT).
- **`mscore` is now PER-COMPOUND (2026-07-23):** `combine_datasets` no longer collapses to the best compound per
  (gene,plate) — it keeps **one row per (genes, uniquecontrast)** (FBX wins on shared uc, noisy plates dropped, df_raw
  significant rows for non-FBX uc). The old `.sort_values('ms_score').groupby(['genes','plate']).first()` was dropped.
  **The 3D dot z = `mscore.groupby('genes')['ms_score'].max()`** (per-gene max) — unchanged positions, since max-of-
  per-compound = max-of-best-per-plate. `compounds_df.ms_score` is now sourced straight from `mscore` (single source of
  truth), so the slider filters each experiment by the SAME official score the position is derived from — no more
  per-uc-vs-per-plate inconsistency. Real-data caveat: ~7/8332 genes shift z *up* slightly (where df_raw beat FBX on a
  shared gene-plate — previously suppressed by the collapse); everything else identical. **To use per-compound `mscore`
  in the reconcile notebook, regenerate `Px_MSCORE.parquet`** via the `output.mscore.to_parquet(...)` cell in
  MS_Interface.ipynb (else the notebook keeps loading the old collapsed file). Compounds =
  significant-down hits from `measure` (`significant==1 & logfc<0`), non-noisy plates (`Plate12/15/23` dropped),
  compound in `serac_df`, `activity != 'Silent'`, one per (gene,compound,plate). Reproduces ≈2,252 compounds for
  the MS>10 & assoc>0.6 & Single+Low view (2,297 before the drop-plates + serac-library filters close the gap).
- **`USE_MAX_MS` toggle** (reconcile cell): max>ctf (gene set = "any plate clears ctf", interface behaviour) vs
  as-is per (gene,plate) — same gene set, but as-is is stricter on hits (a hit counts only on the plate where the
  gene actually cleared the ctf) → fewer compounds.
- **Deliverable table (pptx):** `## making the deliverable table:` cell builds a 3×6 grid — rows = MS ctf {5,10,20},
  cols = 3 activity groups {Single / +Low / +Medium(11-25)} × assoc ctf {0.6,0.7} — of distinct **NEW** compounds
  (not in `val_cmps`, `compound_no ≥ 6400`) meeting each threshold, and emits a styled `python-pptx` table (blue/
  purple/orange group headers, thick black group separators) to `GTLOCAL/Claude_ppt/YYYYMMDD_Px_selection_deliverable.pptx`.
  Uses `USE_MAX_MS=False`. `compound_no` = int of `compound.replace('SRB-','')`. `python-pptx==1.0.2` added to requirements.

## How it runs
- Launch Jupyter from the **repo root**; cell 0 `%cd ../.` sets cwd so `import python.functions` resolves.
- `IFACE_OVERWRITE=True` rebuilds the four render inputs (`iface_df`, `compounds_df`, `meas`,
  `plate2date`) from source tables + FBX tranches and saves them to `IFACE_DIR`; `False` loads them
  and renders only (fast). The notebook writes under `OUTPUT_DIR` (`output`, the CLI default; 2026-10-19).

## Command-line build (`python/Px_interface.py`) — complete port (2026-06-30)
Full `.py` port of the notebook so the interface rebuilds from the CLI without running cells. Runs
end-to-end (data → combine → iface → render) and is verified on the synthetic fixture.
Run: `python python/Px_interface.py --config config/config.yaml --output_dir <dir>`.
- `--config` (default `config/config.yaml`); `--output_dir` (default `output`) is the base for the
  HTML + volcanoes (`<output_dir>/interfaces/…`). The script self-locates repo root (`sys.path` +
  `os.chdir`) so it works from any cwd. **`--output_dir <PUBLISH_URL>`** (2026-10-01) builds in
  `PUBLISH_STAGE_DIR` and then publishes to S3 and the EC2 (see the 2026-10-01 publish log entry).
- **`PARAMS(config_path)`** → `load_params()` reads the YAML and sets every key as an attribute
  (`params.DFRAW_PATH`, …), then `setup_dropbox()` binds `params.dbx` / `dbx_glob` / `dbx_push` (2026-10-19);
  returns `self`. A `SimpleNamespace` params in a test needs `dbx=lambda p: p` for the methods that read sources.
- **`DATA()`** — methods take `params`, store on `self`, return None: `load_chemical_lib_df` (serac_df:
  CDD pull if `CHEMLIB_OVERWRITE` else cached csv; yes/no→1/0/NaN), `download_cdd_pngs` (MAIN calls it
  after the library load since 2026-10-01; no-op unless `UPDATE_PNGS`), `load_old_df` (df_raw + ms_score +
  df_ms; MS; with `DFRAW_OVERWRITE` it first calls `build_old_df`, added 2026-10-01), `load_new_df` (FBX MEASURE/MSSCORE/REPORT auto-discovered tranches, target2R2_df,
  uc2compound; `TRANCHE_CSVS` = one csv listing per tranche folder, since 2026-10-19), `get_contaminants_and_controls` (control_compounds, contaminants), `get_gene_research`
  (gene_research list).
- **`OUTPUT()`** — methods take `(data, params)`: `combine_datasets` (§0.3: measure/mscore/report +
  plate2date; FBX source-of-truth on shared keys), `get_de_validated` (validated/devalidated
  targets+compounds from serac_df Px_Ligase_dependent), `get_iface` (builds/saves the four render inputs
  iface_df/compounds_df/meas/plate2date to `IFACE_DIR`; `IFACE_OVERWRITE=False` loads + frees heavy
  frames; keeps only compounds present in serac_df), `build_interface(data, params, output_dir)` (calls
  `fn.plot_3d_interface`, writes HTML + volcanoes + thumbnails under `output_dir`, caches panels.json).
- Convention: classes in CLASSES section; MAIN wires params→data→output. Method bodies use `self.*` /
  `data.*` / `params.*` — no bare globals (that's the #1 porting bug when moving a cell in).
- **Notebook debugging:** the notebook's params cell now does `from python.Px_interface import PARAMS,
  DATA, OUTPUT` (+ plain `CONFIG` / `OUTPUT_DIR` vars, no argparse — `parse_args()` breaks under Jupyter)
  and steps through the same classes, with `%autoreload 2` picking up edits to `Px_interface.py`.

## Test fixture — `tests/make_synthetic.py` → `tmp/` (2026-06-30)
Fast synthetic dataset mirroring the real schema (fake `C_`/`G_`/`PG_` ids, public SMILES `CCO`; built
from real **headers only**) so the whole DATA + combine flow runs in ~1.3s vs the 24.6M-row real df_raw.
`python tests/make_synthetic.py` writes `tmp/` and a **minimal leak-free `tmp/config.yaml`** (only the
keys the pipeline reads, relative paths — no real Dropbox paths or control compound ids): df_raw/MS
parquet, gene_sar.csv, 2 FBX tranches, chemlib (`SRB-#######` compounds, `CCO` smiles) + 5 proteomics
source csvs, contaminants.csv, gene_research.json, ot_cache.parquet, pharma_patent/bms_genes csvs.
Compounds use real `SRB-` format so `get_iface`'s `startswith('SRB-')` filter passes. `tmp/` is gitignored
— regenerate after a clone/reboot. Full run incl. render (~20s):
`python python/Px_interface.py --config tmp/config.yaml --output_dir tmp/out`. Synthetic
`df_raw.uniquecontrast` is now **plate-specific** (`{mbid}.{plate}_vs_DMSO`, matching the FBX
convention) so a compound tested on several plates keeps one row per plate — needed for the shared-stem
validation plates (`Pw10WT/MLN/KO`, `Pw11WT/KO`) to all survive combine. Known fidelity gaps (fine for
structure tests): FBX/df_raw uniquecontrasts are disjoint so the MEASURE/REPORT source-of-truth dedup
path isn't exercised (MS-SCORE's (gene,plate) dedup is); interface plates use the **MSPlate** namespace
while FBX plates use `Pw{ti}{p}` (disjoint → `__PLATE_DEFAULTS__` filters to `[]` on synthetic; real
data shares the namespace); no real PNGs so thumbnails are RDKit-rendered from `CCO`.

## Interface conventions (the render engine)
- **Loading screen (2026-10-06):** `_LOADING_INJECT` (spinner + "Loading the Px interface…") goes in right
  after `<body>`, before `plotly.min.js` and the inline `Plotly.newPlot`, so it paints first and covers the raw
  first render. A `window` "load" listener at the end of `_INTERFACE_INJECT` removes it after Plotly sends no
  `plotly_afterplot` for 300 ms. Keep start-up redraws finite (a redraw loop keeps the screen up). Test:
  `test_loading_screen_first`.
- **Axes:** x = R2 (SAR predictability, full-genome), y = OpenTargets association, z = MS score.
  Dots = one per gene over the mscore universe; missing R2 / association → 0.0 (still plotted).
- **FBX ingest is auto-discovered:** every date-named subdir (`YYYYMMDD…`) of `FBX_DIR` holding
  `*FBX_<KIND>*.csv` is a tranche; plate dates come from the **folder name**. Drop a new folder in +
  one `IFACE_OVERWRITE=True` rebuild — no config/code edits. (Replaced the old `FBX_BATCHES` list +
  `_FBX_DATE` dict.)
  - **Missing-kind tranches tolerated (2026-08-14):** a tranche need not carry all three kinds —
    a **validation-only** drop-in ships MEASURE + REPORT but **no MSSCORE** (its MS scores were
    computed in an earlier tranche). `_fbx_csv` now returns `None` when a kind is absent (was
    `next(...)` → `StopIteration` crash), and `_load_fbx` skips those tranches for that kind, printing
    `> note: no FBX_<KIND> in N tranche(s), skipped: …` so a *genuinely* missing file isn't swallowed
    silently. Discovery still keys on FBX_REPORT, so every tranche must have REPORT. Diagnosed on the
    `20260817` tranche (MEASURE+REPORT only). Tested by `TestValidationOnlyTranche`.
  - **Missing `plate` column reconstructed (2026-08-14):** the same `20260817` validation tranche also
    ships **no `plate` column** in MEASURE/REPORT (its REPORT is minimal: `uniquecontrast, srbnumber,
    condition, target`) — the plate is embedded in the contrast instead:
    `SRB…_vs_SRB…_complement_Pw144VM_BIND` → `Pw144VMBIND` (stem+condition, the `Pw###VM{WT,MLN,KO,BIND}`
    convention). `_plate_from_uc` parses it and `_ensure_plate` fills a missing/NaN `plate` from the
    contrast (existing values untouched), applied to FBX_MEASURE/REPORT in `load_new_df` and in the
    `plate2date` loop (which now reads the whole small REPORT, not `usecols=['plate']` — that was the
    `ValueError: Usecols do not match columns … ['plate']` crash). Real-data check: MEASURE 100%
    (398,523 rows), REPORT 48/49 reconstructed → 5 stems (`Pw105/122/144/177/193 VM`) × `{WT,KO,BIND}`.
    **`BIND` added to `VALIDATION_PLATE_SUFFIXES`** (now `WT/MLN/KO/BIND`) so those form validation stems.
    Note some stems (e.g. `Pw105VM`) **collide** with the earlier 2026-06-01 tranche's plates → the
    duplicate-tranche rule below restamps them to 2026-08-17. Tested by `TestPlateReconstruction`.
  - **⚠️ Duplicate-tranche gotcha (2026-08-13):** `plate2date` is built by `dict.update()` over the
    **sorted** tranches, so if two date folders hold the **same plate names**, the *later* folder wins
    the date and the earlier date **vanishes entirely** from the interface (its plates are all restamped).
    Diagnosed live: `20260812` and `20260814` were identical copies of the same 5 plates
    (`Pw222/223/226/227/255`) → no `2026-08-12` ever appeared, and those rows were also loaded twice
    (mostly absorbed by the mscore/compounds de-dups, but wasted RAM). **Fix is at the data layer** —
    don't keep two date folders with the same plates. (User removed the duplicate folder manually.)
    Now guarded by `TestDuplicateTrancheDate` (last-tranche-wins on shared plate names).
  - **`VALIDATION_DIR` (2026-10-09, user decisions):** validation exports live outside `FBX_DIR`, in
    `.../AdvantEidge Platform/JSC_Demo/<YYYYMMDD>/` (files `*_REPORT.csv`, `*_MEASURE.csv`, optional per-target
    `*_MSSCORE.csv`; no `FBX_` prefix, a 9-digit typo date in the names, no `plate` column). `load_new_df` reads
    them as tranches (`VAL_TRANCHES`, merged into `FBX_TRANCHES` by folder date; a validation folder sorts after an
    FBX folder of the same date). `_fbx_csv` now matches `_<KIND>` (FBX_ prefix optional). **Rules:** (1) a
    validation folder dates only plates with NO date yet (`combine_datasets`), so re-runs and primary-screen
    references keep their first date; FBX tranches keep last-wins. A global first-wins was rejected: it moves 5
    current plates (Pw50/63/64 to 2026-04-29, Pw105VM WT/KO to 2026-06-01) and splits the Pw105VM stem. (2) A
    contrast in several tranches keeps only the NEWEST tranche's rows (all three FBX tables; read newest-first
    with a seen-set). (3) An MSSCORE without `uniquecontrast` is skipped with a note. (4) A row with no plate
    in the file or the name is dropped at load with a note (it crashed `_stem_shared_ymax`: float plate).
    (5) The Plates filter showed one "validation <date>" block per date (a stem under its earliest plate
    date) until 2026-11-04; now ONE "validation" block (see "Where we are now"). Keep `Data_Prototype/20260817` in place: it gives the …VM plates 2026-08-17 (FBX last-wins over the
    2026-06-01 Pw105VM WT/KO); without it they keep 2026-06-01. Tests: `TestValidationDir` (7) +
    `test_validation_blocks_by_date_wired`; fixture `make_synthetic.add_validation_dir`.
- **`plate_dates=` →** Plates filter renders **nested-by-date** (collapsible per-date sub-blocks,
  tri-state parents). **`plate_defaults=`** (list of plates) starts only those ticked; the driver
  passes whatever `resolve_plate_defaults(plate2date, SHOW_PLATE)` selects so the default view opens
  on the chosen date(s).
- **`SHOW_PLATE` config / `--show_plate` CLI (2026-08-13):** pick which plate **date(s)** open
  default-ticked in the Plates filter. Config `SHOW_PLATE: [20260812, 20260813]` (list of YYYYMMDD),
  or CLI `--show_plate "20260812, 20260813"` which **overrides** the config. Empty/absent → the
  single **latest** date only (previous behaviour). `resolve_plate_defaults()` (in `Px_interface.py`,
  beside `resolve_n_jobs`) normalises YYYYMMDD → the `YYYY-MM-DD` form `plate2date` stores and returns
  `(plates_to_tick, dates_selected)`. Unit-tested by `TestResolvePlateDefaults`.
  **2026-10-09 (STE):** an entry names a block of the Plates filter. `YYYYMMDD` ticks the date block only, so it
  never ticks a validation plate. `validation YYYYMMDD` ticks every stem of that validation block (a stem is in
  the block of its earliest plate date, as the JS groups it). `resolve_plate_defaults` takes
  `VALIDATION_PLATE_SUFFIXES` and returns the block labels. Tests: 2 more in `TestResolvePlateDefaults`, and
  `TestFilterDefaults` (4).
- **`FBXO31_INDEPENDENT_TICKED` config (2026-08-14):** default tick state of the target-validation
  filter's "FBXO31 independent" box. `false` → interface opens with only "FBXO31 dependent" ticked
  (independent genes hidden on load, still toggle-able); `true`/absent → both ticked (previous
  behaviour). Driver-level: `build_interface` maps it to `plot_3d_interface(validation_defaults=)`
  (`None` when true, `['FBXO31 dependent']` when false) → injected `__VALIDATION_DEFAULTS__` (`null`
  vs the dependent-only list). Only the **target** filter; the compound-validation filter is untouched.
  Unit-tested by `TestFbxo31IndependentTicked`.
- **`ACTIVITY_DEFAULTS` / `DEPMAP_DEFAULTS` / `CONF_DEFAULTS` / `LOF_DEFAULTS` config (2026-10-09, STE):** the
  boxes that start ticked in the Activity, DepMap dependency, Confidence and LoF benefit filters. Before, the
  build had them as fixed values; an absent key still gives those values (`[Single, Low]`,
  `[Selective, Non-essential]`, `[High, Med]`, `[Yes]`). An empty list ticks all boxes: `build_interface` passes
  `[] or None`, because an injected `[]` is truthy in JS and unticks every box.
- **`LABELS_ON` config (2026-10-09, STE):** the Labels eye toggle state on load. `true`/absent → all labels (as
  before); `false` → only FBXO31-dependent and pinned genes keep labels. Path: `plot_3d_interface(labels_default_on=)`
  → `__LABELS_DEFAULT_ON__` → JS `hideOtherLabels` + the `.off` icon class at init. Test:
  `TestFilterDefaults.test_labels_toggle_off_from_config`.
- **`VALIDATED_TARGET_FILE` config (2026-08-14):** optional override for the validated
  (FBXO31-dependent) target list. A path to a comma/whitespace-delimited gene file (e.g.
  `data/validated.txt`) **replaces** `self.validated_targets` at the end of `get_de_validated`
  (genes upper-cased + deduped, split on `[,\s]+`); empty/absent keeps the CDD-derived list. This is
  the single source of the "dependent" set, so it drives V-mode purple colouring, the Target-validation
  filter, and the dependent-on-top / Labels behaviours. Unit-tested by `test_validated_target_file_override`.
- **Val-legend follows the target tickbox (2026-08-14):** in V mode, each validation legend key now
  tracks its **Target-validation** tickbox — `syncValLegendFromTicks()` sets the proxy trace's
  `showlegend` from `tickedVal` (`dependent`↔`valLabelYes`, `independent`↔`valLabelNo`; `rest`/"other"
  has no box → always shown). So unticking "FBXO31 independent" **removes** the orange key (not just
  dims it, unlike the legend-click `valCatShown` path); re-ticking restores it. Wired via a new optional
  `onChange` arg to `buildGroup` (called before the redraw) and also fired on V/D switch, session load,
  and init (so `FBXO31_INDEPENDENT_TICKED=false` opens with the key already absent). Verified via headless
  CDP: proxies `[true,true,true]`→`[true,false,true]`→`[true,true,true]`, legend names drop the middle key.
- **Labels eye toggle + FBXO31-dependent-on-top (2026-08-14):** two DISPLAY-row additions (both
  client-only, in `functions.py`).
  - **Labels toggle** (`#label-toggle`, open/closed-eye SVG): flips a `hideOtherLabels` flag; when on,
    `refreshLabels()` skips every gene whose `valCatOf` ≠ `"dependent"` (pinned genes always keep
    labels), so only FBXO31-dependent labels remain. Just a `scene.annotations` rebuild, no data
    re-layout. **2026-10-09 (STE):** config `LABELS_ON` sets the state on load (`false` → eye shut,
    `hideOtherLabels` true). Absent → on, as before.
  - **Leader-line declutter (2D + labels-off, added 2026-08-14):** `declutterLabels()` spreads the
    dependent labels so they don't overlap and draws a short arrow from each moved label to its dot.
    Key facts established via CDP: **gl3d scene annotations are real DOM** (`text.annotation-text`, in
    `g.annotation-text-g`), gl3d **honours `ax`/`ay`** (text moved 386→315px for `ay:-80`) and **draws
    the arrow** (element class is `annotation-arrow-g`, *not* `.annotation-arrow`). Algorithm: measure
    each rendered label box (`getBoundingClientRect` — note **DOMRect is `.width`/`.height`, not
    `.w`/`.h`**, the bug that first made it a no-op), estimate each dot's screen pos, greedily walk
    top-to-bottom pushing any label overlapping an already-placed one (same x column) below it, then
    relayout with `showarrow`+pixel `ay`. Runs one frame after the paint (boxes must exist) and on 2D
    pan. **2D-only** (3D reprojects each rotation). CDP-verified: 45 clustered dependent labels →
    overlapping pairs **15→0**, 18 labels displaced, arrows render; toggling labels back on clears them.
  - **Dependent-on-top**: in the **2D orthographic** view the camera looks down the x (SAR) axis, so
    a point's x sets only its **depth**, not its on-screen y/z. `applyRanges` (`_depthX`) pushes the
    *plotted* x of dependent genes to just past `R.x.max` → their full circles render in front of every
    other dot. Plotted copy only (`fx` + ring underlay); `o.x`/mask/hover/labels keep the real x. **3D
    shows the SAR axis, so no bump there** (a rotatable scene has no stable "on top"); `setMode` re-runs
    `recolor3d` to apply/drop the bump on 2D↔3D switch. Verified via headless CDP on the synthetic
    render: 6 dependent genes bumped to x=0.63 (>0.60 max) in 2D, bump gone in 3D, labels drop 290→6
    when the eye is toggled, no JS errors.
- **Validation plates (2026-07-17):** plates whose name ends in a configured suffix — param
  `plate_validation_suffixes=('WT','MLN','KO')` on `plot_3d_interface`, injected as
  `__VALIDATION_SUFFIXES__` — are pulled out of their date groups into a **dedicated "validation"
  sub-block** (rendered **first/at the top**, gold-accented header + a `border-bottom` rule
  (`.pf-validation`) separating it from the dated plates; same `.pf-date` structure so the tri-state
  parent + collapse work for free). **One checkbox per stem (2026-07-20, supersedes the earlier
  per-condition side-by-side checkboxes):** `validationBlock()` renders a single `.pf-stem` box per
  stem (name minus the WT/MLN/KO suffix, e.g. `Pw10WT/Pw10MLN/Pw10KO` → stem `Pw10`), labelled
  `Pw10  WT/MLN/KO`; its `data-plates` lists the member plates ordered WT→MLN→KO. Ticking a stem
  toggles ALL its member plates in `ticked` (change handler resolves a box to plates via `platesOf`;
  `syncStems()` derives each stem box's checked/indeterminate from members; `syncPlateUIHook` re-syncs
  on session load since stem boxes have no `value=`). They **start UNticked** unless `plate_defaults` lists
  them (2026-10-09: JS init is `ticked[p] = plateDefaults ? listed : !isValidationPlate(p)`; Python lists them
  only for a `SHOW_PLATE` entry `validation <date>`). Shared helpers
  `valStemOf`/`valSufOf`/`valRank`/`validationGroups` (defined once near `isValidationPlate`) are used
  by both the filter and the volcano panel.
- **Grouped WT/MLN/KO volcanoes on gene hover (2026-07-20).** The per-condition "side by side" now
  lives in the **volcano panel**: `buildVolcanoHtml` splits a compound's visible plate-rows into
  validation (grouped by stem → one `.vstem` flex row per stem, conditions side by side in WT/MLN/KO
  order, each volcano highlighting the gene) vs dated (stacked as before; CSS `.vstem`/`.vstem-lab`).
  **Volcanoes only show after a gene is CLICKED (2026-07-21).** Hover just opens the compound panel; the
  `plotly_hover` handler no longer auto-shows any volcano (the old `cellHasValidation` auto-show + helper
  were removed). Once a gene is clicked (panel `pinned`), hovering a compound row shows that compound's
  grouped volcanoes (`row` `mouseover` → `showVolcano`, gated on `pinned`); the panel widens (max 96vw,
  `.vstem` scrolls if needed). Multiple compounds: paged via the existing ◀▶ (one compound at a time).
  **Fixed 2026-10-23 (user report):** the panel is fixed to the right and grows to the LEFT when the volcanoes
  open; the cells (flex-start) moved with the left edge (198 px in a headless-Chrome test), so the pointer landed
  on another compound, and the row `mouseout` closed the peek. Now `.row` = `width: fit-content; margin-left:
  auto` (cells stay put) and the peek closes on `box` `mouseleave` (the pointer can go into the volcanoes).
  Checked with scratchpad `hover_test.py` (stdlib CDP client, Chrome 134 on the cluster, port 19222; the
  `ML` env has no `websockets`; turn off the cache with `Network.setCacheDisabled`): 0 px move, each cell
  shows its own volcanoes, at 1920x1080 and 1366x768. Test `TestRender.test_compound_peek_stays_under_the_pointer`.
  - **Clicked gene → green ring (2026-07-21).** Clicking a dot sets `clickedGene = currentGene`; the ring
    underlay paints that gene's ring `CLICK_RING` (`#2ca02c`) instead of its category/`#333` colour, in both
    the area underlay (`applyRanges`) and the pin underlay (`buildPinTrace`). `plotly_click` defers
    `recolor3d` via `setTimeout(…,0)` (a synchronous `Plotly.redraw` inside the click dispatch re-enters and
    hangs); `unpin` clears `clickedGene` + repaints (sync is safe — it fires from the close button / Esc).
  - **Hover-any-gene trace across a stem's volcanoes (2026-07-20).** In a WT/MLN/KO stem, **hovering any
    significant-down gene point** draws a polyline connecting that gene's position across the stem's
    conditions (incl. where it's no longer significant — e.g. suppressed in WT, gone in KO), like a slope
    chart. It is **hover-driven** (no always-on line) and works for **every** significant-down gene in the
    panel, not just the compound's focal gene. Data: `__STEM_TRACE__[vk][gene] = [fx, fy, aspect, isHit]`
    for every validation contrast `vk` — positions **reused from `ring_pos`** (no re-render; every
    significant-down gene is already a focal gene of its own volcano via `compounds_df`+completion, so its
    ring position in each condition exists). Built in `plot_3d_interface` by iterating `custom` +
    `ring_pos`; each validation plate-row carries its `vk` at index 7 so the JS maps a cell → contrast.
    **Runs on BOTH the fresh-render AND the panels-cache path (fix 2026-07-20):** the build was previously
    inside the `panels is None` (rebuild) branch, so `IFACE_OVERWRITE=false` (panels loaded from cache)
    skipped it and shipped an empty `__STEM_TRACE__` → gene-linking silently disabled. It now lives after
    both branches, reusing the `ring_pos.json` the cache branch already loads, so linking survives cache
    re-runs. Regression test: build twice (overwrite then `IFACE_OVERWRITE=false`) → same 1,904 positions. JS: `placeHotspots`
    lays invisible `.vhot` targets over each `isHit` gene point (positioned via the `<object>` rect +
    injected `(fx,fy)` + letterbox math — works http AND `file://`, no `contentDocument`); `traceGene`
    draws the `<polyline>` + per-point markers + gene label into the `.vstem-trace` overlay; re-placed on
    `showVolcano` + `<object>` load + delayed passes + resize. The per-volcano `#tgt-ring` marker / ring
    `<path>` bbox-centre (parsed from the serialised SVG, no extra draw) still feeds `ring_pos`; `ring_pos`
    is persisted to `volcanoes_px/ring_pos.json` for cached re-runs. `__RING_POS__` (the old focal-only
    always-on line) is superseded by `__STEM_TRACE__`. **Cache (SELECTIVE — important):** the on-disk
    volcano cache is keyed by identity, not content. `_volcano_cache_fname(..., version=...)` salts the key
    ONLY for validation-plate volcanoes (`version='v2'`), so on the trace-line change ONLY those re-render
    while every other volcano keeps its original (unsalted) filename → cache hit. This matters at scale: a
    global bump would re-render ALL volcanoes (real data ≈ 67k → ~4.5 h); the selective salt re-renders
    only the validation subset. `_task_ver` derives validation-ness from the plate at `custom[g][ei][3][pi][0]`
    via `plate_validation_suffixes`; `ring_pos` (and thus `__STEM_TRACE__`) is recorded only for `_val_fns`
    (validation filenames) so the injected map stays small. `ring_pos.json` persists it for cached re-runs.
    QA both `file://` + `http.server`.
    **Volcano-render perf:** `build_interface` sets `volcano_n_jobs = os.cpu_count()-2` (was hardcoded 16);
    combined with the no-extra-draw ring extraction, a cold validation render is ~3-4× faster. The dense
    non-significant cloud (all ~8k genes) rasterised per volcano is the remaining per-volcano cost.
  - Synthetic fixture: validation plates `Pw10{WT,MLN,KO}` + `Pw11{WT,KO}` (MSPlate namespace);
  the **deterministic case** (updated 2026-07-20 for stem completion) forces compound `SRB-0000006` /
  gene `G_00000` to be a significant down-hit on `Pw10WT/Pw10MLN/Pw11WT`, measured-but-NOT-significant
  on `Pw10KO` (logfc 0.20), and drops all `SRB-0000006 × Pw11KO` rows (compound never run there).
  Validation-plate experiments are made non-`Silent` (line-359 drop) so hits always render. Note:
  interface plates = the **MSPlate** namespace, NOT the FBX `plate` column —
  disjoint in the fixture, so `__PLATE_DEFAULTS__` filters to `[]` there (known gap; real data shares
  the namespace). Fixture `df_raw.uniquecontrast` is plate-specific so a compound's plates all survive.
- **Validation-target rows (2026-10-12, STE).** The panel lists a compound for a gene only where the gene is
  a significant-down hit (plus the stem completion and the primary attach below). Thus a validation
  experiment whose target gene was not significant in any condition did not show (STAT2: 4 of its 10 target
  contrasts showed). Now `combine_datasets` keeps the REPORT `target` column (only validation exports have it:
  JSC_Demo and `Data_Prototype/20260817`), and `get_iface` adds `validation_target_rows`: one row per (target
  gene, contrast) with no row yet and the gene measured, at its mean logfc, `is_target=True` +
  `is_completion=True`. `target` is split on `;` (up to 3 genes), so one compound shows for each gene. The key
  is the contrast, so both batches of a compound show (the build never drops a batch:
  `keep_latest_batch_per_compound` in functions.py is not used by the interface). Client: plate-row `pl[11]`;
  `visPlates` lets a target row on a ticked plate open its stem; `geneHasVisibleCompound` counts it. Shared
  `_ride_along()` in `get_iface` now enriches the completion, target and primary-attach rows. Tests:
  `TestValidationTargetRows` (2), 4 more in `TestValidationDir`; fixture batch 002 on `Pw22VD`.
- **Validation-stem completion (2026-07-20).** A `(gene,compound)` is a hit only where it is
  significant-down, so a gene significant in one condition of a stem (e.g. WT) but not another (KO)
  would have no KO volcano — breaking the side-by-side comparison. `get_iface` now **completes stems**:
  for each significant hit on a validation plate, it adds the stem's OTHER conditions **where the
  compound was actually run** (contrast exists in `report`) **and** the gene was measured (`meas`),
  pulling the gene's real (non-significant) logfc from the full MEASURE. Conditions where the compound
  was never run are omitted (no fabricated volcano). Added rows carry `is_completion=True`
  (new `compounds_df` column); the volcano render already rings the target gene regardless of
  significance (`_volcano_svg_string`), so the gene shows in the insignificant grey cloud.
  Threading: suffix rule from `config.VALIDATION_PLATE_SUFFIXES` (default `[WT,MLN,KO]`, also passed to
  `plot_3d_interface` as `plate_validation_suffixes`); the flag rides as plate-row **index 6** (`pl[6]`).
  JS: completion rows **ride along** their significant sibling — `visPlates` includes a completion row
  iff its plate is ticked AND its stem has a visible real hit (bypassing the activity filter so an
  off-activity KO still appears); `geneHasVisibleCompound`/`collectExport` **skip** completion rows
  (they are display-only context, not hits/exports); `buildVolcanoHtml` tags them `.vcomp` + a
  `.vns` "not significant" label. Verified end-to-end (`test_validation_stem_completion` + headless
  CDP): `Pw10` shows WT/MLN hits + a KO "not significant" cell; `Pw11` shows WT only (KO omitted).
- **How to read a Compound tab row (2026-12-01, STE; user-confirmed on one row of the dev build; no gene,
  compound or plate named, user request).** An open (batch, gene) row can show three volcanoes:
  - Primary: a primary-screen plate where the gene is a significant down hit. This gives the ✓ in the Primary
    column (any batch). The primary attach puts it first when the gene also has a validation-plate hit.
  - WT: a validation plate where the gene is a significant down hit.
  - KO: the KO plate of the same validation set. It shows only beside the WT hit (stem completion,
    `is_completion`): the gene is measured there, but it is not a hit.
  The report columns (WT, KO_1, KO_2, BIND_1, BIND_2, UBI, SHARED, Next step, Comment) go on a row only when
  `px_fbx_glues_report` names its gene in `target` / `target_` (`tested_target_pairs`). Without that gene the row
  is a hit row, and its report cells stay empty, also when the report rows of the batch say YES. The checked row:
  the KO and WT report rows of its batch are in RDS with WT / KO_1 / KO_2 = YES and an empty `target_`; the KO
  measurements are in `px_fbx_glues` (about 8,100 genes, the gene included); the local archive has none. The old
  Dropbox export of 2026-10-06 names two target genes for both experiments, so the table lost them (part of the
  77 experiments in "Where we are now"; on 2026-12-02 the table holds none of its experiments). The `rds` build
  does not read the Dropbox validation exports. Two first
  readings that were wrong: the validation plates come from RDS, not from Dropbox; the primary hit is on a
  primary-screen plate, not on a plate of the validation set.
- **gene research** is sourced from `config.GENE_RESEARCH` (whole-genome ~10K-gene JSON) and
  **filtered to plotted genes** before injection (`__GENE_RESEARCH__`) to bound the payload; the
  build prints `[gene_research] kept/total — MB injected`.
- **Per-gene patents / DepMap card removed from the Px interface (2026-07-20).** The `#hover-patents`
  side-card (gene + "DepMap ↗" link + patents table / "no patent entries") was **never fed data** in
  `plot_3d_interface` (`build_interface` doesn't pass `gene_patents_df`), so it always rendered an empty
  slim card — removed from `_INTERFACE_INJECT` (HTML/CSS/JS) and its `__GENE_PATENTS__`/`__DEPMAP_URL__`
  injection + `gene_patents_df`/`gene_patents_top_n`/`depmap_url_template` params dropped from
  `plot_3d_interface`. The separate `plot_target_3d` still has its own patents panel (untouched), and the
  `_build_gene_patents_html_map` helper remains for it. Don't re-add it to the Px interface.
- **PIN/HIDE** (top filter section, collapsible): search+autocomplete over genes & compounds; a
  **Selector** (orange) pins, a **Hide** (red) hides. Pinning a compound pins its target genes;
  hiding a **gene** drops its dot, hiding a **compound** drops only that compound (gates at
  `cmpAllowed`), its target genes stay. Hide supersedes pin. Click-to-select on the plot/panel.
  - **Pins are ALWAYS shown, shape encodes selection state (2026-07-17, reverses the 2026-06-30
    filter-gating):** a pinned gene renders (dot/label/count) regardless of whether it has a compound
    on the ticked plates/activities — the overlay now uses `shownPinSet()` (= `effectivePinSet()` gated
    only by the master toggle), and `visiblePinSet()` was removed. Per-point `marker.symbol` on the
    overlay: **circle** when the pin has a visible compound (`geneHasVisibleCompound` true — looks like a
    normal in-selection dot), **diamond/losange** when it doesn't. `applyRanges` still repaints the
    overlay (`buildPinTraceHook`) on every filter change so the shape flips live as plates/activities
    are ticked. Pin outline matched to the area dots (`line #333/1`).
  - **Master "★ pinned (N)" toggle:** a single HTML checkbox (`#pin-toggle`) docked just below the Plotly
    legend — positioned from the legend's `getBoundingClientRect()` via `placePinToggle` (re-run on
    resize + `plotly_afterplot`; falls back top-right if no legend). Enables/disables the whole pinned
    overlay (`showPins`) without unpinning (chips stay). The overlay trace is `showlegend=False` (the
    toggle is the single control; a native key would misrepresent the mixed circle/diamond shapes).
    Persisted in `.iface` session (`showPins`) and the URL hash (`sp=0` when off).
  - **Solo / "only pinned" view (2026-07-20):** **double-clicking** `#pin-toggle` sets `soloPins` — the
    3D/2D scatter then shows **only the pinned genes**, hiding all others (mirrors Plotly's
    legend-double-click-to-isolate). Implemented in `applyRanges`: when `soloPins`, a point's mask is
    `!!shownPinSet()[gene]` (all sliders/plate/activity/target filters bypassed) instead of the normal
    filter chain, so every pin shows and nothing else does. Double-click again to restore. The toggle
    goes gold (`.solo`) with a "· only" suffix (`#pin-toggle-solo`); auto-exits (and re-filters) when the
    last pin is removed. `redrawPins` re-runs `recolor3d` on solo enter/refresh/exit (pin/unpin during
    solo re-filters the area traces). Persisted in session (`soloPins`) and hash (`so=1`). Verified
    headless (CDP): in solo the area traces collapse to exactly the pinned set; restore returns to the
    prior filtered view.
- **Compound-validation filter** (COMPOUND FILTERS): FBXO31 dependent/independent tickboxes keyed to
  `validated_compounds`/`devalidated_compounds`; mirror of the target-centric Validation filter.
- **Session save/load** (SESSION subsection): `.iface` JSON captures pins, hides, all filter
  tickboxes, the 3 range sliders, 2D/3D mode + camera; Load restores them faithfully.
- **Shareable deep-link (URL hash, 2026-07-01):** the **Link** button in the SESSION subsection copies
  a URL whose hash carries plates + pinned/hidden genes & compounds
  (`#p=Pw50,Pw63&pg=…&pc=…&hg=…&hc=…`); opening such a URL reproduces that view on load. Reuses the
  session `apply()` (a hash is just a partial session in the URL); a `p=` list means *exact* plate view
  (only listed plates ticked). Hash chosen over query/path so it never hits the server (no round-trip,
  stays out of access logs). Clipboard needs a secure context (HTTPS/localhost); else the URL is shown
  in the note. Aimed at the planned FastAPI/EC2 webapp so `seracbio.com/…#p=…` links share a view.
  **Plate links (2026-10-12, STE):** `#Plate=20261006` (keys ignore case; `Plate=`/`Plates=` = `p=`). An entry
  follows the `SHOW_PLATE` rule (JS `linkPlates`): a date = the date block, `validation<date>` = the validation
  block, other = a plate name. No match → the default plates stay, and `#sess-note` names the misses. A key the
  hash omits keeps its state. `hashchange` applies a new hash in an open tab; Link uses `history.replaceState`. **2026-12-03:** an entry is
  trimmed and a plate name matches in any case; a link with a matched plate sets `sess.cmpPlates` (the Compound tab
  "Explorer plates" box) unless it holds `cp=0`; the Link button writes `cp=0` when that box is off.
  **Labels link (2026-10-12, STE):** `#Labels=false` (also `off`/`0`/`no`) starts the eye shut, `true` opens it;
  it wins over `LABELS_ON`. Session `apply()` → `setLabelsHook` (declared beside `hideOtherLabels`, BEFORE the
  Labels block assigns it: a later `var … = function(){}` would reset it). Link writes `labels=` only when the
  eye differs from the config default.
- **Download selection** → CSV (`Batch Molecule-Batch ID, genes, Plate, Activity`); batch id from
  `molecule_batch_id`, reconstructed from `uniquecontrast` (`split('_vs_')[0]`, dots→dashes) for
  experiments absent from `df_raw` (the `…WT/KO/Eval` plates).
- **Filter panel** fixed `width: 415px` (a `position:fixed` overlay, top-left) so chip boxes wrap
  (3 compound chips per row). Labels: `labelMax` floor 800, sampled evenly across the MS range (not
  top-N) so they spread across the cloud.
- **Default view is 2D + plot in a bounded box next to the panel (2026-07-06, redone 2026-07-13):** the Axes
  toggle starts on **2D** (`seg2d active` + an on-load `setMode(true)` via `initTwoD`). The plot is **pinned by
  CSS to a fixed box** immediately to the right of the filter panel and above the range panel —
  `.plotly-graph-div { position:fixed; left:455px; right:8px; top:8px; bottom:205px }` — and Plotly (responsive)
  fills that box. `CAM2D` is orthographic with **`eye/center z=-0.40`** — looking slightly below centre lifts
  the plot's **top to align with the panel top** (viewport-independent, so it holds on any screen). **`fitBox`**
  (run by `initTwoD` on load, on the 2D toggle, + on every window `resize`) calls `Plotly.Plots.resize` and, via
  one relayout: (a) **square domain** `scene.domain.x=[0, fx]`, `fx=min(1, h/w)` — left-aligns the plot in the
  box next to the panel; (b) **`aspectmode='manual', aspectratio={x:1,y:1.15,z:1.15}`**; (c) **camera pan** —
  `camera.eye/center.y = pan` slides the data cube **left toward the panel** (see below); and (d) **legend
  tracks the data's right edge**: `legend.x = min(fx*0.90 − pan*0.30 + 0.02, (w−235)/w)` (xanchor left) — the
  `−pan*0.30` follows the data as the pan shifts it, the `(w−235)/w` cap keeps the legend text on-screen; the
  default `legend.x≈1.02` sits off the wide div and vanishes. **Why the pan is the key lever (2026-07-14):** the
  gl3d scene reserves a large *internal* left margin (the vertical "MS score" title strip) that domain/aspect
  tricks CANNOT remove — so the data floats ~200px from the panel by default. Only a **camera pan** moves the
  data cube itself (safely clipped at the panel edge by the CSS box — the old "pan drifts into panel" failure
  was pre-box). The pan is **height-adaptive**: `pan = clamp((h−640)*0.0007, −0.05, 0.12)` — tall boxes have a
  wider gl3d margin so we pan more (tight left); short boxes have almost none, so we nudge *right* (negative) to
  keep the title from clipping. Result on 1912×1018: panel→plot ≈56px, plot→legend ≈133px (was ~210 / ~240).
  Removing the old `×1.10` on `fx` was also part of the fix — it *added* horizontal centring pad that pushed the
  plot away. **Aspect/pan are safe ONLY because the CSS box bounds the plot.** So: box bounds size; pan+domain do
  horizontal tightness; camera-z does vertical position. The camera relayout is applied **only when 2D is
  active** (else a resize in 3D would clobber the turntable camera). Verified 1912×1018, 1920×800, 1366×768,
  2560×1330. **Known edge case:** 2560×**1030** (ultra-wide monitor + unusually short window) clips the title —
  that geometry has a near-zero gl3d left margin; realistic ultra-wide (2560×1330) is fine.
  **Why the box, not domain/aspect/camera tuning:** the plot is `responsive:true` (fills the window), so a
  fixed `scene.aspectratio` (tried 1.45) made it too **tall** and it overflowed short viewports (0-tick below
  the fold, only "50" visible) — exactly the bug reported. Hand-tuned domain/camera/aspect only looked right at
  the one window size they were tuned at. The CSS box decouples the plot from window size entirely. Also learned:
  **orthographic zoom ignores camera distance** (`eye.x`), and `scene.aspectmode:'manual'` frame geometry is
  data-range-independent (0-100 vs 0-212 MS render identically). **Do not use `margin.l`** to clear the panel —
  it squeezes the scene and clips the vertical axis. Session/hash loads still override the 2D/3D mode.
- **Gene colour V/D toggle (2026-07-20):** a second pill (`#color-toggle`) sits **on the same Display row** as the
  Axes 2D/3D pill, separated by a `|` (`.disp-sep`), and switches how genes are coloured. **V (validation, default)**
  = per-gene by FBXO31 status, each drawn as a **dark ring + light fill** (like the reference volcano circles):
  **purple** dependent (fill `#B98BD6` / ring `#7B2D8E`), **orange** independent (fill `#F2B366` / ring `#D07C1A`),
  **light blue** other (fill `#B3D4E6` / ring `#6BA3C7`). **D (disease)** = the original per-area colours (each
  Scatter3d trace's fixed `disease_area` colour, solid + `#333` ring). Colours from `VALIDATION_COLORS`
  (Px_interface `build_interface`) → `validation_colors` param → `__VALIDATION_COLORS__`; default via
  `color_mode_default='V'` → `__COLOR_MODE_DEFAULT__`. **No re-render** — recolouring rides `recolor3d`
  (`applyRanges`): in V each area trace's `marker.color` becomes `ft.map(valFillOf)` (light fill); in D →
  `origColor[ti]` (solid disease colour, captured in `captureOrig` from `area_data[i].color`). The dark **ring** is
  NOT `marker.line` — gl3d caps outline width (verified: 3.5 vs 8 render identically) — but a larger dot drawn
  underneath (ring underlay; see the dot-size/ring-thickness entry). (Trace 0 backdrop is `opacity=0`, so
  its colour flip is a no-op — the visible dots are the highlighted/area traces only.) **Caveat:** gl3d officially
  supports per-point `marker.color` string arrays but only numeric→colorscale for `marker.line.color`; the per-point
  string ring array is accepted by plotly.py and *may* render — if a build shows uniform/black rings on the plot,
  switch the ring to the numeric-index + `line.colorscale` mechanism (legend swatches are unaffected — see below).
  **Legend follows the mode (native top-right Plotly legend):** 3 legend-proxy Scatter3d traces
  (`__VAL_LEGEND_TRACES__`, indices after the pin trace) each carry ONE `None` point (gl3d shows no legend entry for
  a truly empty `x=[]` trace) with a uniform fill+ring (so each swatch renders its ring reliably), names
  `FBXO31 dependent` / `FBXO31 independent` / `other`. `setColorModeHook` flips `showlegend` — disease-area traces
  on in D / off in V, the 3 validation traces the reverse (Python sets the load state via each trace's
  `showlegend`). **Legend keys filter by category (2026-07-20):** since the proxy traces are empty, Plotly's default
  legend toggle can't act on the real points — so `plotly_legendclick` / `plotly_legenddoubleclick` are intercepted
  for the 3 proxy curves (return `false` to suppress default): click toggles one `valCatShown` category, double-click
  isolates it (or restores all). The mask in `applyRanges` gates V-mode points by `valCatShown[valCatOf(gene)]`, and
  `_syncValLegendDim` parks a hidden category's proxy at `visible:'legendonly'` so its key dims. Non-validation keys
  (disease areas in D) keep Plotly's default toggle. **Plotted rings are an underlay dot, not `marker.line`
  (2026-07-21)** — see the ring-thickness entry; the SVG legend swatches still use `marker.line` (width 3.5), which
  SVG honours. Persisted in session (`s.colorMode`) + hash
  (`cm=D`, default V omitted) via `setColorModeHook`.
- **Dot size = # significant compounds (2026-07-21):** each gene's marker is sized by how many DISTINCT compounds it
  is a significant (non-`is_completion`) hit in — a **static grand total across all plates/activities** (a fixed gene
  property; filters change which dots *show*, never their size — user's explicit choice over the dynamic/current-filter
  alternative). Buckets 1,2,3,4,5,>5 → `size_buckets` px (config `GENE_SIZE_BUCKETS`, default `[6,8,10,12,15,20]`;
  `plot_3d_interface` param → `__SIZE_BUCKETS__`). Count computed once from `custom[gene]` (`_sig_count`: entries with
  ≥1 non-completion plate-row, or a scalar-volcano entry) → `gene_size` → `__GENE_SIZE__` (`{gene: px}`). Painted
  per-point via `sizeOf` in **both** colour modes: `applyRanges` sets `marker.size = ft.map(sizeOf)` on every area
  trace and `buildPinTrace` sets it on the pin overlay; `_add_colour_trace` seeds the same array so it's right before
  the first `applyRanges`. A **size key** (`#size-legend`: 6 grey dots at the bucket px, labels `1…>5`, title
  *size = # significant compounds*) is docked **above the top-right gene legend** by `positionSizeLegend` (anchored to
  the `.legend` rect on load + `plotly_afterplot` + resize; left-aligned but clamped so the wider box never clips the
  right edge). To make room, the gene legend is nudged down to `legend.y=0.88` — set in `update_layout` AND re-applied
  by `fitBox` on every resize/2D toggle (keep the two in sync). gl3d per-point `marker.size` arrays are fully supported
  (unlike the ring-colour caveat above). **The old bottom-left `#axis-legend` (X/Y/Z descriptions) was removed
  entirely (2026-07-21)** with its `__AXIS_LABELS__`/`__AXIS_HELP__` globals + the `axis_help` param + `_axis_help`
  dict — axis meanings still show on the range-panel slider labels. Verified in-browser (swiftshader WebGL): size key
  stacked above the FBX legend, dots at varied sizes with thick rings, 0 console errors.
- **SAR axis title in 3D only (2026-07-22):** removing `#axis-legend` dropped the only on-plot mention of the SAR
  (x) axis in the default 2D view — which looks straight down that axis, so gl3d can't render a native x-axis title
  there (verified: forcing `xaxis.visible` in 2D shows nothing). Native gl3d also won't place the *3D* x-axis title
  readably in this fitBox-tuned layout (it lands off the bottom/right edge; the plot renders larger than the viewport).
  A **paper annotation** was tried first but *floats* (paper coords don't track the axis as the camera/zoom/window
  change). Fix: **`refreshLabels` appends a scene annotation** `"SAR predictability"` at a bottom x-edge (data coords,
  so it rides the cube) — **3D only** (guarded by the `#disp-toggle .seg2d` active check; 2D stays unlabelled per the
  user's ask). **Tracks rotation (fixed 2026-07-22):** gl3d always draws the x-axis on the MS floor (`z=z_min`) and on
  the association (y) edge facing the viewer at the bottom. That edge is **`y = (eye.y·eye.z > 0) ? y_max : y_min`,
  `z = z_min`** — calibrated by rendering the actual x-ticks (enlarged, red) at default / side / below cameras and
  matching a per-edge marker line to them. (The earlier per-axis `eye`-sign rule *and* a gl-axes3d `lastCubeProps.axis`
  decode both failed: the edge choice is a *coupled* function of the whole camera — e.g. default `axis=[-1,-1,-1]`→y_max
  vs below-view `axis=[-1,-1,1]`→y_min with `axis[1]` unchanged — so neither separable rule holds.) A `plotly_relayout`
  listener (camera-key-guarded to avoid a scene.annotations→relayout loop, rAF-debounced) re-runs `refreshLabels` on
  rotate; `setMode` does `setTimeout(refreshLabelsHook, 0)` so the 2D/3D toggle adds/removes it. Needs `refreshLabels`
  to run — it does whenever in-range dots exist (real data; the synthetic 0-dot default doesn't, which only affects
  testing). Verified with dots at 4 orientations incl. a below-view: the label rides the SAR axis; 0 console errors.
- **Still valid, with a change on 2026-10-26:** the dot's z is now the gene score of `px.gene_ms_score` (not the
  max of the experiments), so a dot can show while its z is outside the window; see "Where we are now".
  **MS slider filters per compound, not the gene max (2026-07-22):** the dot's z stays at the gene's max MS
  (`mscore.groupby('genes')['ms_score'].max()`) so genes keep their position under any filter — but the MS range
  slider now filters each **compound experiment** by its OWN per-(gene,compound,plate) MS score. That score is sourced
  from the SAME metric as the position (`FBX_MSSCORE` per uniquecontrast ∪ `df_raw`, FBX wins on shared ucs), attached
  to `compounds_df.ms_score`, and carried into each panel plate-row at **index 8** (`pl[8]`; null on completion rows).
  Client: `msLo/msHi` are set from the z-slider window in `applyRanges` (the gene-max z coordinate test is *removed*
  from the in-range predicate), and `msOk(pl)` gates every real plate-row inside `visPlates` + `geneHasVisibleCompound`.
  So out-of-range experiments prune from the compound panel/hover/export exactly like the Plate/Activity ticks, and a
  gene's dot drops when it has no in-range experiment left — while its plotted position never moves. Invariant (tested):
  a gene's max per-entry MS never exceeds its plotted z. Verified in-browser: MS≥6 → 291→49 dots, 0 positions moved,
  reset → 291.
- **Thick rings via an underlay dot (2026-07-21):** gl3d **hard-caps `marker.line.width`** — bumping it does nothing
  (proven in-browser: width 3.5 vs 8 render identically). So the visible ring is drawn as a **larger dot underneath
  each fill**: a dedicated ring-underlay trace holds one dot per visible gene at `sizeOf(gene) + 2*RING_PX`, in the
  gene's ring colour, and renders BEFORE the fills so the exposed rim = the ring. Thickness `RING_PX` is config
  `GENE_RING_PX` (default 4) → `plot_3d_interface(ring_px=)` → `__RING_PX__`. **Two underlay traces**: the area one
  (`__AREA_RING_TRACE__`, index 1, right after the backdrop) is repainted by `applyRanges` from the same masks
  (per-point ring colour = `valRingOf` in V / `#333` in D); the pin one (`__PIN_RING_TRACE__`, just before the pin
  fill) by `buildPinTrace` (`#333`, per-pin symbol). Fill traces set `marker.line.width=0` + `opacity=1.0` (no
  bleed-through); trace order is backdrop → area-ring → area-fills → pin-ring → pin-fill → legend proxies (all indices
  captured dynamically). **No z-fighting** in 2D or 3D — the fill and its underlay share the exact same coordinate, so
  depth ties break by trace order (fill always on top). Legend swatches keep `marker.line` (SVG honours it). Verified
  in-browser: 291 area dots with thick per-category coloured rings, pins with thick `#333` rings, 0 console errors.
- **Range readouts are edit-in-place (2026-07-14):** each axis's `lo – hi` readout (`#x-val` etc.) is two
  `contenteditable` `.rp-edit` spans (dotted underline = editable hint). Click a number, type, and **Enter/blur
  commits** (Esc reverts): `commitEdit` clamps to `[min,max]`, keeps `lo ≤ hi` (editing lo can't exceed hi and
  vice-versa), writes the slider `.value`, and calls `applyRanges` — same path as dragging, so the filter/labels/
  count all update. Invalid input reverts. `applyRanges` writes the numbers back into the spans but **skips the
  one that is `document.activeElement`** so it never clobbers mid-type. No new fields were added — the existing
  readout became editable (user's explicit ask).
- **Thumbnails:** source PNGs preferred (copied to `srb_png/` next to the HTML), else RDKit from
  SMILES. Source dir is `config.SRB_PNG_DIR` (2026-12-05: `data/srb_png` in the repo, git-ignored; 9,596 CDD
  PNGs, all 600 x 600, all dated 2026-10-19),
  **passed explicitly as `png_dir=SRB_PNG_DIR` in the cell-20 `plot_3d_interface` call** — the
  function default (`data/srb_png`) doesn't exist, so omitting it silently RDKit-renders everything
  (`png=0`). The copy into `srb_png/` refreshes when `dst` is missing, `source` is newer (mtime), **or
  the file size differs** — the size check (added 2026-06-30) self-heals stale RDKit renders whose mtime
  is newer than the (older) real source, so a partial folder-clear can't leave wrong images behind. The
  copy runs only inside the panel build, so it needs an `IFACE_OVERWRITE=true` rebuild to take effect.
  The CDD structure fetcher is a separate repo: `CDD_Vault_API/python/download_cdd_structures.py`.

## Deployment / webapp architecture (planned, 2026-07-01)
Goal: serve the interface as an internal webapp on AWS, auto-refreshing when new FBX data lands.
Decided direction (not yet built — RDS not functional; MVP starts with synthetic data + basic-auth):

- **Load for 20 users at once (2026-12-05, STE; user question; measured, no change).** The site is static
  (nginx on a `t3.micro`, 2 burstable vCPUs, 1 GiB; no `credit_specification`, so T3 unlimited mode; access
  through an AWS Site-to-Site VPN, up to 1.25 Gbps a tunnel). All clicks run in the browser; the server only
  sends files. First load per person: `Serac_Px_interface_data.js` 114.7 MB = 25.3 MB at gzip level 4 (1.2 s
  CPU on the dev machine), plus the HTML 0.9 MB and `plotly.min.js` 1.5 MB gzip: about 28 MB. 20 first loads at
  once = about 560 MB and about 25 s of gzip CPU (nginx `gzip on` compresses each response again; no
  `gzip_static`). Files on demand: `volcanoes_px` 19,507 (711 MB, about 37 KB each), `srb_png` 7,282 (126 MB,
  about 17 KB each), `ubiquitinomics_px` 58 (35 MB). nginx: `Cache-Control: no-cache` (a reload of an unchanged
  file = 304), no `http2`, default workers. Publish: the EC2 sync copies the HTML last. Verdict: no shared lag
  after the load; a first load can wait some seconds more when many people start in the same minute; the
  office internet line is probably the narrowest point. Possible changes (not approved): `gzip_static` with a
  `.gz` copy of the data file, and `http2`.
- **Serve vs rebuild are decoupled.** The render is slow (~15 min on real data) so it never runs in
  a web request. A small always-on box **serves** pre-built static artifacts; a big box **rebuilds**
  them occasionally and publishes to the serving box.
- **Serving box:** one **t3.small** (~$15/mo, ~2 GB RAM is plenty for static). nginx serves the
  rendered `interfaces/` dir off its **root EBS** volume. Storage is tiny (srb_png + volcanoes +
  df_raw.parquet **< 1 GB**) → 20–30 GB gp3 root, **no separate data volume**; S3 as ~free backup.
  The interface is fully self-contained static (HTML + `_data.js` + plotly + volcano SVGs + srb_png),
  and deep-links work over any real HTTP server (the earlier 404 was a stray trailing slash).
- **Rebuild (target, RDS phase):** ephemeral **Fargate/Batch** job (or start/stop EC2 2xlarge, ~32 GB
  for the 24.6M-row df_raw in memory — RAM need is *transient*, not disk) triggered **weekly by an
  EventBridge cron** (add an ETL-emitted event later for true push; RDS can't natively signal row
  changes). Job reads FBX from RDS → runs the Px pipeline → writes `interfaces/` to **S3** → serving
  t3.small `aws s3 sync`s to its nginx root (atomic swap). Compute cost ≈ pennies/mo (15 min/week);
  total ≈ **$15–16/mo**. Requires `DATA.load_new_df` to gain an RDS source mode (config toggle, keep
  the CSV/synthetic path for tests).
- **Network + auth — chosen MVP (2026-07-03): private EC2 + FortiGate↔VPC Site-to-Site VPN + nginx
  basic-auth.** A machine scan found **FortiClient VPN installed** → Serac likely already runs a
  **FortiGate**, so reuse it: box has **no public IP**, reachable only over the IPsec tunnel = zero
  public attack surface (most secure, no ~$72/mo AWS Client VPN). Behind the VPN a **shared password
  (via 1Password)** is solid — you must already be on Serac's network to reach the login. TLS not
  load-bearing (tunnel encrypts transit); self-signed cert for hygiene, no certbot (no public DNS).
  Provision the box before the tunnel via **SSM Session Manager** (no inbound ports). **Eventual
  upgrade:** M365 SSO (ALB + Entra OIDC) for per-user identity/audit — additive. Rejected as
  *starting* points: public+basic-auth (weak for a remote team) and Tailscale (needs a client on
  every device + still M365 for its own SSO). Open item: confirm FortiGate + who owns each S2S side.
- **Privacy:** keep the MVP on **synthetic** data (fake ids, `CCO`); no public exposure means real
  data would also be safe behind the VPN later, but gate real-data serving on M365 SSO for per-user
  *audit*. RDS + EC2 sit in Serac's VPC, encrypted, non-public. Full runbook: `docs/aws_docs.md`.
  **Superseded 2026-10-01:** real Px interface files can now go on the box (see the 2026-10-01 decision entry).

## Local visual QA — headless chromium screenshots (2026-07-06)
To visually check the rendered interface without a browser, screenshot it with the **cached Playwright
chromium** (no install needed): `~/.cache/ms-playwright/chromium-1223/chrome-linux64/chrome`.
**2026-12-07: that binary is gone.** `/usr/bin/google-chrome` (Chrome 134) works with the same flags and the
same CDP client (`cdp.py`). Stop only the processes whose command line holds your own `--user-data-dir`.
- **Serve over HTTP** (the deferred `_data.js` won't load over `file://`): from the interface dir,
  `python -m http.server 8137 --bind 127.0.0.1`.
### How to actually drive chrome here — the working recipe (chrome 148 / WSL2, 2026-07-14)
The old one-liner (`chrome --headless=new … --screenshot=…`) **NO LONGER WORKS on this box** — the one-shot
`--screenshot` mode **hangs forever and never exits**, even on a trivial `data:text/html` page (it stalls on
GCM/background-network registration + swiftshader teardown; a `timeout` kill then SIGTERMs it before the PNG is
flushed → no output). The **Playwright python package is not installed** in any conda env (only the browser
*binary* is cached), and per CLAUDE.md we don't silently `pip install`. So drive chrome over the **DevTools
Protocol (CDP)** with a tiny stdlib-only client. Exact procedure that worked:

1. **Serve the interface** (deferred `_data.js` needs HTTP, not `file://`): `python -m http.server 8765
   --directory tmp/out/interfaces` — launch via the **Bash `run_in_background:true`** flag (a plain `&` gets
   reported "completed" but keeps serving; either way it survives). `curl -s -o /dev/null -w "%{http_code}"` to
   confirm 200.
2. **Launch ONE persistent chrome with the debug port**, via Bash **`run_in_background:true` AND
   `dangerouslyDisableSandbox:true`** — this combo is the crux. The Bash sandbox **blocks the remote-debug port
   from binding** (chrome exits 1); the `dangerously…` flag is what lets the port come up. Flags that matter:
   `--headless=new --no-sandbox --remote-debugging-port=9222 --use-gl=angle --use-angle=swiftshader
   --enable-unsafe-swiftshader --ignore-gpu-blocklist --disable-background-networking --disable-component-update
   --disable-sync --user-data-dir=<scratch> about:blank`. Software WebGL (swiftshader) is mandatory — Scatter3d
   incl. the 2D ortho view needs WebGL, and `--disable-gpu` breaks it. `--disable-background-networking` stops
   the GCM phone-home that hung the one-shot (also our no-telemetry policy). Poll
   `curl -s http://127.0.0.1:9222/json/version` until it returns JSON (~4–5s).
3. **Screenshot via CDP** with a ~60-line stdlib client (no pip deps): open a raw `socket`, do the WebSocket
   upgrade handshake by hand (client→server frames MUST be masked; server→client are not), then JSON-RPC over
   it. Sequence: `Page.enable`, `Runtime.enable`, `Emulation.setDeviceMetricsOverride`
   `{width,height,deviceScaleFactor,mobile:false}` (this sets the exact viewport — no `--window-size` needed and
   DPR is controllable), `Page.navigate`, `time.sleep(~8s)` for gl3d/data.js, optional `Runtime.evaluate` to
   inject JS, then `Page.captureScreenshot {format:"png"}` → base64 in the JSON result → decode to file.
   **Gotcha:** in chrome 148 `/json/new` needs an **HTTP `PUT`** (a GET returns `405 Method Not Allowed`); open
   the tab with `PUT /json/new?about:blank` then close it with `GET /json/close/<id>`.
   **Simpler client (2026-10-06):** the `ML` env has `websockets` 17.1, so `websockets.sync.client.connect(url,
   max_size=None)` replaces the hand-made socket client. **Load timeline over a slow link:**
   `Network.enable`, `Network.setCacheDisabled {cacheDisabled:true}`, `Network.emulateNetworkConditions
   {latency:30, downloadThroughput:6e6, uploadThroughput:3e6}` (bytes/s), a probe through
   `Page.addScriptToEvaluateOnNewDocument` (timestamps of the plot, DOMContentLoaded, load, `plotly_afterplot`),
   then `Page.captureScreenshot` in a loop. Right after `Page.navigate`, a capture can fail with "Not attached
   to an active page": wait 50 ms and try again. A capture blocks while the page runs a long script.
   **Console errors (2026-12-03):** the page does not collect them. Inject a collector with
   `Page.addScriptToEvaluateOnNewDocument` before `Page.navigate` (push `error` events and `console.error` calls
   to `window.__errs`), then read `JSON.stringify(window.__errs)`. Without the collector, a read of
   `window.__errs || []` always gives '[]' (the first ubiquitinomics check of 2026-12-02 did this).
4. **Cleanup:** the harness may report the background chrome task "failed exit 1" yet leave chrome + its child
   procs (zygote/gpu/renderer) running; `pkill -f` is flaky here (WSL2). Reliable: `ps -eo pid,ppid,cmd | grep
   chrome-linux64`, then `kill -9 <pid>`; likewise the `http.server`.

**Measuring layout from a screenshot:** gl3d draws axis titles/ticks on the **WebGL canvas, not SVG** (the
`svgContainer` overlay is empty; DOM `getBoundingClientRect` on labels returns nothing), and `axesPixels` only
gives data *ranges* not screen px — so **DOM measurement of the plot box is impossible**. Use **PIL on the PNG**:
mask colored (`max−min channel > 40`) pixels, ignore `x<452` (panel) and `y<30` (toolbar), then cluster columns
with a >55px gap → the clusters are `[data]` and `[legend]`; their edges give panel→plot and plot→legend gaps,
and a *merged* cluster means either a <55px (tight, good) gap or an overlap (look at the image to disambiguate).
- **SYNTHETIC RENDERS ONLY.** Never screenshot a real-data render (Desktop/output dirs) — the PNG
  would carry structures/thumbnails and cross the wire. Screenshot `tmp/out*/interfaces/…` only.
- **Render synthetic** in the `ML` conda env (base python lacks numpy): `conda run -n ML python
  tests/make_synthetic.py --out tmp` then `conda run -n ML python python/Px_interface.py --config
  tmp/config.yaml --output_dir tmp/out`. The synthetic `ms_score` is now bottom-heavy 0–~208 (mimics real).
- **The default view shows `0 proteins`** (the default activity/plate filters exclude the random synthetic
  compounds) — the frame/axes still render, but to see **points** for layout QA, inject a tiny script before
  `</body>` that checks every `#filter-panel input[type=checkbox]` and dispatches `change`.
- **TEST AT MULTIPLE VIEWPORT SIZES, especially SHORT ones** (`--window-size=1920,800` as well as
  `1920,1080`, `2560,1080`). The plot is `responsive:true`; a layout bug that fits a tall window can overflow
  a short laptop window — that's exactly how the fixed-aspect regression slipped through (looked fine at
  1900×1000, broke at 1920×800). Also fire a `resize` event ~0.6s after load so the CSS-boxed plot re-fits.

## Px database: the ubiquitinomics tables (2026-12-01, updated 2026-12-02; STE; aggregates only)
- **Tables (2026-12-02).** `px_ubiquitinomics` = the sites; reloaded on 2026-12-02 with only the 29 experiments of
  the report. `px_ubiquitinomics_backup` = the table of 2026-12-01 (147 experiments; it holds the 29).
  `px_ubiquitinomics_glues_report` = the report (see below); the name `px_ubiquitinomics_report` was wrong.
- **Size (2026-12-02).** 1,078,016 rows; 29 experiments in `uniqueubicontrast` (the old column name `uniquecontrast`
  is gone); median 28,577 sites per experiment, max 40,102; 56,537 distinct sites over the 29. Significant up sites
  (significant and logfc >= 0) per experiment: median 9, max 547, 1 experiment with 0; significant up + down: median
  15, max 1,157. Rows repeat (one per precursor): use `SELECT DISTINCT` for a plot. The backup (2026-12-01):
  5,131,281 rows, median 32,463 sites, max 74,542, significant up median 15, max 557.
- **The report `px_ubiquitinomics_glues_report` (2026-12-02).** Columns id, uniqueubicontrast, molecule,
  molecule_batch_id, timepoint, concentration, experiment, target, info, source; only experiment and info are
  nullable, and both are empty. 35 rows, 29 experiments (one per molecule), 35 batch ids (full form). It joins
  `px_ubiquitinomics` on `uniqueubicontrast` (29 of 29). `timepoint` = '15min' and `concentration` = '10uM' in all
  rows; `source` has one value. `target`: 33 rows name one gene, 2 rows two genes (';'); no ':'. 6 experiments have 2
  rows (the same target, two batch ids of the molecule); one of the two is a Compound tab batch, the other is in no
  Compound tab row. 9 experiments name a batch, and it is the Compound tab batch (9 of 9). The 2 Bz experiments have
  `_60` in the name but '15min' in `timepoint` (open: which is right).
- **Coverage of the Compound tab (build of 2026-12-02 15:06).** All 31 rows (29 batches) have exactly one experiment,
  and the report targets are the row genes (31 of 31). 25 rows have a site of their gene in the experiment (median
  5 sites, max 48); 19 have a significant up site (median 1, max 20).
- **In the interface (2026-12-02).** Config `UBI_REPORT_TABLE` (`px_ubiquitinomics_glues_report`; empty = no section)
  and `UBI_SITES_TABLE` (`px_ubiquitinomics`). `load_new_df` (rds) calls `DATA.load_rds_ubi`: the report (SELECT *)
  and the DISTINCT sites of the report experiments (`significant` read as lower-case 'true'). `px.ubi_experiments`:
  one plot per (experiment, batch), the newest insert (highest id) wins; order = batch, then minutes ('h' x 60), then
  experiment; title = '<batch> · <timepoint>', + ' · Bz' when the condition part of the name has a `Bz` token.
  Checkpoint: `IFACE_DIR/ubi_experiments.parquet` + `ubi_sites.parquet` (written with IFACE_OVERWRITE true; read back
  when `UBI_REPORT_TABLE` is set; an older checkpoint prints a note and gives no section). Render:
  `fn.write_ubi_plots` -> `interfaces/ubiquitinomics_px/<h>.svg` + `upos/<h>.js`, h = 12 hex of md5('u1|size|colour|
  sorted sites csv'); an existing file is a cache hit. A sibling folder and 12 hex, not 16: `prune_volcanoes.py`
  reads a 16-hex '.svg' name as a volcano and deletes the unused SVGs under `volcanoes_px/` (subfolders too); it does
  not touch `ubiquitinomics_px/`, so old files stay there after a data change. `_ubi_plot_svg`: all sites grey
  (raster, no hover); significant up (significant and logfc >= 0) blue vector points with a `<title>` (genes_ptm);
  limits = data range + 5%; axes rect `_VOLCANO_AXRECT`. `_ubi_site_positions`: {gene: [[site, logfc, log10 se]]}
  per gene of `genes`; `_ubi_site_label` keeps the `<gene>_` parts of genes_ptm, once each. Page: `window.__UBI__`
  {base, axrect, up, exp, bat, genes}; JS `ubiHtml` (the section of a row), `placeUbi` (an overlay per plot: the
  row gene red with labels and a hover of site, logfc and SE; the pinned genes #1D3557; "no site: ..." for a gene
  without sites), `loadUpos` / `__uposAdd` (the site file of a plot loads when a row shows it). The genes that only
  the ubiquitinomics plots hold go into the gene-search index (VPOS); a proteomics volcano shows "not measured" for
  them. Real data (2026-12-02): 35 plots, 29 experiments (29 file pairs: two batches of one experiment share them);
  titles 33 '15min' + 2 '15min · Bz'; render 15 s; 35 MB (SVG 1.6 MB, site files 34 MB, median 1.17 MB each).
  Tests: `TestUbiExperiments`, `TestUbiPlots`, `TestRdsUbi`, `TestUbiCheckpoint`, `TestUbiSection`
  (tests/test_px_interface.py). No PNG save icon on these plots yet.
- **Columns.** `contrast` = '<condition> - <reference>'. `condition` = the molecule, sometimes with batch, time point
  and Bz (`<MOL>`, `<MOL>-002`, `<MOL>-001_60_Bz`, `DMSO_60`). `genes` = gene names (';'). `genes_ptm` = gene + site
  (e.g. HERC2_K3716). `pg` = the modified peptide (UniMod:121 = the GG remnant of ubiquitin, UniMod:35 = oxidation),
  not the protein group. `pg_original` = the protein group (UniProt accessions, ';'). `logfc`, `se_coeff` = text, but
  all are plain numbers; se_coeff > 0. `significant` = 'true' / 'false' text in lower case (4 NULL in the backup;
  correction 2026-12-02: not 'True' / 'False'). In SQL use `lower(significant) = 'true'`: `significant = 'True'`
  finds no row. pandas reads both forms as bool. `testing_class` = complete / incomplete / DMSO_imputed.
- **Gene names (`genes`).** 10,703 distinct values; 91 rows have none. ';' separates names, never ':'. 1,628,312
  rows (32%; 4,996 values) hold 2 to 29 names, with no empty part. 97.6% of these rows repeat one gene (4,730
  values, e.g. PCM1;PCM1); 2.4% name different genes (266 values, e.g. HSPA1A;HSPA1B, CALM1;CALM2;CALM3), and 168 of
  these 266 also repeat one (e.g. EIF3CL;EIF3C;EIF3C). Cause: `genes` has one name for each accession of
  `pg_original` (the same count in 94% of these rows). Isoforms of one gene repeat its name (Q15154;Q15154-5 ->
  PCM1;PCM1); a peptide that is in two genes gives two names (P0DMV8;P0DMV9 -> HSPA1A;HSPA1B). Display proposal (not
  decided): show each name once (PCM1;PCM1 -> PCM1).
- **How to query.** A gene: `'<gene>' = ANY(string_to_array(genes, ';'))`. `genes = '<gene>'` misses the rows with
  several names: a user query found 0 rows because that molecule's rows hold '<gene>;<gene>'. A molecule with all its
  batches: `condition LIKE '<MOL>%'`; `condition = '<MOL>'` misses its batch experiments (`<MOL>-002`). Login:
  `fn.rds_query(sql, params.RDS_HOST, params.RDS_DATABASE, params.RDS_CRED_FILE, params.RDS_CA_BUNDLE)`; never a
  user, host or password in a cell.
- **Experiment names (2026-12-02)** (masked shapes, counts only). All 29 are compound against DMSO, one per molecule:
  `<MOL> - DMSO` 20, `<MOL>-001 - DMSO` 7, `<MOL>-001_60_Bz - DMSO_60` 2. The counts below are for the backup.
- **Experiment names of the backup (2026-12-01)** (masked shapes, counts only). 139 of 147 are compound against DMSO (88 molecules: 77 in the
  interface panel, 51 in px_fbx_glues_report); the other 8 are not (the ones seen are DMSO controls). Contrast shapes:
  `<MOL> - DMSO` 60, `<MOL>-001 - DMSO` 38, `<MOL>-001_60 - DMSO_60` 11, `<MOL>-001_60_Bz - DMSO_60_Bz` 9,
  `<MOL>-001_60_Bz - DMSO_60` 6. Batch in the name: 79; time point: 39 (10: 5, 30: 5, 60: 28, 180: 1); concentration:
  none. Experiments per molecule: 1 for 64 molecules, 2 for 16, 3 for 4, 7 for 3, 10 for 1. Without the report table
  (batches of the 2026-12-01 checkpoint): no batch in the name 60 = 49 whose molecule has one batch in the page + 7
  molecules not in the page + **4 with an unclear batch row**; no time in the name 100 = 64 alone in their molecule +
  **36 in 19 molecules with an unknown time order**.

## Decisions & conventions
- All parameters/paths live in `config/config.yaml`; data paths are absolute (Dropbox/local). Dropbox paths keep
  the laptop form (`/mnt/c/.../Serac Biosciences Dropbox/...`); on the cluster `DROPBOX_BACKEND: rclone` maps them
  to `dropbox:` (2026-10-19). Read a source path through `params.dbx`, and read its stream one time only.
- Local-only data policy (see CLAUDE.md): chemistry data never leaves the machine.
- AWS access (user decision, 2026-10-26): no SSO + MFA. The shared 1Password password plus the VPN into the VPC
  is enough.
- Publish paths (user decision, 2026-11-03): `px.publish_interface` pushes the interface, from the CLI
  (`--output_dir <PUBLISH_URL>`) or from the publish cell `5b1e9c4a` of `vignettes/MS_Interface.ipynb` (after
  the build cell `dad5785b`; import cell `056e1d60` imports `aws_publish_targets, publish_interface`). The
  CLAUDE.md rule "only the CLI makes this push" now names both paths. Notebook risk: a stale kernel can publish
  a page from data that older code built, so run the data and output cells again after a data-code change.
- Explorer PNG exports (2026-11-25, user requests): the Display-row icon saves the plot as shown (with the gene
  legend and the size key); the modebar camera saves the plot only. Both use config `PNG_DPI` (default 300; the
  user asked for more than 200 dpi) and write it into the PNG `pHYs` chunk.
- CDD date match (user decision 2026-12-09, rule B): the exact (batch, plate) pair, then the `PwNN` in the plate
  name, then the DG plate at the start of the name. No batch-only fallback.
- Undated experiments (user decision 2026-12-09): config `PX_KEEP_UNDATED: true` keeps every database experiment,
  also one that no source dates. A plate with no date shows in the "(no date)" block or in the validation block.
- Dev site login (user decision 2026-12-09, "yes please"): `/dev/Px_interface/` gets a login page (`/dev/login`)
  and a session cookie in place of the Basic Auth box, so 1Password can fill it; same `.htpasswd`; production keeps
  Basic Auth until the dev site works. The user applies the Terraform change.
- Login pages for both sites (user decisions 2026-12-09, after "It works!"): production gets the same login page
  (`/login`, cookie `px`) in the same apply; each site has its own cookie. The page has the look of
  `images/AWS_login_edited.pdf` (photo band, white strip, black-border card, Serac logo). The photo and the logo
  go to S3 `login/` by one upload of the user, not in the user data.

## Log
- 2026-06-23 — repo created: copied `functions.py`/`config.yaml`/`CLAUDE.md` + the notebook from
  MS_ML (copy-only; MS_ML left intact). Dropped unused `Rdkit_tools`/`Statistics_tools` imports and
  the `../Scripts` path insert. Added `requirements.txt` (pinned), `.gitignore`, README.
- 2026-06-30 — compound-panel build sped up ~7× (14:34 → 2:04 on 8,230 genes, 9.4 → 66 gene/s) via two
  changes in `plot_3d_interface` (functions.py): (1) memoized the thumbnail builder on `(compound, smi)`
  so the per-compound filesystem stat / copy / RDKit render runs once per unique compound instead of once
  per (gene, compound) — the big win on WSL2; (2) replaced the per-plate `cg.iterrows()` with column
  NumPy arrays. Both output-preserving (verified on synthetic data). Also fixed thumbnails: `png_dir`
  wasn't passed in the notebook (fell back to nonexistent `data/srb_png` → `png=0`, all RDKit); added
  `SRB_PNG_DIR` to config + `png_dir=SRB_PNG_DIR` to the cell-20 call. After clearing the stale
  `srb_png/` cache, a rebuild produced `png=57397, rdkit=0, missing=0` (57,397 entries across 8,230 genes).
  Follow-up: a partial folder-clear had left 84 compounds showing stale RDKit dst files (real source
  exists but older mtime than the stale render, so the mtime-only copy skipped them). Made the copy
  **size-aware** (refresh when `getsize(source) != getsize(dst)`) so it self-heals on the next
  `IFACE_OVERWRITE=true` rebuild — no manual deletion needed.
- 2026-06-30 — started the CLI port `python/Px_interface.py` (PARAMS / DATA / OUTPUT / MAIN, `--config`
  arg) covering the chemical-lib load, df_raw+MS load, FBX load, and the §0.3 combine. Added
  `tests/make_synthetic.py` generating a fast synthetic fixture in `tmp/` (+ minimal leak-free config);
  full DATA + combine_datasets flow runs end-to-end on it in ~1.3s. See the two new wiki sections above.
- 2026-06-30 — **CLI port complete**: added `get_de_validated`, `get_iface`, and `build_interface` (the
  render) to `Px_interface.py`; `--output_dir` CLI arg drives HTML + volcano output location. Extended
  the fixture (SRB-format compounds, OT cache, pharma/BMS lists, gene_research, contaminants, +config
  keys) so the whole pipeline incl. render runs on synthetic in ~20s. Added a serac_df-membership filter
  to the interface build (compounds absent from serac_df excluded from the viz). Capped the render tqdm
  bars at `ncols=80`. `tmp/` gitignored.
- 2026-07-01 — settled the **webapp deployment architecture** (see the new section above): decoupled
  t3.small serving + ephemeral weekly rebuild → S3 → sync; auth is M365 SSO (ALB + Entra OIDC) with a
  shared-password + synthetic-data basic-auth MVP to start. Next: write the t3.small EC2 + nginx +
  basic-auth deploy steps targeting the synthetic build.
- 2026-07-03 — **security direction changed to VPN-first**: machine scan found FortiClient VPN
  installed → reuse a probable FortiGate via a **FortiGate↔VPC Site-to-Site VPN**, private EC2 (no
  public IP) + nginx basic-auth (1Password). Drops the public endpoint entirely; M365 SSO becomes a
  later per-user upgrade. Rewrote the `docs/aws_docs.md` runbook for the private/SSM-bootstrap variant.
- 2026-07-03 — **AWS deployment underway** as a Terraform stack (Kiro-generated), in-repo at
  `aws-vpn/` (moved there 2026-07-06; secrets kept out of git by `aws-vpn/.gitignore`). Region
  `eu-north-1`, acct `620423424620`: AL2023 t3.micro private,
  VPC endpoints (no NAT), self-signed TLS via SSM, S3+DynamoDB remote state. Steps 1–3 done (bootstrap
  applied, state bucket + auth hash). **Step 4 apply held for IT** to confirm the VPC CIDR. Networking
  finalised with IT: VPC moved off 10.x → **172.20.0.0/16** (10.x collides with Ridgeline + the
  FortiClient pool `10.0.14.0/24`); VPN routes/SG now lists = office LAN `192.168.146.0/24` + pool
  `10.0.14.0/24` so remote users reach it. Full detail + live progress tracker in `docs/aws_docs.md`.
- 2026-07-06 — **AWS stack deployed & healthy** (`terraform apply` complete, 29 resources): EC2
  `i-04965b616b4415778` @ `172.20.2.125`, VPN `vpn-02994f99eeacd59fd`. Box verified via
  `aws-vpn/healthcheck.sh` = 6 ok / 1 warn (VPN tunnels 0/2, expected) / 0 fail — nginx active, SSM
  reachable, 4/4 endpoints up. **Only remaining milestone: IT configures the FortiGate side** (route
  `172.20.0.0/16` over the tunnel, local selectors incl. both `192.168.146.0/24` + `10.0.14.0/24`),
  then upload the interface via SSM + browser-test `https://172.20.2.125/`. Apply hit four fixable
  snags (all logged in `docs/aws_docs.md`): Ctrl+C state-checksum mismatch, orphaned ssm/ec2messages
  endpoints (imported), AL2023 needing ≥30 GB root, and a boot-time race where `user_data` ran before
  the endpoints were ready (fixed by re-running the boot script; retry-loop hardening recommended).
- 2026-07-06 — validated the stack against the AWS contact's hybrid-connectivity reference — our
  single-VPC **VGW** S2S design matches it (static routing acceptable; hybrid DNS/Route 53 Resolver
  not needed until name-based or RDS-by-name access). Added **boot-retry hardening** to `user_data`
  and **CloudWatch VPN tunnel alarms** (`monitoring.tf`, SNS `vpn-project-alarms`) — both pending the
  next `terraform apply` (which replaces the EC2). Open Qs for AWS contact: BGP vs static, and whether
  to attach to an existing Transit Gateway / shared-network landing zone.
- 2026-07-08 — **VPN live & end-to-end verified.** IT finished the FortiGate side; `healthcheck.sh` now
  reads **7 ok / 0 fail, tunnels 1/2 UP** (1/2 is normal: one active + one standby). From a remote laptop
  on FortiClient, `https://172.20.2.125/` loaded the placeholder through the tunnel behind `serac_user` +
  shared password — full chain confirmed (FortiClient → FortiGate → S2S → VPC → private EC2 → nginx). **Only
  remaining functional milestone: Step 6** — upload the real (2D-default) interface HTML to `/var/www/webapp/`
  (transfer via S3-gateway-endpoint or base64-over-SSM; scp/SSH closed by design). Do **not** `terraform apply`
  before Step 6 — the staged boot-retry + `monitoring.tf` changes replace the EC2 and wipe the hand-installed
  nginx + any upload.
- 2026-07-14 — **shareable AWS architecture diagram** added at `docs/aws_architecture_mermaid.shared.md` for
  external (AWS-contact) review: same topology as `docs/aws_architecture_mermaid.md` but with the account ID,
  the globally-unique TF state-bucket name, and all IPs/CIDRs redacted to generic labels (region `eu-north-1`
  kept). The original stays intact for internal use. IT flagged the account ID + bucket as world-wide-unique.
- 2026-07-16 — **moving the repo from personal → org (GitHub transfer).** Origin was
  `git@github.com:gtamo39/Px_interface.git` (personal). **Pre-flight (clean):** no chemistry data tracked
  (`.gitignore` covers `data/`, `tmp/`, `output/`, `*.parquet`, `srb_png/`, `volcanoes_px/`); no passwords/PSKs
  committed (PSKs live only in encrypted TF remote state; htpasswd/tfvars examples use placeholders). **Caveat:**
  the AWS account ID + state-bucket name ARE committed in `aws-vpn/main.tf:24`
  (`vpn-project-tf-state-620423424620`), plus internal CIDR defaults in `aws-vpn/variables.tf` — acceptable for a
  trusted org repo, but they travel with history (parameterize the backend bucket via `-backend-config` if that
  ever needs scrubbing). Confirmed local `main` == `origin/main` (0 ahead/behind) before moving. **Transfer
  procedure** (chose GitHub *transfer* over new-repo-push, to keep history + issues + PRs + stars + URL
  redirects; `gh` CLI is not installed, so via web UI): (1) `github.com/gtamo39/Px_interface` → **Settings** →
  **Danger Zone** → **Transfer** → type repo name to confirm → new owner = the org slug → confirm (needs org
  membership with repo-create rights; authorize SAML SSO if prompted). (2) Old path redirects to
  `github.com/<ORG>/Px_interface`. (3) Re-point the local clone:
  `git remote set-url origin git@github.com:<ORG>/Px_interface.git` then `git remote -v` + `git fetch origin`.
  **Done (checked 2026-09-30, `git remote -v`):** `origin` is `git@github.com:SeracBio/Px_interface.git`, so
  the org slug is `SeracBio`.
- 2026-07-16 — **security review of `aws-vpn/` + `docs/`** (defensive; own infra). Baseline is strong (private
  EC2, no public ingress, SSM-not-SSH, IMDSv2 required, encrypted EBS, IKEv2/AES-256/SHA2-256/DH14, state bucket
  encrypted+versioned+public-blocked+TLS-only+`prevent_destroy`); no internet-facing unauth path. **Fixes
  implemented** (code only — NOT yet `apply`d): **H1 egress lockdown** — `ec2-sg` egress was `0.0.0.0/0` (a
  compromised EC2 could pivot into the office LAN / VPN pool over the propagated VPN routes); replaced with just
  443→`vpc_cidr` (interface endpoints), 443→S3 managed-prefix-list (dnf via gateway endpoint), 53 udp/tcp→
  `vpc_cidr` (VPC resolver), 123 udp→`169.254.169.123/32` (Amazon Time Sync); `vpce-sg` egress tightened to
  `vpc_cidr`. **H2 state-bucket policy** — state holds the webapp TLS private key + VPN PSKs; added
  `DenyOutsideAccount` (via `aws:PrincipalAccount` = caller account) + an OPTIONAL `allowed_state_principals`
  allow-list (default empty = no lock-out; account root auto-appended when set) on top of the existing
  `DenyNonTLS`. **M1** — moved the account-id-bearing state bucket + lock table OUT of `main.tf` into a
  partial backend: `terraform init -backend-config=backend.hcl` (`backend.hcl.example` committed, `backend.hcl`
  gitignored). Both stacks `terraform validate` clean. **Deferred (documented, not done):** rest of H2
  (MFA-delete, access logging, dedicated CMK), M2 (single shared Basic-Auth cred, no rate-limit → per-user
  SSO + `limit_req`), M3 (self-signed cert + HSTS-off → distribute CA then enable HSTS), L1 KMS-decrypt ARN
  pin, L3 pin AMI. **Docs sanitized (2026-07-16):** account ID, EC2 instance ID, VPN ID, private host IP, and
  tunnel public IPs removed from `docs/aws_docs.md` + `docs/aws_architecture_mermaid.md` (replaced with
  placeholders / `terraform output` retrieval; internal RFC1918 CIDRs kept). Current tracked files are clean;
  the identifiers still exist in **git history** (only a history rewrite removes those). **Diagrams updated
  (2026-07-16):** both `docs/aws_architecture_mermaid.md` + `.shared.md` now show the CloudWatch/SNS monitoring
  (previously missing from the map), the EC2-SG egress lockdown, and the same-account state-bucket policy —
  topology unchanged; kept the two files in sync. **Internal diagram now local-only (2026-07-16):**
  `docs/aws_architecture_mermaid.md` (real internal CIDRs) is gitignored + `git rm --cached` (untracked, local
  copy kept) so only the redacted `docs/aws_architecture_mermaid.shared.md` lives in git going forward. Takes
  effect on the remote after commit+push; the file still exists in **git history** (history rewrite to remove).
- 2026-07-16 — **Step 6 prep: interface artifacts S3 bucket** — added `aws-vpn/s3.tf`: a hardened bucket
  `${project}-interface-${account_id}` (name computed at apply → not committed; versioned, SSE-S3/AES256,
  public-access-blocked, TLS-only + same-account policy) + an `s3:GetObject`/`ListBucket` grant on the EC2
  instance role, and an `interface_bucket` output. Upload path: workstation `aws s3 sync tmp/out/interfaces/`
  → bucket → EC2 pulls via the S3 gateway endpoint → `/var/www/webapp`. AES256 (not KMS) so no extra
  kms:Decrypt grant is needed. `terraform validate` clean; not yet applied. Create the bucket alone without the
  staged EC2 replacement via `terraform apply -target=aws_s3_bucket.interface …` (+ the 4 bucket sub-resources
  + `aws_iam_role_policy.s3_interface_read`). And keep the box on the SYNTHETIC render until M365 SSO (hard
  privacy rule; **superseded 2026-10-01**: real Px interface files can now go on the box). **Operational:** next `terraform init` needs `-backend-config=backend.hcl`
  (`-reconfigure` if migrating from the old hard-coded backend); applying H1 changes the SG in place (no EC2
  replace), but a full `apply` still triggers the pending boot/monitoring EC2 replacement — same "not before
  Step 6" caveat as above. The bootstrap bucket-policy apply is independent and safe anytime.
  **`backend.hcl` gotcha (2026-07-16):** `terraform init -backend-config=backend.hcl` FAILS with "file could
  not be read" until you create `backend.hcl` — only `backend.hcl.example` is committed. Create it locally
  (gitignored): `bucket = "vpn-project-tf-state-<ACCOUNT_ID>"` + `dynamodb_table = "vpn-project-tf-lock"`, or
  generate from the bootstrap outputs (`terraform -chdir=bootstrap output -raw state_bucket_name` /
  `lock_table_name`). Same bucket/key as before, so `-reconfigure` re-inits without a state migration prompt.
- 2026-07-16 — **remaining next steps (ordered, for the operator).** (1) **Review + commit** the staged
  hardening + doc-sanitization changes (nothing committed yet). (2) **Git history** still contains the old
  account ID / bucket / instance-VPN IDs — decide whether to `git filter-repo` BEFORE the org transfer or accept
  it (org = trusted). (3) **Transfer repo → org** (web UI Settings → Danger Zone → Transfer), then re-point
  `origin`. (4) **Apply infra fixes in order:** (a) bootstrap bucket policy — `cd aws-vpn/bootstrap &&
  terraform init && terraform apply` (safe anytime; optionally set `allowed_state_principals`); (b) re-init main
  stack — `terraform init -backend-config=backend.hcl -reconfigure`; (c) main `apply` ONLY together with Step 6,
  since it REPLACES the EC2 (staged `monitoring.tf` + boot-retry) — `terraform plan` (expect: egress rules, SG,
  alarms, boot retry), `apply`, re-upload interface, then `bash aws-vpn/healthcheck.sh` to confirm the hardened
  box booted (this is the real test that the H1 egress lockdown didn't break `dnf`/SSM; expect 7 ok, nginx
  active, 4/4 endpoints). (5) **Step 6** — upload the real interface (S3-via-gateway-endpoint recommended, or
  base64-over-SSM for a small file).
- 2026-07-16 — **Step 6 done + boot made hands-off. What went wrong on the manual attempt** (root causes, so
  it never recurs): the running box (`172.20.2.66`) had been replaced by an earlier boot whose `user_data`
  (a) **predated the retry loop** → hit the boot race (cloud-init ran at 8 s uptime, before endpoints/routing;
  `dnf install nginx` had no route, `set -e` aborted) → **nginx never installed**; and (b) was applied
  **without `TF_VAR_webapp_htpasswd_hash`**, so the `variables.tf` **placeholder** hash `$2y$10$REPLACEME…`
  got baked into `.htpasswd` → nginx `crypt_r() failed (22: Invalid argument)` → **HTTP 500** after entering
  the password. Also the boot script writes a 143-byte placeholder `Serac_Px_interface.html`, which showed as
  `Serac Px Interface â€" VPN Access Only` (em-dash mojibake, no `<meta charset>`) until the real HTML was
  synced over it. **Code changes to make future boots self-configuring (no on-box installs):** `ec2.tf`
  `user_data` now (i) **pulls the interface from S3 at boot** — `retry 30 10 aws s3 sync
  s3://<interface-bucket>/interfaces/ /var/www/webapp/` (|| true, placeholder only if the bucket is empty),
  (ii) fixes the placeholder charset (`<meta charset="utf-8">`, ASCII hyphen), (iii) sets `root:nginx` + 644/755
  perms; instance `depends_on` now includes `aws_iam_role_policy.s3_interface_read`. The retry loop (already in
  `ec2.tf`) handles the boot race. NB this `user_data` edit means the next `apply` **replaces the EC2** — which
  is desired (the replacement self-heals).
- 2026-07-16 — **CLEAN DEPLOY RUNBOOK (hands-off; no SSH, no on-box installs).** Prereqs one-time: bootstrap
  applied, `backend.hcl` created, interface bucket exists (`s3.tf` applied). Then, to (re)deploy the box so it
  comes up already serving:
  1. **Render + upload the interface to S3 FIRST** (so the box pulls it at boot):
     `conda run -n ML python tests/make_synthetic.py --out tmp` →
     `conda run -n ML python python/Px_interface.py --config tmp/config.yaml --output_dir tmp/out` →
     `BUCKET=$(terraform -chdir=aws-vpn output -raw interface_bucket)` →
     `aws s3 sync tmp/out/interfaces/ "s3://$BUCKET/interfaces/" --region eu-north-1 --exclude "*_2dtest.html"`.
  2. **Basic-Auth hash** — `ec2.tf` auto-reads `~/.serac_aws` (one line `serac_user:$2y$…`), so nothing to
     export. (If that file is ever missing you'll get the placeholder hash → `crypt_r` 500; recreate it with
     `htpasswd -nbB serac_user > ~/.serac_aws`, or fall back to `export TF_VAR_webapp_htpasswd_hash=…`.)
  3. `cd aws-vpn && terraform init -backend-config=backend.hcl` (if needed) then `terraform plan` / `terraform apply`.
  4. Wait ~2–3 min, then `bash aws-vpn/healthcheck.sh` (expect nginx active, 4/4 endpoints, tunnel UP).
  5. Browse `https://$(terraform -chdir=aws-vpn output -raw ec2_private_ip)/` over the VPN → Basic-Auth → the
     interface. No SSH, no manual `dnf`/`htpasswd`/sync — the box self-configured from `user_data` + S3.
  **Refresh the interface later** (new render, box unchanged): re-render → `aws s3 sync … s3://$BUCKET/interfaces/`
  → then either one SSM command `sudo aws s3 sync s3://$BUCKET/interfaces/ /var/www/webapp/` on the box, or just
  reboot/replace the instance (boot re-pulls). **Order rule:** upload to S3 *before* the apply so the boot pull
  finds it; the two must-be-present-or-it-breaks items are the **S3 upload** and **`~/.serac_aws`** (the hash file).
- 2026-07-16 — **Basic-Auth hash now read from a local file.** `ec2.tf` has a `webapp_htpasswd_hash` local:
  `sensitive(fileexists(pathexpand("~/.serac_aws")) ? trimspace(file(...)) : var.webapp_htpasswd_hash)` — reads
  `~/.serac_aws` (one line `serac_user:$2y$…`) so no `TF_VAR` export needed; falls back to the var if absent.
  `user_data` uses `local.webapp_htpasswd_hash`. (`~/.serac_aws` is `chmod 600`, workstation-only, never committed.)
- 2026-07-16 — **friendly internal DNS: `advantedge.seracbio.com` (Route 53 private zone + inbound resolver).**
  Chosen over a public `seracbio.com/...` path, which is impossible for a VPN-only private box (would require
  public exposure). New `aws-vpn/dns.tf`: a **private hosted zone scoped to `advantedge.seracbio.com`** (NOT all
  of seracbio.com — avoids shadowing the public domain) with an apex **A record → the EC2's fixed private IP**;
  a **Route 53 Resolver INBOUND endpoint** (~$90/mo) with IPs in two AZs (added a 2nd private subnet
  `172.20.3.0/24` in `eu-north-1b`); a resolver SG allowing 53 tcp/udp from `on_premises_cidr`. EC2 pinned to a
  **fixed private IP `172.20.2.10`** (`ec2_private_ip` var) so the record survives replacements. TLS cert
  (`tls.tf`) now has CN + SAN = `advantedge.seracbio.com` (no name-mismatch warning). nginx serves the interface
  under **`/Px_interface/`** (bare `/` 301-redirects there); the boot S3 pull + placeholder now target
  `/var/www/webapp/Px_interface/`. Outputs: `resolver_inbound_ips`, `webapp_url`
  (`https://advantedge.seracbio.com/Px_interface/`). **IT action required:** add a **conditional forwarder** on
  the FortiGate/on-prem DNS for `advantedge.seracbio.com` → the `resolver_inbound_ips` (forward ONLY that name,
  not all seracbio.com). `terraform validate` clean; not yet applied. NB this **replaces the EC2** (user_data +
  private_ip change) — follow the CLEAN DEPLOY RUNBOOK (S3 upload + `~/.serac_aws` first). Cost note: the ~$90/mo
  inbound resolver was the previously-flagged item in the cost table; now incurred. **Docs updated to match:**
  `aws-vpn/instructions.md` (Step 3 hash→`~/.serac_aws`; Step 4 no env var; Step 6 S3 upload + boot auto-pull to
  `/Px_interface/`; new Step 7 = friendly-DNS + conditional forwarder; Step 8 test via `advantedge.seracbio.com`;
  refreshed the ASCII overview to 172.20 CIDRs + resolver) and both mermaid diagrams (`.md` + redacted
  `.shared.md`) now show the Route 53 private zone + inbound resolver, the fixed-IP EC2 serving `/Px_interface/`,
  the interface S3 bucket boot-pull, and a DNS-resolve step in the runtime sequence.
- 2026-07-16 — **Boot race fixed for good: provisioning moved out of cloud-init into a systemd unit.**
  Symptom (recurred even WITH the inline `retry 30 10` loop): a fresh/replaced box came up with nginx not
  listening (browser `ERR_CONNECTION_REFUSED` on `https://172.20.2.10/Px_interface/`), yet
  `sudo bash /var/lib/cloud/instance/scripts/part-001` run manually ~2 min later succeeded — i.e. the box is
  fine, cloud-init just fires `user_data` at ~8 s uptime and the bounded retry (~5–6 min) can exhaust before the
  VPC endpoints / VPN-propagated routes are reachable, then `set -e` aborts and cloud-init never re-runs.
  **Durable fix (no more manual `part-001`):** `user_data` now does **zero network work** — it only writes an
  idempotent `/opt/provision-webapp.sh` + a `provision-webapp.service` systemd oneshot, then
  `systemctl start --no-block` (so cloud-init doesn't block on the network-gated pass). The unit is ordered
  `After=network-online.target` (runs once the NIC is actually up, not at 8 s) and the script retries the whole
  pass internally (60 × 15 s ≈ 15 min) until dnf/SSM/S3 answer; `Restart=on-failure` gives further passes. The
  bash now lives in **`aws-vpn/user_data.sh.tftpl`** (rendered via `templatefile()` in `ec2.tf`) — chosen over a
  triple-nested heredoc-in-heredoc for reliability. Two more changes rolled in: (i) the **Basic-Auth hash moved
  to SSM** — new `aws_ssm_parameter.htpasswd` (`/<project>/webapp/htpasswd`, SecureString), fetched at boot like
  the TLS cert/key, IAM read-grant + `depends_on` updated; keeps the secret out of user_data (IMDS-readable) and
  keeps the `templatefile` vars non-sensitive; (ii) the S3 sync is now `|| return 1` (retry on network error)
  instead of `|| true`, which fixes the old "placeholder shown even though S3 has the interface" bug (empty
  bucket still returns 0 → placeholder; only a *reachable* empty bucket falls through). `terraform validate`
  clean; rendered template passes `bash -n` (outer + inner). NB the `user_data` change **replaces the EC2** on
  the next apply — desired (the replacement self-provisions). Diagnostics on a box: `systemctl status
  provision-webapp`, `journalctl -u provision-webapp`.
- 2026-07-17 — **APPLIED + serving; boot fix confirmed. Only the on-prem DNS forwarder remains (with IT).**
  `terraform apply` replaced the EC2; `bash aws-vpn/healthcheck.sh` = **6 ok / 1 warn (status-checks still
  initialising) / 0 fail** — instance running, SSM Online, 4/4 endpoints, VPN 2/2 tunnels UP, **nginx active with
  no manual `part-001`** → the systemd self-provisioner works as intended. Interface confirmed serving over the
  VPN at `https://172.20.2.10/Px_interface/`. **DNS security review (asked + verified):** the whole DNS stack
  stays inside the VPC/VPN boundary — private hosted zone (never in public DNS; A record → RFC1918 IP), inbound
  resolver endpoint has private IPs only + SG-gated to `on_premises_cidr`, `private_b` subnet on the private RT
  which has **no 0.0.0.0/0 / IGW / NAT**. DNS only maps name→private IP; access still gated by EC2 SG + TLS +
  basic auth. **DNS handoff DONE (pending IT):** `terraform output resolver_inbound_ips` = **`172.20.2.155`,
  `172.20.3.107`** — the conditional-forwarder request (forward ONLY `advantedge.seracbio.com` → those two IPs,
  53 udp/tcp; NOT all of seracbio.com) has been **sent to IT**. Once IT adds it,
  `https://advantedge.seracbio.com/Px_interface/` resolves over the VPN (verify with
  `nslookup advantedge.seracbio.com` → `172.20.2.10`). Until then, use the IP URL. **This is the last open item
  on the AWS deployment.** **Done 2026-10-01:** IT added the forwarder, and the friendly URL loads over the VPN.
- 2026-07-22 — **removed the unused public subnet + Internet Gateway** (AWS contact asked why they were in the
  shared diagram). They carried no traffic: the EC2 lives in the private subnet, a S2S VPN needs no IGW, and all
  outbound goes via VPC endpoints (S3 gateway + SSM) — the public subnet/IGW were reserved-for-future scaffolding
  only. Deleted from `aws-vpn/vpc.tf` (`aws_subnet.public`, `aws_internet_gateway.main`, `aws_route_table.public`
  + its association), plus the now-orphaned `public_subnet_cidr` var (`variables.tf`, `terraform.tfvars`,
  `.tfvars.example`) and `public_subnet_id` output (`outputs.tf`). **Applied** (in the same apply as the AMI pin
  below). Docs synced: both mermaid diagrams (`.md` + `.shared.md`) drop the IGW/PUBSN nodes;
  `aws_architecture_learn.md` Subnets/IGW sections rewritten to "private subnets only, no IGW by design". Makes
  the "zero internet exposure" story self-evident with no reviewer footnote.
- 2026-07-22 — **AMI now PINNED — unpinned `most_recent` AL2023 broke SSM (root cause found & fixed).** After a
  `terraform apply` replaced the EC2, `SSM ping: None` (Session Manager unreachable, `healthcheck.sh` 5 ok/2 fail)
  **even though the webapp kept serving** over the VPN. Full control-plane diagnosis came back 100% green — 4/4
  endpoints available w/ private-DNS + correct SG + same subnet as the box, vpce-sg allows 443 from VPC, ec2-sg
  egress correct, IAM instance profile attached, clock fine (the boot-time Parameter-Store TLS fetch succeeded, so
  SigV4/IMDS/DNS all work). SSM stayed dead across **reboot AND stop/start** → not a boot race. **The one variable
  that changed:** `ec2.tf` `data.aws_ami` uses `most_recent = true` (unpinned), so the replace jumped from the
  07-17 known-good image to **`al2023-ami-2023.12.20260720.0-kernel-6.18`** (`ami-0ac1f955d6e62f3f1`) — a newer
  kernel + `amazon-ssm-agent` that fails to register in this endpoint-only VPC. nginx (separate service) was
  unaffected, which is why the site worked while SSM didn't. **Fix:** pinned `ec2_ami_id =
  "ami-068b5bc67e48209c1"` (`...20260710.0-kernel-6.18`, 07-10 known-good) in `terraform.tfvars` (code already
  honors `var.ec2_ami_id` when non-empty); `apply` → new box `i-086fbee9fb9a1d9c6` on the pinned AMI →
  `healthcheck.sh` **7 ok / 0 fail, SSM Online, nginx active**. Closes the deferred **L3 "pin AMI"** hardening
  item. **Lesson:** never leave AL2023 on `most_recent` for a box you can only manage via SSM — a bad agent build
  silently locks you out on the next replace. Bump the pin deliberately (test SSM comes up) rather than floating.
- 2026-08-18 — **manual source-data fix: force-significant on 2 rows.** Set `significant` 0 → 1 for two
  specific (uniquecontrast, genes) rows directly in the Dropbox `FBX_MEASURE` source CSVs (per user request):
  `STK4` / plate `Pw107` in `20260616/20260616_FBX_MEASURE.csv`, and `ATM` / plate `Pw109` in
  `20260616_02/20260616_FBX_MEASURE_02.csv`. A scan of all 13 `FBX_MEASURE` files confirmed each row exists in
  exactly one file (no dup in the `20260616`↔`20260616_02` re-export pair). Edit was surgical/line-level (only the
  matched line rewritten, every other line byte-for-byte; asserted exactly 1 replacement per file), verified
  `significant==1` post-edit. Pre-edit originals backed up (off-Dropbox) to
  `C:\Users\gtamo\Desktop\GT\interfaces\MS_data_backups\`. Change flows into the interface only on a
  from-source rebuild (`IFACE_OVERWRITE=true`); the `IFACE_DIR` checkpoint still holds the old `meas`.
- 2026-09-15 — **AWS ops cheat-sheet added to `README.md`** (new `## AWS — common commands` section, between
  Layout and Data policy): SSM shell + `send-command`/`get-command-invocation`, file transfer via the interface
  S3 bucket (SSM has **no native file transfer**; `aws s3 sync` laptop→bucket then a `send-command` sync
  bucket→`/var/www/webapp/Px_interface/`), `healthcheck.sh`, the `terraform init -backend-config=backend.hcl` /
  plan / apply / destroy cycle, and browsing via `webapp_url`. Every identifier is fetched live via
  `terraform -chdir=aws-vpn output` — no account/instance IDs or IPs committed (repo sanitization convention).
  Carries the three standing gotchas: apply-replaces-EC2 (upload to S3 first), keep `ec2_ami_id` pinned, and the
  two must-exist local files (`aws-vpn/backend.hcl`, `~/.serac_aws`). Verified live (read-only): `ec2_instance_id`
  → the pinned-AMI box, `interface_bucket`, `webapp_url` → `https://advantedge.seracbio.com/Px_interface/`.
- 2026-09-15 — **RDS phase started locally; `rds/` gitignored.** New untracked `rds/` scripts connect to the
  **production PostgreSQL RDS in `us-east-1`** (psycopg2, `sslmode=verify-full` against the Amazon CA bundle
  `global-bundle.pem`) — the first step of the long-planned RDS source mode for `DATA.load_new_df`. The scripts
  hold a **plaintext DB password**, so `rds/` was added to `.gitignore` (verified via `git check-ignore`;
  `git log --all -- rds/` is empty, so nothing ever reached history and **no rotation is needed**). Before this
  goes anywhere shared, move the password to an env var / AWS Secrets Manager. **Region mismatch to resolve:**
  the RDS is `us-east-1` while the whole Px stack (VPC, EC2, S3, VPN) is `eu-north-1` — the future Fargate/Batch
  rebuild job needs either cross-region networking or to run in `us-east-1` and write to S3 cross-region.
  **Correction (2026-09-23):** a live check found the company instances `seracbio-dev` and `seracbio-prod` in
  **`eu-north-1`**, in the default VPC (`172.31.0.0/16`): PostgreSQL 18.3, Multi-AZ, publicly accessible.
  The `rds/` scripts target two hosts, one in `eu-north-1` and one in `us-east-1`. Thus the region mismatch
  applies only to the `us-east-1` host.
  **Serving model reminder** (re-confirmed today): the EC2 installs only nginx + awscli — it is a pure static
  file server, and **only the rendered artifacts** (HTML, `_data.js`, volcano SVGs, thumbnails) ship via S3.
  The pipeline code and source data never go to the box; the render runs on the workstation.
- 2026-09-21 — **Signals webapp on AWS: handoff pack `aws_signals.zip`.** (The pack now lives at `~/Signals/aws/`; the copy in this repo is deleted.) A second
  internal service (FastAPI/uvicorn, currently on-prem at Ridgeline) is to be hosted with the same access model
  as the Px interface. **Decisions:** a **new EC2 in the EXISTING VPC** (not a second VPC/VPN — the tunnel,
  SSM/S3 endpoints, private zone and resolver are ~$150/mo of shared infra, and a second tunnel means another
  IT round), plus a **NAT gateway** because the app calls the Signals SaaS API. **Three NAT facts established:**
  (1) NAT is **outbound-only** — inbound stays VPN-only, so adding it exposes nothing; (2) a NAT gateway is
  **not a firewall** and cannot filter by destination; (3) **security groups have no deny rules**, so "internet
  except the office LAN" is inexpressible as an SG — it needs a **NACL** with explicit denies for
  `192.168.146.0/24` + `10.0.14.0/24`, which is what preserves the H1 anti-pivot hardening. Recommended egress
  stack = SG 443-only + that NACL + a squid domain allow-list (AWS Network Firewall, ~$395/mo, documented as the
  upgrade for true enforcement). Routing: put the app in its **own subnet/route table/NACL** so the Px box keeps
  zero internet egress; the VPN routes are more specific than `0.0.0.0/0` so office traffic stays on the VGW;
  a NAT gateway **re-introduces the public subnet + IGW deleted on 2026-07-22**. Cost delta ≈ **$47/mo**
  (≈$18 with a `t4g.nano` NAT instance). Pack = `reference/` (reusable .tf incl. bootstrap + healthcheck +
  .example), `rewrite/` (ec2.tf + user_data.sh.tftpl — static-site provisioning, must be rewritten for uvicorn;
  the reusable pattern is the **systemd-oneshot provisioner**, not cloud-init), `docs/`, and a 232-line
  `instructions.md`. Excluded + verified absent by an automated scan: real account ID, tfvars (holds the
  FortiGate public IP), backend.hcl, state (TLS key + VPN PSKs), `~/.serac_aws`, unredacted diagram.
  **Cert correction carried into the pack:** an internal A record does NOT make a public cert possible, but
  **DNS-01 does** (challenge is a public TXT; the host never needs to be internet-reachable) — and an **AD
  Certificate Services** cert is better still on domain-joined machines. My earlier "public cert impossible for
  a private IP" was true only of HTTP-01.
- 2026-09-21 — **Handoff pack finalised (484-line `instructions.md`) and delivered to `~/Signals/aws/`.**
  Added §7b **isolation checklist** — both boxes share the VPC, so the wall is configuration, not a free
  property. Verified starting position: the Px SG accepts 80/443/ICMP **only** from `192.168.146.0/24` +
  `10.0.14.0/24` (`allowed_cidr`), with **no VPC-internal ingress**, so a packet from a Signals subnet is
  dropped today. **The network is not the risk** — ranked: (1) an over-broad instance role (`ssm:*` →
  `SendCommand` onto the Px box, bypassing the network entirely; `AmazonSSMManagedInstanceCore` alone does
  NOT grant it), (2) write access to the Px S3 bucket = supply chain (the Px box syncs that bucket into its
  webroot at boot), (3) wildcard SSM paths leaking the Px **TLS private key + htpasswd** (the Px role reads
  exactly 3 ARNs; both roles share `alias/aws/ssm`, so ARN scoping is the control), (4) password reuse —
  makes isolation moot with no compromise at all. Plus: scope the SSM-endpoint egress by **SG reference**
  not `vpc_cidr` (which contains the Px box), use a **separate Terraform stack**, and re-test after deploy.
  **Also settled this session:** `/32` allow-list **outranks** Network Firewall here (an SG/NACL rule is
  unbypassable from the instance; an NF domain rule matches the **client-supplied, spoofable SNI**) — NF
  only wins when destinations cannot be enumerated. Network Firewall price corrected **~$395 → ~$290/mo**
  per endpoint. Signals resolves to **two stable `/32`s in AWS eu-central-1** (EC2 ranges) → PrivateLink is
  plausible (vendor already on AWS; ask before building) and IP allow-listing is viable — allow the `/32`s,
  **never** the `/14`/`/13` (AWS-wide Frankfurt). Adding the two Signals rules is **not** the whole job: the
  NAT path (public subnet + **re-added IGW** + EIP + NAT + app subnet/RT/NACL) is the structural work, and
  NACLs attach to **subnets, not instances**. All additive — no VPC/VPN destroy.
- 2026-09-21 — **Signals webapp audit + handover to the Signals repo.** (This entry uses STE.)
  **CLAUDE.md now requires ASD-STE100 Simplified Technical English** for replies, documentation, code
  comments, and commit messages. The section sits at line 34. It is byte-identical to the section in
  `/home/gtamo/Signals/CLAUDE.md`, and both start at line 34.
  **Audit of `~/Signals/webapp/app.py` (120 lines).** Three checks passed. The API key stays on the
  server. The app has no general proxy to Signals, so a smaller key scope gives a real benefit. The app
  cannot publish, because that endpoint needs a browser session.
  **One correction settled:** the server holds the compound data. The browser does almost no work.
  `/api/upload` writes the file to a temporary directory, converts it on the server, and puts the frame
  in the `STAGE` dictionary. `/api/create` then reads `STAGE` and writes to Signals. The path is browser,
  then server, then Signals. **The code never removes an entry from `STAGE`**, so compound data stays in
  memory until the process stops. So the data rule applies, and the Px rule of synthetic data until
  single sign-on applies here too. **This decision is still open.** (On 2026-10-01 the Px rule changed
  for the Px box only. That change does not decide the Signals question.)
  **One risk to close:** `/api/create` sends `str(error)` to the browser. An `ElnError` message must
  never contain the API key. Check `signals_eln.py`.
  **No IT work is necessary.** The tunnel already routes all of `172.20.0.0/16`. Put the new subnet in
  that range, for example `172.20.4.0/24`.
  **Handover:** the pack is at `~/Signals/aws/` (21 files + zip). The Claude agent in the Signals repo
  continues the work. The pack does not obey STE yet.
- 2026-09-23 — **Private PostgreSQL RDS in the VPN VPC: deployed and verified end to end.** (STE.)
  **Stack `aws-rds/`** (Signals pattern): a separate stack with the same state bucket and lock table, key
  `rds/terraform.tfstate`. It reads the VPC and VGW through data sources, so its `destroy` cannot touch
  `aws-vpn/`. 10 resources: subnets `172.20.6.0/24` (1a) and `172.20.7.0/24` (1b), because a DB subnet group
  needs two AZs; an own route table with VGW propagation (local + the two on-prem routes, no default route);
  security group `px-rds-sg` (5432 from `192.168.146.0/24` + `10.0.14.0/24`, zero egress rules); DB subnet
  group; parameter group `px-rds-pg18` (`rds.force_ssl=1`); instance `px-rds`. The instance is PostgreSQL 18.3
  (same as `seracbio-prod`), `db.t4g.micro`, 20 GB gp3, encrypted, Single-AZ, not public, deletion protection
  on, 7-day backups. Creation took 7.5 min. Cost: about $14.50/month (AWS Pricing API: $0.016/h, $0.12/GB-month).
  **STALE — `px-rds` was DELETED on 2026-09-29, and `python/px_rds.py` no longer exists. Read this
  entry for the patterns only, not for live facts.**
  **Secret:** RDS kept the `px_admin` password in Secrets Manager (`manage_master_user_password`). Verified:
  Terraform state holds only the secret ARN, no password.
  **CLI `python/px_rds.py`** (`ML` env): `check`, `pull TABLE [--out]`, `set-password`, and the admin commands
  `create-demo` and `create-user NAME`. **Explicit logins (decided 2026-09-23):** every command needs a login,
  given AFTER the command name (`pull px_demo --admin`). `--user NAME` (or `RDS_USER`) asks for that user's
  password; with `--host` (or `RDS_HOST`) too, it needs no AWS access. `--admin` reads the master secret from
  AWS with boto3. Without a login, a command stops with a message before any AWS call: there is NO fallback
  to the master (the user asked for this after the question "does a colleague get admin by default?"). The
  answer was already no, because the admin path needs AWS credentials that can read the secret, but the
  explicit flag also stops an accidental master login. `create-demo` and `create-user` refuse to run
  without `--admin`; `set-password` refuses `--admin`; `--user` with `--admin` is a parser error. In a
  notebook: `connect(cfg, admin=True)`. Every connection uses `sslmode=verify-full` and `global-bundle.pem`.
  Tests: `tests/test_px_rds.py` (7, no AWS); `main(argv)` makes the CLI testable in-process.
  **Removed 2026-10-01:** commit `853b993` deleted `python/px_rds.py`, so the user had its test file deleted too.
  **`pull` prints the rows** (user's edit, 2026-09-23). Thus the assistant must never run `pull` on real data.
  Pins added: `psycopg2-binary==2.9.12`, `boto3==1.43.94`. README has a new `PostgreSQL RDS (aws-rds/)` section.
  **Live results from WSL2 over the VPN** (WSL2 NAT mode, no `.wslconfig` change):
  - Public DNS resolves the RDS name to its private IP (`172.20.7.x`). No Route 53 forwarder is necessary.
  - TCP 5432 passes the FortiGate. No IT work was necessary.
  - TLS 1.3 with a verified certificate. A login with `sslmode=disable` fails (`no encryption`).
  - `create-demo` wrote 1000 synthetic rows (slim `meas` schema, fake `C_`/`G_`/`P_` ids) and read back
    identical values. `pull` wrote Parquet and CSV to `data/rds/` (gitignored) with the same dtypes.
  **Gotchas:**
  - The `.gitignore` pattern `rds/` also ignores `aws-vpn/rds/`. That is why the stack is in `aws-rds/`.
  - `rds.force_ssl` needs `apply_method = "pending-reboot"`. AWS reports that method (source `system`, type
    dynamic), and `immediate` gives a diff on every plan. After the fix, the plan shows no changes.
  - `create-demo` drops and makes again the table named by `RDS_DEMO_TABLE`. Never point it at a real table.
  - Tear down: `terraform apply -var deletion_protection=false`, then `terraform destroy`. The destroy keeps
    the snapshot `px-rds-final`.
  **Data rule:** synthetic data only, until the user decides on real data. **Superseded (2026-09-30):**
  `px-seracbio-prod` holds a copy of the real `seracbio-prod` data. Treat it as real data. The assistant never
  reads its rows.
  **Personal login (decided 2026-09-23):** RDS rotates the master password every 7 days (next: 2026-10-01),
  so a GUI client must not save it. `create-user NAME` makes a login role with read and write rights
  (`pg_read_all_data` + `pg_write_all_data` + `CREATE` on `public`); it cannot drop tables that `px_admin`
  owns. The user types the password at a hidden prompt and keeps it in 1Password (user's choice over a
  Secrets Manager secret). `encrypt_password` makes the SCRAM-SHA-256 hash on the client, so the plain
  password is in no SQL text and no log. A second run sets a new password. Verified live with a temporary
  role: read, insert and create table work; a drop of `px_demo` fails; after a reset the old password fails.
  To remove a role that owns no tables: `REVOKE CREATE ON SCHEMA public FROM <name>; DROP ROLE <name>`.
  **STALE — these facts described `px-rds`, now deleted. `px-seracbio-prod` uses a FIXED 1Password
  password since 2026-10-01, so no RDS-managed secret and no rotation apply to it.**
  **Master secret facts (read 2026-09-23):** Secrets Manager secret `rds!db-<id>` in `eu-north-1`, owned by
  RDS (`OwningService: rds`), encrypted with the AWS-managed key `aws/secretsmanager`. It holds JSON with
  `username` and `password`. RDS rotates it every 7 days; the next rotation happens by 2026-10-01 02:00 CEST.
  Open sessions survive a rotation, and the CLI reads the secret at each connection, so a rotation does not
  affect it. The control is IAM (`secretsmanager:GetSecretValue`), and CloudTrail logs each read. Emergency
  rotation: `aws secretsmanager rotate-secret --secret-id <arn>`.
  **More users:** `max_connections` is 79 on `db.t4g.micro` (3 reserved). The user made a login `seracbio` on
  2026-09-23. For a colleague (user's choice: share by repo clone, not by a single file): the admin runs
  `create-user <name> --admin` with a temporary password, and sends it with the endpoint name through 1Password (the
  endpoint stays out of git). The colleague sets `RDS_HOST` + `RDS_USER` (or passes `--host`/`--user`) and runs
  `set-password`. The colleague needs the VPN and the repo, but no AWS access. Verified live with a temporary
  role and no AWS credentials in the environment: `check`, `pull` and `set-password` work, and the old
  password fails after the change.
  **Not done:** the RDS source mode of `DATA.load_new_df`; a client inside the VPC (that needs an ingress
  rule on `px-rds-sg`). The Signals stack is still not applied, and it reserves
  `172.20.4.0/24` and `172.20.5.0/24`.
- 2026-09-23 — **Transcript audit: what infra information crossed to Anthropic.** (STE.) The user asked the
  realistic risk that someone at Anthropic gets into the VPN VPC. Method: a local scan of the 82 Claude Code
  transcripts on disk (projects Px_interface, Signals, Miscelaneous). The scan paired each command with its
  output and printed only yes/no flags, never values. **Result: no key crossed.** No VPN PSK value, no AWS
  access key (only the last 4 characters, from `aws configure list`), no DB password (the 2026-09-15 read of
  `rds/` masked both password lines), no real htpasswd hash or password (the `htpasswd` hits were `<password>`
  placeholders in docs), no private key. **What crossed is reconnaissance only:** the FortiGate public IP
  (a 2026-07-03 read of `aws-vpn/terraform.tfvars`), the AWS tunnel endpoint IPs, the public TLS certificate,
  the account ID, CIDRs, private IPs, resource IDs, the RDS DNS suffix of this account, user names, and the
  full SG/route design. **Assessment:** low risk. Every way in needs a secret that did not cross: FortiClient
  credentials or the office LAN, the PSK plus traffic from the FortiGate IP, or AWS IAM credentials. **Limits:**
  transcripts older than the local retention period, and the Kiro sessions that generated the stack, cannot be
  audited here. **Bigger risks than the transcripts:** the long-lived admin AWS keys in `~/.aws/credentials`
  (they give SSM, the master secret and the VPC without the VPN); `seracbio-prod`/`-dev` are publicly
  accessible and their DNS names follow from the suffix; the internet-facing FortiGate (patching, MFA).
- 2026-09-23 — **AWS credentials: current state and the migration plan (not done yet).** (STE.) The CLI, Terraform
  and `px_rds.py` use one long-lived access key of the IAM user `gtamo@seracbio.com` (`AdministratorAccess`
  attached directly; key created 2026-06-30). The console login has MFA, but the key does not need MFA. The
  account is standalone (no AWS Organizations) and has no IAM Identity Center instance. The account has 3 IAM
  users. The state bucket policy has only `DenyNonTLS` + `DenyOutsideAccount`, with no principal allow-list,
  so a change of credentials in the same account keeps state access. **Plan:** enable IAM Identity Center
  (organization instance; it makes an Organization with this account as the management account), always-on
  MFA, one user plus the `AdministratorAccess` permission set, then `aws configure sso` (profile
  `serac-admin`, region `eu-north-1`; in WSL `--use-device-code`) and `export AWS_PROFILE=serac-admin`. Then
  remove the key from `~/.aws/credentials`, test, set the key Inactive, and delete it after a week. Keep the
  IAM user without keys, with MFA, as a break-glass login. **Rule:** the assistant never runs
  `iam create-access-key`, because its output holds the new secret. Runbook: `docs/pwd_security.md` (gitignored, local only).
- 2026-09-25 — **Recipe: a plate or volcano does not appear in the interface.** (STE.) A user could not see
  plate `Pw73` for one compound and gene `BNIP3`. The data was correct. A **filter tickbox in the browser**
  hid the row. Check the client filters **before** you doubt the pipeline.
  **Order of checks:**
  1. **Plate date.** `SHOW_PLATE` ticks only the listed blocks. Every other plate starts **unticked**. A date
     entry never ticks a validation plate; only a `validation <date>` entry does (2026-10-09).
     `Pw73` has the date `2026-04-29`, but `SHOW_PLATE` held three August dates. This alone hides a plate.
  2. **Target validation.** `FBXO31_INDEPENDENT_TICKED: false` starts the "FBXO31 independent" box
     unticked, so those genes are hidden on load. `VALIDATED_TARGET_FILE` (`data/validated.txt`, 16 genes)
     **replaces** the dependent list. A gene that is in neither list falls in "other", which has no box
     and always shows.
  3. **MS slider**, then the Activity boxes. The MS slider filters each experiment by its own
     per-(gene,compound,plate) score at `pl[8]`, not by the dot's z.
  **Two facts that speed up the next diagnosis:**
  - **Plates older than the first FBX tranche (`20260601`) are df_raw plates.** Their dates come from
    `_DFRAW_DATE_SRC` in `combine_datasets` (`2026-04-29` = `CLEAN_PROTEOMICS_PATH`, plus `2026-05-20`
    and `2026-05-29`), not from a tranche folder name. Do not look for an FBX file for them.
  - **`FREE_UPSTREAM: true` sets `output.report`, `output.measure`, `output.mscore` and `data.MS` to
    `None`.** Diagnose with `output.compounds_df`, `output.meas` and `output.plate2date`, which survive.
    A row that is present in `compounds_df` passed every server-side filter, so the cause is client-side.
  **Latent issue found while reading the code, NOT the cause here and NOT verified:**
  `combine_datasets` builds the activity fallback with
  `data.MS.sort_values('date').drop_duplicates('compound', keep='last')`, then `fillna`s it onto the
  df_raw report rows. So the **newest** run decides the activity for **all older runs of that compound**,
  and a later line drops every `activity == 'Silent'` row. A compound with more than one run can lose an
  old plate this way. Only df_raw rows use this fallback; FBX rows carry their own activity.
- 2026-09-30 — **RDS copy `px-seracbio-prod` is live, and the secret mechanism is documented.** (STE.)
  The stack `aws-rds/` restored a snapshot of `seracbio-prod` into the VPN VPC: `db.m7g.large`,
  600 GB gp3, Multi-AZ, **private**, force_ssl parameter group, user `seracbio`. Verified: PostgreSQL
  18.3, schema `public` with 10 tables, 14 GB of data in the `postgres` database. The placeholder
  `px-rds` is deleted; its final snapshot `px-rds-final` (20 GB) remains. **The copy improves the
  source in two ways:** the source sits in the **default VPC** and is **publicly accessible**; the copy
  is private and reachable over the VPN only. Raise the public source with the team.
  **Password — SUPERSEDED on 2026-10-01, see the entry below.** It was `manage_master_user_password
  = true` (RDS-owned secret `rds!db-<uuid>`, rotating weekly). It is now a fixed 1Password value.
  `rds/connect2.py` now reads the endpoint, the user and the password from AWS at run time and holds
  **no password**. Run it with `conda run -n ML python rds/connect2.py`; the base environment has no
  `boto3`. **The full mechanism (SigV4, the one-Allow-no-Deny rule, the `kms:ViaService` condition on
  the AWS managed key, and the two separate network needs) is in Part 7 of
  [`docs/aws_architecture_learn.md`](../docs/aws_architecture_learn.md).**
  **Finding to act on:** all three IAM users are IAM users, not SSO, and **two hold
  `AdministratorAccess`**. A colleague therefore needs no new policy, only AWS credentials and the VPN.
  The doc lists three ways to narrow this.

- 2026-10-01 — **Two private databases now run in the VPN VPC. Connection details recorded.** (STE.)
  **This supersedes the 2026-09-30 note that the prod password is RDS-managed.** The master password
  of `px-seracbio-prod` is now a **fixed value shared through 1Password**, not an RDS-managed secret.
  `manage_master_user_password` is gone from `restore.tf`; the provider refuses that flag beside
  `password`, so you omit it rather than set it to `false`. Terraform reads the value from
  `~/.px_db_password`, one line `user:password`, with the same `locals` pattern that `aws-vpn` uses for
  `~/.serac_aws`. **CAUTION: the password now sits in the Terraform state file, and it no longer
  rotates.** The user accepted this so a colleague without an AWS account can sign in. RDS deleted its
  own secret; `MasterUserSecret` reads `null`.

  | Field | `px-seracbio-prod` | `px-seracbio-dev` |
  |---|---|---|
  | Host | `px-seracbio-prod.cfyi0icu0fkt.eu-north-1.rds.amazonaws.com` | `px-seracbio-dev.cfyi0icu0fkt.eu-north-1.rds.amazonaws.com` |
  | Port | 5432 | 5432 |
  | Database | `postgres` | `postgres` |
  | User | `seracbio` | `seracbio` |
  | TLS | required, `sslmode=verify-full` + `global-bundle.pem` | the same |
  | Engine | PostgreSQL 18.3 | PostgreSQL 18.3 |
  | Region / zone | `eu-north-1` / `1b` | `eu-north-1` / `1b` |
  | Class | `db.m7g.large` | `db.t4g.micro` |
  | Storage | 600 GB gp3, Multi-AZ | 20 GB gp3, single-AZ |
  | Data | 14 GB, 10 tables in `public` | empty |
  | Password file | `~/.px_db_password` | `~/.px_db_dev_password` |
  | Test script | `rds/connect2.py` | `python/20261001_test_dev_connect.py` |

  **`px-seracbio-dev` is EMPTY and new** (`dev.tf`), not a restore. It reuses the prod subnet group,
  security group and `force_ssl` parameter group, so a later edit to any of those three changes **both**
  databases. `create_dev=false` removes it; `deletion_protection` is off, because dev is disposable.
  **Trap fixed the same day:** `restore_snapshot_identifier` defaulted to `""`, so a bare
  `terraform apply` planned to **destroy `px-seracbio-prod`**. The default is now pinned to
  `seracbio-prod-copy-20260929`, and a bare plan shows `0 to destroy`.
  **RDS password rule:** printable ASCII, 8-128 characters, but **never** `/ @ " or space`. The first
  1Password value held `@` and the apply failed with `InvalidParameterValue`. Nothing changed on AWS.
  **Both test scripts** read their credential file, accept `--prompt` to type the password instead, and
  prompt on their own when the file is absent. They make **no AWS call**, so a colleague needs only the
  VPN, `psycopg2`, `global-bundle.pem` and the password. CAUTION: `--prompt` fails under `conda run`
  (`EOFError`, stdin closed); use `conda activate ML` first. `python/` is tracked by Git, so never write
  a query result there: `uniquecontrast` holds compound identifiers.

- 2026-10-01 — **The friendly name is live. HTTPS needs a trusted certificate.** (STE.)
  IT added the conditional forwarder, so `https://advantedge.seracbio.com/Px_interface/` loads over the VPN.
  Chrome shows "Not secure" and a line through `https`. The cause is the certificate, not the protocol.
  nginx already serves TLS on 443 and sends 80 to 443. But `aws-vpn/tls.tf` makes a **self-signed**
  certificate, and no browser trusts its issuer. **Facts for the fix (checked 2026-10-01):**
  - The public DNS of `seracbio.com` is at **GoDaddy** (`ns43`/`ns44.domaincontrol.com`). This AWS account
    has only the private zone `advantedge.seracbio.com`. The ACM certificate list in `eu-north-1` is empty.
  - `seracbio.com` has **no CAA record**, so Amazon and Let's Encrypt can issue a certificate for it.
  - The box has no internet egress, so it cannot renew a certificate by itself.
  - Internal ALB price in `eu-north-1` (AWS Pricing API): $0.02394/h (about $17.50/month), plus $0.0076
    per LCU-hour. A non-exportable ACM public certificate is free.
  - A public certificate puts the name in the public Certificate Transparency logs. The name still
    resolves only over the VPN.
  - The live certificate (`openssl s_client`): self-signed, `O=My Company`, `CA:FALSE`, valid 2026-07-16 to
    **2028-10-18**. `CA:FALSE` means it cannot sign other certificates, so a laptop that trusts it trusts
    only this one site.

  **Recipe: trust the certificate on a Windows laptop (no IT, $0, no AWS change).** The user did these
  steps on 2026-10-01, and they worked. Each user does them one time, in Chrome or Edge:
  1. In Chrome, open the site, click "Not secure", then click "Certificate is not valid".
  2. On the Details tab, click Export. Save the file as `advantedge.crt`.
  3. Double-click the file, then click "Install Certificate".
  4. Select "Current User".
  5. Select "Place all certificates in the following store", then select "Trusted Root Certification
     Authorities".
  6. Click Finish, then click Yes at the security warning.
  7. Close all Chrome windows, then open Chrome again.

  The file holds no secret, so a user can send it to colleagues with these steps. Each new certificate
  needs a new import. A change to `tls.tf` makes a new certificate, and so does the renewal before the
  expiry on 2028-10-18. To remove the trust: run `certmgr.msc`, open Trusted Root Certification
  Authorities → Certificates, and delete `advantedge.seracbio.com`.

  **Open decision:** an ACM certificate on an internal ALB (one permanent CNAME at GoDaddy, automatic
  renewal), Let's Encrypt with DNS-01 (free, one TXT at GoDaddy for each renewal), or a certificate from an
  IT internal CA. The recipe above works, so this decision is not urgent. Enable HSTS (item M3) only after
  a trusted certificate is live.

- 2026-10-01 — **Decision: real Px interface files can go on the AWS box.** (STE.) The user decided this,
  because the Basic-Auth password is now shared through 1Password. **Controls:** the box is reachable only
  over the VPN (no public IP), nginx asks for the Basic-Auth password, and TLS encrypts the traffic.
  **Accepted limit:** all users share one password, so the logs cannot show which person opened the
  interface. M365 SSO stays the upgrade. S3 versioning is on, so the bucket keeps every old version of each
  file. **Scope:** the Px interface only (the interface S3 bucket and the EC2). **No change to the assistant
  rules:** the assistant never reads real data, and it tests only with synthetic builds. `CLAUDE.md` still
  says that project data never leaves this machine; that text is not changed. This entry supersedes the
  "synthetic only" rule in the 2026-07-01 privacy bullet, in the 2026-07-16 Step 6 entry, and in the README.

- 2026-10-01 — **Fixed: the full test suite crashed with a segmentation fault.** (STE.)
  **Symptom:** `python -m unittest discover -s tests` stopped in
  `TestStemSharedYmax.test_volcano_base_svg_honors_override`, inside `ElementTree.fromstring`, which
  `_volcano_base_svg` calls. The test passed when it ran alone.
  **Cause:** the RDKit 2025.9.3 pip wheel has `rdkit.libs/libRDKitChemDraw`, which holds a private copy of
  expat and exports 66 `XML_*` functions. If RDKit Draw (through its fontconfig) loads the conda `libexpat`
  first, the loader binds some internal calls of `libexpat` to the RDKit copy (`LD_DEBUG=files` shows a
  "relocation dependency"). A later parse by `pyexpat` then runs mixed code from two expat versions and
  crashes. In the suite, `TestRender` draws thumbnails with RDKit before the first ElementTree parse in the
  same process. No real build showed this crash. A probable reason: the volcano renders run in worker
  processes.
  **Fix:** `functions.py` imports `xml.etree.ElementTree` at the top (the local import in
  `_volcano_base_svg` is gone), so `pyexpat` loads expat first, with correct bindings.
  **Rule:** in each process, import `python.functions` (or `xml.etree.ElementTree`) before
  `rdkit.Chem.Draw`. `from rdkit import Chem` alone is safe, because it does not load the Draw libraries.
  The three notebooks obey this rule (cell 1: `rdkit.Chem`, then `python.functions`).
  **Regression test:** `TestExpatImportOrder` runs the crash sequence in a child process (old code: exit 139;
  new code: exit 0). The suite: 57 tests OK.

- 2026-10-01 — **One-command publish to AWS: `--output_dir <PUBLISH_URL>`.** (STE.)
  `python python/Px_interface.py --config config/config.yaml --output_dir "https://advantedge.seracbio.com/Px_interface/"`
  builds the interface and pushes it to the box. **Flow** (`Px_interface.py`, next to `resolve_n_jobs`):
  1. `resolve_output_dir`: a local path builds there, as before. The config `PUBLISH_URL` (last slash
     optional) builds in `PUBLISH_STAGE_DIR`. Another URL stops the CLI.
  2. `aws_publish_targets`, **before the build**: bucket = `<PUBLISH_PROJECT>-interface-<account>` (account
     from STS), then `head_bucket`; EC2 = the one running instance with tag `Name=<project>-instance`; its
     SSM ping must be Online. Thus git holds no bucket name and no instance ID.
  3. `publish_interface`, after the build: `aws s3 sync <stage>/interfaces/ s3://<bucket>/<PUBLISH_S3_PREFIX>
     --only-show-errors`, with `PUBLISH_EXCLUDE` (`*_2dtest.html`, `volcanoes_px/*.json`). Then one SSM
     `AWS-RunShellScript`: `set -e`, a sync to `PUBLISH_WEBROOT` without `*.html`, a second sync (the HTML
     last), then `chown -R root:nginx` and modes 644/755, as the boot script does. It polls
     `get_command_invocation` until a final status.
  The CLI prints counts only, because file names hold compound IDs. It needs AWS credentials, not the VPN.
  **Config:** 7 `PUBLISH_*` keys at the end of `config/config.yaml`. **Tests:** `TestResolveOutputDir`,
  `TestPublish` (mocked boto3 and subprocess, no network). Suite: 62 tests OK.
  **Live test (synthetic only):** a scratch config with prefix `test_publish/interfaces/` and box folder
  `/var/tmp/px_publish_test/`, so the live site did not change (the live HTML in S3 kept 2026-07-16).
  First run: 18 s in total; 402 files (17 MB) in S3 after 6 s; the EC2 copy took 5 s and found 402 files.
  S3 held none of the excluded files. Second run: the S3 step took 1 s, an unchanged SVG kept its S3 date,
  and the HTML got a new one. So the sync sends only changed files.
  **Also on 2026-10-01:** CLAUDE.md has the user's exception for this publish. The README has a "Publish the
  interface" section and a new RDS section (prod + dev, 1Password passwords, the two test scripts).
  **Facts found:** the `RDS_*` config keys had no reader (only the deleted `px_rds.py` read them), so the user
  had them deleted on 2026-10-01. nginx on the box sent no `Cache-Control` and no `Expires` (fixed the same day: `no-cache`), so browsers
  guess how long a saved copy stays valid (about 10% of the file age); after a publish, a browser can show
  old files until a hard refresh. Both
  `python/20261001_test_*_connect.py` scripts have the RDS endpoint names in their code, so these names are
  in git. `20261001_test_prod_connect.py` prints the first 10 rows, so the assistant never runs it.

- 2026-10-01 — **First real publish: the box is correct, but the build had no volcanoes or thumbnails.** (STE.)
  The user emptied S3 `interfaces/` and the box folder, then ran the real publish. Checked by counts and md5:
  S3 and the box hold the same 3 files as the local build (HTML, `_data.js`, `plotly.min.js`; md5 equal).
  The real build has 11,328 genes, 5,348 compounds, 252 plates and 15 dates (2026-04-29 has 65 plates), the
  same counts as the Dropbox build of 2026-08-18 (`DROPBOX_ML/interfaces/`).
  **Symptom 1 — synthetic plates in the browser** (2026-05-20 with only `Pw02`): the browser used its saved
  copy of the July synthetic `_data.js` (nginx sends no `Cache-Control`). A hard refresh (Ctrl+Shift+R) fixes it.
  **Symptom 2 — no volcanoes and no thumbnails:** with `IFACE_OVERWRITE: false`, `build_interface` loads the
  cached compound panels (`IFACE_DIR/panels.json`), and that path skips the volcano render and the PNG copy.
  `PUBLISH_STAGE_DIR` (`output/`) was empty, so `output/interfaces/` got no `volcanoes_px/` and no
  `srb_png/`. **Rule: a build with `IFACE_OVERWRITE: false` needs a stage folder that already holds these
  files.** The page refers to 6,249 volcano SVGs (all present in the Dropbox `volcanoes_px/`, which has
  6,454) and finds thumbnails as `srb_png/<compound>.png` (all 5,348 present in the Dropbox `srb_png/` and
  in `SRB_PNG_DIR`). `__VOLCANO_BASE__` and `__THUMB_DIR__` are relative (`volcanoes_px`, `srb_png`).
  **Next step chosen by the user:** a full rebuild with `IFACE_OVERWRITE: true` (also `CHEMLIB_OVERWRITE`,
  `UPDATE_PNGS`, `DFRAW_OVERWRITE`), with no delete in S3 or on the box.

- 2026-10-01 — **The CLI now uses `UPDATE_PNGS` and `DFRAW_OVERWRITE`.** (STE.) Before, only the notebook
  called `download_cdd_pngs`, and no code in this repo acted on `DFRAW_OVERWRITE` (the notebook only printed
  it). **Changes:** MAIN calls `data.download_cdd_pngs(params)` after `load_chemical_lib_df`, as notebook cell 3
  does. New `DATA.build_old_df`, called by `load_old_df` when `DFRAW_OVERWRITE` is true: the MS_ML notebook
  recipe (`MS_cytotox` cell 6) as code. It reads 3 old proteomics exports with `fn.load_proteomics_data`
  (2026-04-29: RAW + CLEAN; 2026-05-20 and 2026-05-29: `_DB` + `_CDDVAULT` with `mode='cddvault'`; the
  default `drop_plates` and `collections` equal the values in the notebook), concatenates them, builds MS
  `[compound, ndown, origin, activity, date]`, and writes `DFRAW_PATH` + `MS_PATH`. **Why this recipe:** the
  current files (2026-06-30) have no `date` column in `df_raw` (24,604,663 rows) and MS has 2,277 rows =
  1,617 + 288 + 372, so `MS_cytotox` made them, not `MS_TargetML` (the newer cell also merges FBX, keeps the
  latest batch per compound, and uses the deleted `load_fbx_tranche`). The CLI loads FBX in `load_new_df`.
  Left out: the `data/MS/Px_genes.csv` side file (no reader here). **Checks:** on synthetic frames the port
  gives the same MS and df_raw as the notebook code (`DataFrame.equals`, after a parquet round trip).
  Tests `TestBuildOldDf` (2, mocked exports). Suite: 64 tests OK. All 6 source paths, the CDD token and the
  downloader module exist. **Expected on real data,** if the sources did not change: `> rebuilt df_raw
  (24604663, 11)` and `MS (2277, 5)`. The README lists the four flags and has a CAUTION to back up the two
  files first.

- 2026-10-01 — **Full rebuild + publish: 11,552 files (452 MB); S3 took 150 s, the EC2 copy 76 s.** (STE.)
  **Finding 1 — the box kept the old HTML.** By default, `aws s3 sync` from S3 to a disk skips a file of the
  same size unless the disk copy is newer (the AWS CLI documents this under `--exact-timestamps`). Each new
  HTML has the same size, because only plotly's random div ID changes. So the box got the new `_data.js`
  (new size) but kept the old HTML. **Fix:** `publish_interface` adds `--exact-timestamps` to both EC2
  copies (test assertion in `TestPublish`); the manual README command has it too. A second run of the box
  step then gave the same md5 on the box as locally for the HTML, `_data.js` and `plotly.min.js`.
  **Finding 2 — 239 plates on 14 dates, not 252 on 15.** The `20260817` validation tranche (MEASURE +
  REPORT; 13 plates `Pw###VM{WT,KO,BIND}`) was not in `FBX_DIR`. The user had moved it to
  `AdvantEidge Platform/tmp/20260817` "because it was causing issues", and will move it back. Without it,
  `Pw105VMKO`/`Pw105VMWT` take their 2026-06-01 date again, and the compounds go from 5,348 to 5,346. The
  dates before 2026-06-01 have the same plates as before, so the `df_raw` rebuild kept them. **After the
  move back:** rebuild with `IFACE_OVERWRITE: true`, because the `IFACE_DIR` checkpoint has no 20260817
  data now. Expect 252 plates on 15 dates. The cause of the "issues" is not recorded yet.
  **Finding 3 — the browser cache.** F5 kept the July synthetic `_data.js`. The browser saved it about 77
  days after its last change, so its guessed lifetime is about a week. Ctrl+Shift+R fixes it.

- 2026-10-01 — **Volcanoes do not render on the box: `X-Frame-Options: DENY` blocks them.** (STE.) After a hard
  refresh, the genes and compounds show, but the volcanoes stay blank. **Not a sync problem:** the box has all
  6,254 SVGs (the page needs 6,249, and none are missing) and 5,348 PNGs, and nginx serves SVG as
  `image/svg+xml`. **Cause:** the page shows each volcano in `<object class="vobj" type="image/svg+xml">`
  (`functions.py`), and browsers apply `X-Frame-Options` to `<object>`, `<embed>` and `<iframe>`. nginx sends
  `add_header X-Frame-Options DENY always;` on every response (`/etc/nginx/conf.d/webapp.conf`, from
  `aws-vpn/user_data.sh.tftpl` line 62), so the browser refuses each volcano, also from the same site.
  Thumbnails (`<img>`) and `_data.js` (`<script>`) do not use this rule, so they work. Local tests did not show
  it, because a local server sends no such header. **Fix:** `SAMEORIGIN` instead of `DENY` (other sites still cannot
  frame the interface). **Status 2026-10-01:** the user applied it on the live box in an SSM session (`sed`,
  `nginx -t`, reload); the live 401 response shows `X-Frame-Options: SAMEORIGIN`. The template now has
  `SAMEORIGIN` and also `add_header Cache-Control "no-cache" always;` (revalidate each file, 304 if unchanged),
  with `terraform validate` OK. On the live box, the `Cache-Control` line waits for the user: the permission
  system blocks the assistant from remote shell writes, so the user runs that step. The next `terraform apply`
  replaces the EC2, because `user_data` changed; the new box gets both headers and pulls the build from S3.
  **Resolved 2026-10-01:** the user also added the `Cache-Control` line on the box (backup
  `webapp.conf.bak.20261001`), and after a reload the volcanoes show. The live 401 response has all three
  headers. The nginx access log confirms it: volcano requests 27 × 200, 8 × 206 and 18 × 304 (304 = the
  browser revalidates under `no-cache`, and nginx answers "not changed"). The only error is a missing
  `/favicon.ico`, which does no harm.

- 2026-10-02 — **How to change the interface login (Basic-Auth user name and password).** (STE.)
  **Path:** `~/.serac_aws` (one line `user:$2y$…`) → `ec2.tf` local `webapp_htpasswd_hash` (`trimspace(file(...))`)
  → SSM parameter `/<project>/webapp/htpasswd` → the box copies it to `/etc/nginx/.htpasswd` **at boot only**.
  **Steps:** back up the file; `htpasswd -nB <user> > ~/.serac_aws && chmod 600 ~/.serac_aws` (it asks for the
  password, so the password does not go into the shell history; README and `aws-vpn/instructions.md` now use
  `-nB`, not `-nbB '<password>'`); `terraform plan` + `apply`; update 1Password. **State on 2026-10-02:**
  `terraform plan` (read-only) shows only `aws_instance.main must be replaced` (the header change in
  `user_data.sh.tftpl`; `user_data_replace_on_change = true`), so the next apply also gives the new login at
  once. The fixed IP (`172.20.2.10`) means destroy-then-create, so the site is down for a few minutes.
  **CAUTION (applied only to the box before 2026-10-02 05:43 UTC) — do not restart `provision-webapp` on a box
  whose script is older than the template.** The replacement of 2026-10-02 runs the current template, so a
  restart is safe now; with `user_data_replace_on_change = true`, each applied template change gives a new box. To change only the password without a
  replacement, copy the SSM parameter into `/etc/nginx/.htpasswd` by hand. Found: `~/.serac_aws` had mode 644,
  not 600.

- 2026-10-02 — **Real build restored, and the S3 exposure assessed.** (STE.) **Restored:** the user moved
  `20260817` back and published again (build 2026-10-01 23:07): 252 plates on 15 dates (2026-08-17: 15),
  5,348 compounds. S3 `interfaces/` = local build exactly: 11,605 files (3 + 6,254 SVG + 5,348 PNG).
  **S3 facts (`aws-vpn/s3.tf`):** public access blocked, TLS only, `DenyOutsideAccount`, SSE-S3, versioning
  on, **no lifecycle rule and no network condition** (the code comment still says the design was for synthetic
  data). S3 is not in the VPC and not behind the VPN: only the EC2 traffic uses the S3 gateway endpoint, and the
  publish uploads over the internet. So any principal of this account with S3 read rights can download the
  data from any network, with no VPN and no Basic-Auth (2 IAM users have `AdministratorAccess` with long-lived
  keys). Old versions: 1,055 (269 MB), which include the `_data.js` of the first real publish; delete markers:
  1,039. PNGs: 5,348 (89 MB), the only structures. `_data.js` has no SMILES or InChI, but it has compound IDs
  (821,066 `SRB-` strings) and per-compound values. **To delete the PNGs after the copy gives little:** the site
  keeps working, but a new EC2 starts with no thumbnails, each publish sends all PNGs again, versioning keeps
  hidden copies, and `_data.js` + SVGs stay. **Proposed (not applied):** a lifecycle rule for old versions; a
  bucket policy that permits object reads only through the S3 gateway endpoint; the move to SSO + MFA.

- 2026-10-02 — **Volcanoes blank again after the EC2 replacement: the browser cache, not the box.** (STE.) The
  user applied the login change with a full `terraform apply`, so a new EC2 started at 05:43 UTC. That box is
  correct: `provision-webapp` succeeded on attempt 1; 6,254 SVG + 5,348 PNG; nginx has `SAMEORIGIN` + `no-cache`
  from the template; the new login works. Its access log shows volcano requests 1 × 200, 2 × 206, 24 × 304, so
  the browser reused its saved copies. **Cause:** Chromium does not update `X-Frame-Options` on a saved copy
  from a 304 answer (`kNonUpdatedHeaders` in `net/http/http_response_headers.cc` lists `x-frame-options`). So a
  volcano that the browser saved while nginx sent `DENY` (2026-10-01) keeps `DENY`. **Fix (client):** delete
  the browser's "Cached images and files"; an Incognito window confirms it. Only users who opened volcanoes
  while `DENY` was live see this problem.
  **S3 hardening (user approved items 1 + 2; APPLIED by the user, checked 2026-10-05: laptop `head-object` → Forbidden, laptop list works, box `head-object` works, lifecycle `expire-old-versions` Enabled, 7 days; `terraform plan` = no changes):** `s3.tf` bucket policy statement
  `DenyObjectReadOutsideVpc` (deny `s3:GetObject`/`GetObjectVersion` unless `aws:SourceVpce` = the S3 gateway
  endpoint), and `aws_s3_bucket_lifecycle_configuration.interface` (old versions expire after
  `interface_noncurrent_days` = 7, a new variable; expired delete markers removed; incomplete multipart uploads
  aborted after 1 day). `terraform plan`: 1 to add, 1 to change, 0 to destroy (no EC2 change). After the apply,
  laptop reads of bucket files fail with `AccessDenied` (README updated); the publish still works, because it only
  lists and writes. The plan warning "dynamodb_table is deprecated" comes from `backend.hcl`, not from this change.

- 2026-10-05 — **Signals agent handoff: SSM and password hardening for Px, claims checked.** (STE.) Source:
  `../Signals/wiki/wiki.md`, section "HANDOFF — to the Claude agent of `../Px_interface/`" (2026-10-05).
  **Checked in this repo and in AWS (read-only):**
  1. **Confirmed, the main risk:** `vpn-project-ec2-role` has `AmazonSSMManagedInstanceCore`, which allows
     `ssm:GetParameter` on `*`. `iam simulate-principal-policy`: `GetParameter` is **allowed** on
     `/signals-webapp/api-key`, `/signals-webapp/htpasswd` and any other parameter, through that managed policy.
     So the Px box can read every SSM parameter of the account. (The user deleted `/signals-webapp/api-key`
     on 2026-10-05 for this reason.) Fix: an explicit Deny with `NotResource` = the 3 Px parameters +
     `/aws/service/*`, in `aws_iam_role_policy.ssm_tls`; no EC2 replacement.
  2. Confirmed: `ec2.tf` takes `trimspace(file("~/.serac_aws"))` with no format check; the fallback default is
     the `REPLACEME` placeholder. Fix: a `precondition` with a bcrypt-line regex (plan time only).
  3. Confirmed: `htpasswd -B` uses cost 05 by default (dummy test). Traffic on the box: busiest second 5
     requests, busiest 10 s 11 requests (467 log lines), 2 vCPU, so cost 10 is affordable. A long random
     password matters more.
  4. Confirmed: `fetch_param` writes `webapp.key` and `.htpasswd` with the default mode before `chmod`. Fix:
     `install -m 0600 /dev/null "$2"` first. Changes `user_data`, so it replaces the EC2.
  5. Confirmed: no `limit_req`. Optional; size it well above 5 requests per second per user.
  6. Confirmed: `kms:Decrypt` names `alias/aws/ssm`, which KMS never matches. Fix: the key ARN.
  **Batch A (user approved 2026-10-05): steps 1, 2, 6 — APPLIED (seen 2026-10-07).** `ec2.tf`: Deny statement
  in `aws_iam_role_policy.ssm_tls` (`NotResource` = the 3 Px parameter ARNs + `arn:aws:ssm:<region>::parameter/aws/
  service/*`; actions GetParameter(s), GetParametersByPath, GetParameterHistory, DescribeParameters);
  `kms:Decrypt` now on `data.aws_kms_alias.ssm.target_key_arn`; a `precondition` on `aws_ssm_parameter.htpasswd`
  (each line must match `^[^:\s]+:\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$`). **Checks:** offline test with a
  scratch `terraform_data` config: 1 line, 2 lines, cost 05/10 and trailing blank lines pass; a plain password,
  the `REPLACEME` placeholder and an empty file are refused, and a refused plan prints no input value.
  `terraform plan`: 0 to add, 1 to change (the role policy), 0 to destroy; the check passes on the real file.
  IAM simulation with the new Deny added (`PolicyInputList`), before the apply: the 3 Px parameters and
  `/aws/service/*` allowed; `/signals-webapp/api-key`, any other parameter and `DescribeParameters` explicitDeny;
  `ssm:UpdateInstanceInformation`, `ssmmessages:CreateControlChannel`, `ec2messages:GetMessages` allowed.
  **After the apply (2026-10-07):** `terraform plan` shows no change to the role policy, and the simulation on the
  live policy (no `PolicyInputList`) gives the same results as above. Still open: the user tells the Signals
  agent, so it can make `/signals-webapp/api-key` again and close its cross-stack note.
  **Batch B — TO DO, not started (user decision 2026-10-05: "at some point"):** steps 3, 4, 5 (+ optional 6), in
  one apply at a quiet time, because steps 4 and 5 change `user_data` and so REPLACE the EC2 (fixed IP, a few
  minutes down; the new box pulls the build from S3). (3) the user makes a new login with a long
  random password (20+ characters from 1Password). **Revised 2026-10-09:** keep cost 05 (`htpasswd -nB`), not
  cost 10: nginx checks the hash on each request (304 checks too), and on the box cost 10 takes 61 ms a check
  (cost 05: 2 ms); a long random password already defeats offline guessing. The README keeps `-nB`. (4) `fetch_param` creates its file at 0600 first
  (`install -m 0600 /dev/null "$2" || return 1`). (5) optional `limit_req` (size it well above the measured peak
  of 5 requests per second, or real page loads get HTTP 503). (6) optional one htpasswd line per person (the
  precondition accepts several lines). Check after: `healthcheck.sh`, the page and the volcanoes.
- 2026-10-06 — **Loading screen: the page no longer shows the raw 3D plot while it loads.** (STE.) Problem
  (user screenshot): on AWS, the page showed a 3D plot of all genes in disease colours for a long time before
  the interface came. Cause: the inline `Plotly.newPlot` draws the raw figure as soon as `plotly.min.js`
  arrives. The interface code starts only at DOMContentLoaded, after the deferred `Serac_Px_interface_data.js`.
  The real file is **104 MB** (HTML 3.3 MB, `plotly.min.js` 4.8 MB), and nginx sends it without `gzip`.
  **Reproduced on fake data:** a scratch copy of `make_synthetic` with 3,000 genes (all with MS scores; `tmp/spin`,
  build 27 s, `_data.js` 9.7 MB, padded with a JS comment to the real 104 MB), loaded in headless Chromium at
  6 MB/s with no cache: raw plot from 4.4 s, DOMContentLoaded at 20.8 s, interface at 22.3 s (16 s of raw plot).
  **Fix:** `_LOADING_INJECT` + the "load" listener (see "Interface conventions"). **Check (same load):** spinner
  from 0.08 s; raw plot drawn under it at 3.9 s; last `plotly_afterplot` 22.58 s; spinner gone 22.91 s; the
  final frame is the same as before the fix; the arc angle changes in each capture (45 of 45), so it turns.
  65 tests OK (+`test_loading_screen_first`). README "Browse the interface" has a user note. **To get it on
  AWS:** a rebuild + publish (the HTML changes). The user approved `gzip` in nginx next: see 2026-10-07.
- 2026-10-07 — **gzip in nginx: code done, apply by the user.** (STE.) User decision: add compression before the
  next interface publish, as the long-term fix for the slow load (the spinner only hides the wait). Change in
  `aws-vpn/user_data.sh.tftpl`, HTTPS server block: `gzip on; gzip_comp_level 4; gzip_types application/javascript
  text/javascript image/svg+xml; gzip_vary on;` (nginx always compresses HTML when gzip is on). **Measured (sizes and
  times only):** laptop, `_data.js` 104 MB → `gzip -1` 26.7 MB 1.19 s, `-2` 25.4/1.20, `-3` 24.6/1.46, `-4`
  22.6/1.52, `-5` 21.6/2.02, `-6` 21.2/2.89, `-9` 20.5/12.58. Box (t3.micro, 2 vCPU Xeon 8259CL 2.5 GHz, read-only
  SSM): `-1` 26 MB 1.28 s, `-2` 25/1.37, `-4` 22/1.76, `-6` 21/3.42. So level 4 sends about 12.5 MB/s, faster
  than the VPN; level 6 sends about 6 MB/s and can be slower than the VPN. **Not `gzip_static`** (pre-compressed
  `.gz` from the publish CLI): only about 1.5 MB less than level 4, but it adds `.gz` copies to make and sync, an
  order rule in the box sync (HTML `.gz` last) and stale `.gz` files if a file changes outside the CLI. The box
  nginx has the module (`--with-http_gzip_static_module`), if the file becomes much larger. **Box facts:** nginx
  1.30.3; `nginx.conf` has no gzip lines (no duplicate directives); `mime.types`: js → `application/javascript`,
  svg → `image/svg+xml`. Volcano SVGs: 6,254 files, 253 MB, 40 KB mean, 3.0× smaller at level 1 (faster hover);
  thumbnails: 5,348 PNGs, 89 MB, not compressed again. **Checks:** rendered template `bash -n` OK; nginx block
  braces 4/4; `terraform validate` OK; `terraform plan`: 1 to add, 0 to change, 1 to destroy (`aws_instance.main`;
  `user_data` forces the replacement). No local nginx, Docker or Podman, so no local `nginx -t`; the box runs
  `nginx -t` before it starts nginx, and `healthcheck.sh` shows nginx FAIL if the config is bad. **Expected:** a
  full load moves about 25 MB, not 112 MB (an estimate from the sizes, not an end-to-end measurement).
  **APPLIED and VERIFIED (2026-10-09, read-only SSM):** the box launched 2026-10-08 04:59 UTC; `nginx -T` shows the
  4 gzip lines; the spinner build is live (`id="px-loading"` in the served HTML); access log for `_data.js`:
  2 × 200 with 22.63 MB sent (not 104 MB) and 3 × 304 (0 bytes), so browsers keep their copy between visits.
- 2026-10-09 — **Interface password: the user does not have the plain text.** (STE.) `~/.serac_aws` holds only
  the bcrypt hash (one-way), so it cannot go into the login window. Metadata only (no secret read): the SSM
  parameter `/vpn-project/webapp/htpasswd` is at version 2, last changed 2026-10-02 07:43 +02:00 (the user's own
  login change); `terraform plan` = no changes, so the local file is the same hash. The 2026-10-08 gzip apply did
  NOT change the login; successful `_data.js` loads after it confirm that the login works. So the box accepts
  the password typed on 2026-10-02. If 1Password does not have it, the user sets a new one (README "Change the
  interface login", now with the exact `systemctl restart provision-webapp` command through `aws ssm
  send-command`, because the box reads the parameter only at boot). bcrypt on the box (Python `crypt`, dummy
  password): cost 05 = 2 ms, cost 10 = 61 ms a check → recommendation: cost 05 + a random password of 20+
  characters (batch B step 3 revised). Hints aligned to `htpasswd -nB <user>`: `variables.tf` description (was
  `-nbB`, which puts the password on the command line) and the `ec2.tf` precondition message (was `-nBC 10`).
  `terraform validate` OK; `terraform plan` = no changes.
  **Resolved:** the user set a new login (SSM parameter version 3, 2026-10-09 10:00 +02:00) and confirmed it works.
- 2026-10-09 — **New validation data wired in (`VALIDATION_DIR` = `JSC_Demo`), code done; Dropbox build by the
  user.** (STE.) Request: update the interface (local / Dropbox first) with the new validation data in
  `JSC_Demo/20261006`; "we now have different dates for the validation". **Findings (aggregates only):** the files
  have NO date column, so the folder date is the only date. The validation REPORT has 151 contrasts, 68 compounds,
  WT 68 / KO 67 / BIND 16, `target` can list several genes (`STAT2;PDCD2L`; not used by the build). It holds all 48
  contrasts of `20260817` again, RE-ANALYSED (13,873 MEASURE rows with other logfc/pvalue, 27 change
  significance), plus 7 contrasts already in older tranches. 61 plates: 15 …VM (dated 2026-08-17), 7 primary
  references (Pw50, Pw82KO 06-01; Pw83 05-20; Pw108 06-17; Pw163/166 07-24; Pw226 08-14), 39 new (37 `Pw…VD` /
  `DG…VD_<well>` validation plates, Pw44KO, Pw42WTNOFAIMS); 2 contrasts have no plate in the name. Its MSSCORE is
  per target (40 rows: target, msscore, associationscore). `JSC_Demo/20260817` = `Data_Prototype/20260817` minus a
  bad header row. **Also found:** `Data_Prototype/20261006` is a NEW primary screen (928 contrasts, 816 compounds,
  20 plates such as `DG30_A02_Pw292`, WildType HepG2; MEASURE 1.98 GB vs 10 GB for all older tranches; MSSCORE
  renames `association_score` → `associationscore` and drops genetic/literature scores, harmless: the y-axis comes
  from OpenTargets). The user chose to include it (its plates → 2026-10-06). **User decisions:** new plates only get
  the validation folder date; one validation block per date; read JSC_Demo through `VALIDATION_DIR`. **Old rule
  would have** moved the 15 …VM plates and the 7 primary plates (with all their compounds) to 2026-10-06. **Checks:**
  73 tests OK; synthetic build with a validation dir renders; headless Chromium: blocks "validation 2026-05-20 (5)",
  "2026-06-20 (2)", "2026-06-25 (2)", then the dated blocks; ticking one block parent ticks only its stem; no JS
  errors. **To build (user):** `IFACE_OVERWRITE: true` (new tranches), `UPDATE_PNGS: true` (new compounds), then the
  Dropbox command in the README. Expected notes in the log: per-target MSSCORE skipped; about 0.8–0.9 M MEASURE rows dropped as
  older copies (the 48 contrasts in BOTH 20260817 folders, 398,523 rows each, plus 7 older contrasts); 2
  no-plate contrasts dropped.
- 2026-10-09 — **Why the `UPDATE_PNGS` step is slow (diagnosed, no code change).** (STE.) `download_cdd_pngs`
  walks the WHOLE CDD saved search (`CDD_SEARCH`, 17,400 molecules), not only the interface compounds. A PNG on
  disk is a local skip (fast). A new PNG is a CDD async render job (`~/CDD_Vault_API/python/download_cdd_structures.py`
  `fetch_one`: submit, then poll `/exports/<job>` with 0.3 → 2 s backoff): 12 workers give about 2–4 new PNGs per
  second (measured from the progress lines). The printed ETA uses the average rate, fast skips included, so it is
  too low while a run of new molecules is in progress. HTTP 429 = the CDD rate limit; `fetch_one` does not retry,
  so those PNGs wait for the next run. HTTP 400 = CDD refused the job (often a molecule with no structure).
  `data/srb_png` held 14,840 PNGs before this run (written 2026-05-12: 10,097; 06-25: 1,836; 06-30: 329; 08-10:
  2,316; 08-13: 10), so about 2,500–3,500 library molecules were new since August: a one-time catch-up. Only about
  140 of them are interface compounds (730 of the 870 new-set compounds had a PNG); the build draws a missing
  thumbnail with RDKit. Possible change (not approved): download only the interface compounds, and retry a 429.
- 2026-10-09 — **Filter defaults for the Dropbox build with the 2026-10-06 data.** (STE.) Request: open the
  interface with only the "validation 2026-10-06" plates ticked, Activity Single + Low (no change), all DepMap
  dependency, confidence and LoF benefit boxes, and target validation "FBXO31 dependent" only. **Code change:**
  the JS forced every validation plate off, and the target-filter defaults were fixed in `build_interface`.
  Now `SHOW_PLATE` takes `validation YYYYMMDD`, and four new config keys hold the Activity / DepMap / Confidence /
  LoF defaults (see Interface conventions). **Config set:** `SHOW_PLATE: [validation 20261006]` (2026-08 builds
  used `[20260812, 20260813, 20260814]`), `ACTIVITY_DEFAULTS: [Single, Low]`, `DEPMAP_DEFAULTS` /
  `CONF_DEFAULTS` / `LOF_DEFAULTS: []`; `FBXO31_INDEPENDENT_TICKED: false` was already set. **Real plate2date
  (build of 2026-10-09 14:54, plate IDs and dates only):** 325 plates, latest 2026-10-06. That date has 59 plates:
  38 validation plates (KO 21, WT 17) in 21 stems, all new, so the block ticks 38 plates; and 21 plates with no
  suffix: the 20 primary-screen plates plus `Pw42WTNOFAIMS`. That plate stays in the "2026-10-06" date block,
  unticked. Adding `WTNOFAIMS` to `VALIDATION_PLATE_SUFFIXES` would move it to a stem `Pw42`, but the suffixes
  also set compounds_df `is_primary` / `is_completion` and the cached panels, so that change needs
  `IFACE_OVERWRITE: true`. Decision open (user). **Checks:** 79 tests OK; headless Chromium on a synthetic build
  with the real filter keys: only the validation block ticked, Activity Low + Single, all DepMap / Confidence /
  LoF boxes, target validation "FBXO31 dependent" only. **Follow-up the same day:** config `LABELS_ON` for the
  Labels eye toggle (set to `true`, no change). Synthetic check: `false` opens with the eye shut and 5 labels
  (dependent only), and one click gives 264; `true` is the reverse. 80 tests OK. **Then the user set**
  `SHOW_PLATE: [validation 20261006, 20261006]` to tick the new primary screen too: 59 plates on the real
  plate2date (38 validation + 20 primary + `Pw42WTNOFAIMS`, which is in the date block, so it is ticked either way).
- 2026-10-12 — **Validation: show every tested target, both batches (done; the user confirmed the Dropbox build: "It works like a charm").**
  (STE.) Report: for the 2026-10-06 validation, the STAT2 panel showed 2 of the 4 compounds that the REPORT
  targets at STAT2. Asks: a `target` can name 2 genes (`;`); show both batches of a compound (001 and 002).
  **Cause (aggregate check on the 2026-10-09 checkpoint):** 10 STAT2-target contrasts; 4 in the panel (2 hits +
  their stem partners); the 6 others had STAT2 measured but not significant-down (6 of 6), and all compounds
  are in the library. The panel listed hits only, and the build did not read `target`. Batches were not the
  cause: the only compound with 2 batches has them on different plates. **Fix:** validation-target rows (see
  Interface conventions). **Real-data preview (same checkpoint):** 177 target (gene, contrast) pairs, 40 genes,
  149 contrasts; +71 rows, 36 (gene, compound) pairs, 25 genes. STAT2 4 → 10 contrasts (2 → 4 compounds);
  PDCD2L 25 → 29 (11 → 13). **Checks:** 86 tests OK; headless Chromium on the synthetic build: gene 0's panel
  shows compound 8 in two stems, batch -001 (Pw21VD) and -002 (Pw22VD), each primary + WT + KO, "not
  significant". **To build:** `IFACE_OVERWRITE: true` (compounds_df and the panels change); the log line
  `> validation targets: added N tested-target rows` should show about 71.
- 2026-10-12 — **AWS security: what is decided and what is left (status check, read-only).** (STE.) **S3** (entry
  2026-10-02 "S3 exposure assessed"): items 1 + 2 applied 2026-10-05 and live today: bucket policy statements
  `DenyNonTLS`, `DenyOutsideAccount`, `DenyObjectReadOutsideVpc`; lifecycle `expire-old-versions` Enabled, 7 days;
  versioning Enabled; public access block 4/4; 1 old version of `_data.js` (younger than 7 days, as designed).
  Item 3 (SSO + MFA, plan 2026-09-23) is NOT done: `sts get-caller-identity` gives an IAM user, so the CLI still
  uses a long-lived admin key. That key can still list and write the bucket and change its policy from any
  network; a write is a supply-chain path, because the box copies the bucket into its web root at boot.
  **Box, batch B:** step 3 done 2026-10-09 (new login, cost 05); steps 4 (0600 secret files, replaces the EC2),
  5 (`limit_req`, optional) and 6 (per-person logins, optional) open. **Batch A:** applied; the user still has to
  tell the Signals agent. **Older deferred items (2026-07-16 review, no decision):** state bucket MFA-delete,
  access logging, dedicated CMK; HSTS only after a trusted certificate (M3).
- 2026-10-12 — **Plate links: `…/Px_interface/#Plate=20261006` (code done; publish by the user).** (STE.) Request:
  select plates through the URL, e.g. `…/Px_interface/Plate=20261006`. The wiki strategy (2026-07-01 deep link)
  is the URL hash; the path form gives a 404 (nginx `try_files $uri $uri/ =404`) and would need a `user_data`
  change (EC2 replacement). **User decisions:** the hash form; a date follows the `SHOW_PLATE` rule
  (`20261006` = date block, `validation20261006` = validation block, a plate name = that plate). **Change (JS
  only, `functions.py` hash module):** `Plate=` alias, `linkPlates`, no-match note, keep omitted keys,
  `hashchange` listener, Link via `history.replaceState`. **Checks:** 87 tests OK (escape warnings as
  errors: the template is a normal string, so a JS regex needs `\\d` in the source); headless Chromium on the
  synthetic build: date block, validation block, both, plate name, no match (default kept + note), a mixed
  list, a hash change in an open tab (no reload, pin kept) and the Link button all behave. **To use:** render
  again (no `IFACE_OVERWRITE` needed: the HTML only), then publish to AWS and/or Dropbox.
- 2026-10-12 — **`#Labels=false` link (code done; render + publish by the user).** (STE.) The user confirmed the plate
  links work, then asked for `#Labels=false` = the Labels eye shut. Change in the hash module and the session
  `apply()` (see Interface conventions, deep link). **Checks:** 88 tests OK; headless Chromium on the synthetic
  build (validation 2026-05-20 block): eye open 267 labels; `Labels=false` / `labels=OFF` eye shut, 5 labels
  (FBXO31 dependent only); `Labels=true` 267; a hash change in an open tab 267 → 5 without reload; Link writes
  `&labels=false`. **Test-setup note:** a synthetic build whose config has no `LOF_DEFAULTS` gets the old
  default `[Yes]`; no synthetic gene has `Yes`, so `_resolve_defaults` gives `[]` and the page hides every gene
  (0 labels). The real config sets `LOF_DEFAULTS: []` (all ticked), so it is not affected.
- 2026-10-19 — **Dropbox access on the cluster (STE).** The work moved from the laptop to the cluster ("bizon").
  **Working tree at session start:** `.git` and some folders came from the laptop at HEAD `81c7f77`, but `python/`,
  `docs/`, `wiki/`, `aws-vpn/` and `requirements.txt` were still the 2026-10-01 files (equal to `75220e6`). They were
  restored from HEAD (no loss). The untracked `python/px_rds.py`, `python/20261001_test_connect.py` and
  `tests/test_px_rds.py` (removed in HEAD) are still on disk. **Change:** config `DROPBOX_BACKEND` (`rclone` |
  `local`; no key → `local`), `DROPBOX_REMOTE`, `DROPBOX_LOCAL_ROOT`; `functions.py` `dbx_target` / `dbx_open` /
  `dbx_glob` / `dbx_push` (rclone `cat` / `lsf` / `rcat`). The helpers are path-aware: only a path under
  `DROPBOX_LOCAL_ROOT` goes to rclone, so a local path (MS_ML data, the fixture, a local copy of `FBX_DIR`) works
  in the same config. `load_new_df` lists each tranche folder one time into `TRANCHE_CSVS` (an `rclone lsf` takes
  ~0.9 s; the old code listed a folder up to 5 times), and `_fbx_csv(files, kind)` picks from that list.
  `_load_src` reads a file one time (callable `usecols`), because a stream cannot be read two times.
  `EXPORT_COMBINED` writes with `params.dbx_push`. Notebooks: `MS_Interface` `OUTPUT_DIR = 'output'`;
  `MS_Prioritization` loads `PARAMS` (globals shim kept) and uses `params.dbx` / `dbx_push`; its pptx goes to
  `output/Claude_ppt/`. **Real-Dropbox smoke test:** 14 FBX + 2 validation tranches found in 16 s; a REPORT and a
  CDD Vault export read through rclone. **Cost:** a build streams ~13 GB (`FBX_DIR` 11.2 GiB, the two DB exports
  0.9 + 0.5 GB) into memory, one file at a time; the cluster has 377 GB RAM, and the largest file is 2.4 GB.
  **Tests:** 94 OK (+6 `TestDropboxAccess`; one runs load + combine through a fake rclone and compares the
  result with the local build). The `ML` env has no `boto3`, so the tests ran with a stub module.
- 2026-10-21 — **RDS as the Px source: what the database holds (STE; schema and aggregates only, no rows read).**
  Request: build and publish the interface from RDS instead of Dropbox, with a local copy of what RDS lacks.
  **Reach (from the cluster):** the live `seracbio-prod` (public address) times out on 5432; the private copy
  `px-seracbio-prod` (172.20.7.x, VPN path) is open, but it is the 2026-09-29 snapshot. Setup of 2026-10-19 is
  done on the cluster (`~/.px_db_password`, `~/.aws`, `aws`, `terraform`, `boto3`, the research JSON).
  **Tables (`public`):** `px_fbx_measure` (54.8M rows, 14 GB; numbers as `varchar`, all parse; `significant`
  '0'/'1') = FBX_MEASURE; `px_fbx_report` (6,486 rows; no `target`) = FBX_REPORT; `px_fbx_glues` (no `plate`)
  + `px_fbx_glues_report` (has `target`; 151 contrasts on 2026-12-01, 192 on 2026-12-02) = the VALIDATION_DIR exports; `px_fbx_msscore` only the
  20 plates of 2026-10-06. Not for the interface (2026-12-01: `px_ubiquitinomics` now planned for the Compound tab,
  see "Px database: the ubiquitinomics tables"): `px_ip`, `px_ubiquitinomics`, `opentarget`, `maintable`,
  `px_ms_score_glues` (40 rows: per-target scores of the validation, like the skipped Dropbox per-target MSSCORE;
  `pg_class.reltuples` showed 0 because the table was never analysed — use `count(*)` for small tables). `px_fbx_measure_284busy` is **malformed** (no column holds a contrast, no numeric
  `logfc`; its contrasts do not match `px_fbx_report_284busy`); its plates are not in the interface.
  **No table holds a date**, so the plate dates (now the Dropbox folder names) need another source.
  **Duplicates:** 336 contrasts were uploaded two times; each (contrast, gene, pg) has 2 rows with different
  values (a re-analysis) — keep the higher `id`, like "newest tranche wins". The report has the same 336.
  **MS score:** `ms_score = -log10(pvalue) * -logfc` on the significant, logfc<0 rows, unclipped: exact
  (<5e-13) and the same rows as the Dropbox MSSCORE for 06-23, 07-06, 07-14, 08-13 (17 rows off) and 10-06.
  So compute it from the measure table. The Dropbox MSSCORE files have no `logfc`/`pvalue`.
  **Coverage (contrasts, vs the Dropbox tranches):** equal for 06-23, 07-06, 07-14, 07-24, 08-13, 10-06 and
  both validation folders (via `glues`); in 07-24, 87 MSSCORE rows on 4 contrasts have no RDS match (values). Missing in RDS: 06-01 (303 of 305), 06-16 (all 335),
  06-16_02 (all 336), 06-17 (143 of 144), 06-30 (384 of 528), 08-12 (20), 08-14 (49), 08-17 (1): about 1,240
  contrasts for a local copy. Some 08-12 / 08-14 contrasts have other values in RDS than in those tranches'
  own files (ms_score up to 25 apart): resolve with the full newest-wins comparison. RDS has 35 plates that the
  last build does not have (Pw189-Pw249, 16 of them `VD_WT`/`VD_KO`). Old df_raw plates: RDS has 41 of 97,
  but df_raw is already local (`DFRAW_PATH`). Scripts: scratchpad `rds_*.py` (aggregate prints only).
  **Load note:** three `count(DISTINCT (...))` on the 55M-row table ran >11 min with 34 GB of temp files
  and were cancelled; one hash pass (`GROUP BY uniquecontrast, plate`) or a filter first is enough.
  **Built (same day):** the RDS `id` is the database's own insert number (Dropbox export ids 102M, RDS 157M for
  the same rows), so "max id = newest insert" holds; tranche 06-23 is identical in both (376,896 rows, zero
  difference). `COPY ... TO STDOUT CSV` streams ~34 MB/s (px_fbx_measure ~3.4 min); the tables keep the export
  schemas (same dtypes as the Dropbox CSVs). `glues` also holds re-uploads (224k extra rows); 10 contrasts are
  in both the main and the glues tables. `build_px_archive` (14.3 min): `PX_DATES` = 9,099 experiments (6,667
  FBX; 25 df_raw rows with no plate have no date); **706 compound batches ran on plates of different dates**, so
  the file keys on the experiment (contrast), with the batch as a column. Archive = 1,570 FBX experiments, 13.2M
  measure rows (332 MB). **p-value parse bug (old, also in the Dropbox path; fixed 2026-10-21):** the exports and
  the database store p-values as plain decimals (no exponent); pandas' default float parser cuts a decimal after
  ~17 digits, so every p < ~1e-17 read as `0` (and p ~1e-15 kept 2 digits). Symptoms: 2,789 archived MSSCORE rows
  with "p = 0" (true -log10 p 16-66), and 599 RDS contrasts with an infinite formula score. In the last build those
  points sat at the `meas` p-floor, i.e. at the top of their volcanoes. Fix: `float_precision='round_trip'` in
  `fn.rds_table` and in the Dropbox tranche reader (tests: `TestExactPvalueParse`). Postgres itself holds no
  p = 0 (smallest significant-down p 5.9e-74). The older MSSCORE exports cover only some contrasts
  (283 archived contrasts with significant-down rows have no MSSCORE row): the archive keeps exactly the
  exported rows.
  **Verified (same day; scratchpad builds of the interface inputs + `compare_iface.py`, `diff_tranches.py`,
  `diff_ids.py`, `diag_report.py`; counts only).** The exact parse changes no gene or panel value of the
  Dropbox build (the scores come from the exports), but it moves 530,891 volcano points: 37,994 points in 1,870
  contrasts on 125 plates sat at the p-floor 1.57e-76 (-log10 p 75.8), and their true median is 20.2; the other
  points move by 9 % of p or less. RDS build vs Dropbox build (both exact): the same 9,074 experiments (6,667
  FBX = 5,097 database + 1,570 archive; 1,194 undated database experiments skipped); R2, association score,
  disease area and the dates of all panel plates are equal; 245 experiments have other measure rows, none of
  them archived, and each Dropbox build copy is its folder's copy. Causes, all database data ("RDS wins"):
  (a) 218 main-table experiments of folders 20260812 (171) and 20260814 (47), plates Pw207, Pw208, Pw209,
  Pw213, Pw222: one upload at ids 178.1M-180.9M, after the rest of those folders (<= 171.7M) and before the
  10-06 folder (>= 183.2M), so a later re-analysis that Dropbox lacks; 41 have another row count; panel logfc
  moves up to 2.14 and ms_score up to 28.2. (b) 27 validation experiments of 20261006 (validation), plates
  DG45VDA01KO/WT, Pw124VDWT, Pw145VDKO/WT, Pw156VDWT, Pw166: the glues table holds two identical uploads (one
  contrast three) that agree with no Dropbox file, and the ids do not give the order; for the Pw166 one, the
  database copy is the 07-24 analysis, and the validation folder has a newer one. (c) The database report has
  other `nr_down` (155 experiments), `activity` (54) and `time` (190; no code reads it) on Pw140-Pw227; a change
  to or from `Silent` adds or removes panel rows. (d) The formula fills gaps in the MSSCORE exports, which skip
  whole plates (Pw164 in 07-24, Pw179 + Pw188 in 08-12) and the `Silent` contrasts: 1,975 panel hits of 93
  experiments get a score (1.67-147) where the last build had none. (e) A glues-only experiment (Pw108) lost
  the score of its 06-17 export: **fixed** — the archive keeps the MSSCORE rows of each experiment that the main
  tables lack (4 rows), and `load_rds_fbx` drops an archived score only where the formula gives one (test
  `test_glues_contrast_keeps_exported_score`). After the fix: 278 genes with another ms_score (higher mostly
  from Pw207, Pw164, Pw188; lower mostly from Pw207-Pw222), 5 genes only in RDS and 1 only in Dropbox; panel
  rows 388,706 vs 388,106. **Not a difference:** on Pw105VM, 40 panel rows show another contrast label, but the
  two contrasts have equal logfc and ms_score (an exact tie that the input order breaks). A compare of
  compounds_df must key on (gene, compound, plate, uniquecontrast): 4 keys on Pw105VM hold two contrasts.
- 2026-10-23 — **Validation volcano different from the user's reference plot: two causes, the data are correct
  (STE; one compound, stem DG25VDA01 WT/KO, report targets MAP2K6 + MAP2K3; yes/no checks only).** All copies
  (Dropbox 20261006 (validation) export, database glues upload, the Dropbox and the RDS build) hold the same
  values, and the heights in the 2026-10-23 inputs equal the reference. (1) **Stale base-volcano cache:**
  `fn._volcano_base_cache_fname` keys on the experiment + render settings, not on the data, so a rebuild keeps
  an image whose data changed. The WT image dates from 2026-10-19 (old parse: MAP2K6 and MAP2K3 read as p = 0,
  drawn at the 75.8 floor); the KO image was rendered again on 2026-10-23 only because its stem y-max salt
  changed (about 53, from the WT's new exact maximum). In the 2026-10-23 build, 1,898 of 7,171 panel volcanoes
  have other data than the 10-19 inputs, and 1,654 of them keep an older image. (2) **Colour rule:** the
  export/database flag `significant` = adjp < 0.05 and |logfc| >= 1 (exact on this experiment); the interface
  colours every gene by it, so MAP2K3 (logfc about -0.9) is "not significant". The reference plot colours only
  the report targets with adjp < 0.05, no logfc limit: this agrees exactly on WT and KO (inferred; the user to
  confirm). The database also holds a primary experiment of this compound on Pw211 that has no `PX_DATES` date,
  so the build skips it. Script: scratchpad `diag_volcano.py`. **Fixed (same day):** the base filename now
  carries `fn._volcano_data_hash` (genes, logfc, pvalue, significant; a sum of row hashes), so a data change
  renders again and the same data stays a cache hit. All names change one time, so the next build renders every
  base (the old files stay in `volcanoes_px/`, unused). Tests: `TestVolcanoDataHash`,
  `TestRender.test_volcano_rerenders_on_data_change` (fails without the hash); 108 OK. With the fix, the 5
  volcanoes of this stem get new names, and the new WT render puts MAP2K6 and MAP2K3 at the reference heights
  (shared y-max 53.8). `docs/INTERFACE.md` §4 and §7 updated. **Decision (user, same day): targets-only
  colour** on the validation volcanoes: `px.volcano_colour` -> `meas.volcano_sig` (a report target with adjpval
  < `VOLCANO_TARGET_ADJP` 0.05, any logfc; other experiments keep `significant`), passed as
  `plot_3d_interface(volcano_sig_col=)`; the data hash covers it. The panel hits keep `significant`. Tests:
  `TestVolcanoColour`, `TestValidationDir.test_volcano_colours_targets_only` and
  `test_validation_volcano_svg_colours_targets_only`; 111 OK. Not published yet.
  **Second reference (same day; a second compound, WT, batch 001 on Pw145VDWT and batch 002 on DG45VDA01WT):** the
  reference colours PDCD2L, STAT2 and GLTP. Heights agree. GLTP is not a report target (no validation contrast in
  the database has GLTP as a target), so "targets only" makes it grey. Tested on the three reference WT volcanoes:
  **H1** = targets with adjp < 0.05 + genes flagged on the plate AND in a primary screen of the same compound
  gives all three exactly; H2 (also flagged in the KO) gives 1 extra; flag + targets gives 3-7 extra.
  **User: no change for now.** STAT2 on the primary of that compound (batch 001, Pw101): not flagged (adjp < 0.05 yes,
  |logfc| >= 1 no, down). The database has no Pw101 at all: it lacks the whole 2026-06-16 folder (Pw101 = 48
  experiments there), so the build takes this experiment from `data/px_archive/` (the Dropbox export).
  **2026-10-26, from `px_fbx_glues` directly (every upload):** GLTP **is** flagged significant in all four
  validation experiments of that compound (Pw145VD WT/KO, DG45VDA01 WT/KO; adjp < 0.05, |logfc| >= 1, down); PDCD2L
  only on the two WT plates; STAT2 on none (WT: adjp < 0.05 but |logfc| < 1). The user expected GLTP "not
  significant"; the data say otherwise. `vignettes/RDS_extraction.ipynb` (rebuilt 2026-10-26 at the user's request):
  ee23985d params + `px_fbx_glues` (replaced a `Path(__file__)` cell that fails in Jupyter), 78044839 the table
  (logfc / adjpval / flag per gene and plate), new 5c1e7a90 one volcano per validation plate. For it,
  `fn.plot_volcano` got `key=` (select by plate or contrast), `sig_col=` (colour by a flag column, max per gene,
  as the interface volcano) and a gene list (each ringed + labelled); defaults unchanged (`TestPlotVolcano`).
  **2026-10-26, user request: show the control compounds by default.** New config `CONTROLS_ON: true` (absent =
  true) -> `plot_3d_interface(control_default_on=)`; before, `build_interface` always passed `False` (controls
  hidden until the "control" tickbox was ticked). Test `TestRender.test_controls_shown_by_default`; 116 OK.
- 2026-10-26 — **MS score scale: the axis is 0-212, not 0-100 (STE; counts, gene names and axis maxima only).**
  User: "it should go from 0 to 100, with KDM1B as the only gene at 100". **Now:** z = per-gene max of the raw
  score; the FBX side (RDS formula + archive) is not clipped, the legacy side (`load_old_df`) is clipped to
  [0, 100]. Builds 10-21 (Dropbox and RDS) and 10-23 (RDS): max 212.0 = KDM1B (rank 1), 76-81 genes > 100,
  **274-277 genes at exactly 100** (the legacy clip). **Legacy p-value bug (same as the FBX one, not fixed):**
  `fn.load_proteomics_data` reads the 3 old exports with the default parser; 522 significant-down df_raw rows
  read p = 0 (true p down to 1e-72; 38,673 of 65,523 export rows use an exponent, the rest plain decimals), so
  their score is inf, then 100. With the exact p and no clip: legacy max 263.2 (BCL6); 4 legacy genes (BCL6,
  STAT1, ZFP36L2, GSPT1) score above KDM1B's 212, from 5 experiments that no FBX copy replaces; only 1 of these
  5 rows had a lost p (the clip hid the other 4). **Platform scales (RDS):** `px_fbx_msscore.ms_score_percent`
  (also in every Dropbox FBX MSSCORE export) = `100 * (ms_score - plate min) / (plate max - plate min)`, exact on
  all 11,577 rows (one gene at 100 on each plate). `px_ms_score_glues` (= the 40-row per-target MSSCORE of the
  validation folder 20261006: target, msscore, associationscore): 11.6-100, KDM1B the only target at 100. It
  covers every validation target (40 = all targets of `px_fbx_glues_report`; WT 40, KO 39, BIND 16; the 16 of
  folder 20260817 included), one score per target although 13 targets have 2-13 validated compounds.
  **Not reproducible from the data (user asked, same day):** tested the raw score, the per-plate/contrast/stem/
  condition min-max and rank scales, p and adjp, WT/KO/BIND and WT-KO terms on the Dropbox validation MEASURE
  and on `px_fbx_glues`, per-gene aggregates over all primary MSSCORE rows (platform `ms_score_percent`
  included), the validated compound's primary rows, percentiles over all genes; best Spearman 0.78 (primary,
  significant-down, mean -log10 adjp), no exact fit. Example of the gap: msscore MAP2K3 > MAP2K6, but MAP2K6 is
  the stronger hit on the validation plates. `associationscore` ~ OpenTargets max `overall_score` (Spearman
  0.94, not exact: another release or filter). Ask the data team for the msscore code. The user's sheet shows
  the same values as the file (21 rows, all digits shown). **Estimate from the 20261006 data alone (user asked,
  same day): not usable.** Validation folder (150 per-target features: WT/KO/BIND, score, p, logfc, rank,
  share of the experiment's degradation, number of degraded proteins): best single Spearman 0.56; best
  two-feature fit R2 0.40, leave-one-out mean |error| 16.5 points (max 48) vs 21.3 when every target gets the
  mean. The 10-06 primary plates: only 14 targets have significant rows (Spearman <= 0.78, deviations to 70).
  Scripts: scratchpad `ms_1006_*.py`. **RDS holds the primary MSSCORE of 20261006 (checked 2026-10-26):**
  `Data_Prototype/20261006/20261006_FBX_MSSCORE.csv` = `px_fbx_msscore` LEFT JOIN `opentarget` ON
  `approvedsymbol = genes` (all 9 columns, 11,577 rows, same ids; numbers within 5e-13; `associationscore` =
  `opentarget.associationscore` for all 2,932 genes, the 106 empty ones are not in `opentarget`). The formula
  on `px_fbx_measure` gives the same rows and `ms_score` + 256 rows of 22 experiments that the export leaves
  out: on each plate the experiment of the first `CONTROLS` compound (20; the second one stays), and 2 others.
  With them the per-plate percent moves up to 26 points, so take the percent from `px_fbx_msscore`. Older
  tranches have no MSSCORE table in RDS: formula = exact `ms_score`; the percent needs the export's row set. **Options on exact data:** A = 100 x
  score / top of all data -> only BCL6 at 100, KDM1B 80.6 (rank 5); B = 100 x score / FBX top (KDM1B), clip
  100 -> 5 genes at 100; C = platform per-plate percent, gene max -> 95 genes at 100. KDM1B is the only gene at
  100 only on the platform (FBX) data. `MS_Prioritization.ipynb` filters `mscore.ms_score > MS_CTF` (3 cells), so
  a scale must stay in the interface (z + MS slider) and keep `mscore` raw. Scripts: scratchpad `ms_*.py`.
  **Sources of the current z (user asked, 2026-10-26; the rebuild = the 10-23 `iface_df` for all 11,342 genes):**
  we compute `-log10(p) x -logfc` ourselves on the RDS `px_fbx_measure` (`fn.ms_score_rows`, no clip; the build
  does not read `px_fbx_msscore`) and on the legacy df_raw (clip 0-100). The 1,570 FBX experiments that RDS lacks
  keep the platform `ms_score` of the Dropbox MSSCORE exports (archive). z from: RDS formula 5,477 | exports 876 |
  legacy 4,770 (274 at exactly 100) | 0 for 219 (significant up rows only). 10,300 genes have an FBX score, 823 a
  legacy score only; of the 7,053 with both, the legacy score is higher for 3,947. Scope: RDS 4,957 experiments /
  144 plates (2026-06-23..10-06; `px_fbx_msscore` holds only its 820 of 10-06, 3,038 genes), archive 1,570 / 41
  (06-01..08-17), legacy 2,432 / 83 (04-29..05-29); the 140 experiments of the RDS glues tables get no formula
  score (2 genes take z from 4 archive rows). z > 100: RDS 48 (KDM1B 212), archive 33, legacy 0 (clip). Scripts:
  scratchpad `ms_sources.py`, `ms_sources_scope.py`. **All Dropbox FBX MSSCORE csv (cell 5e4b6f85, 2026-10-26):**
  13 files (FBX_DIR 20260601..20261006; 20260817 has none), 340,042 rows, 4,964 experiments, 10,287 genes, max
  212.0, 76 genes > 100. No experiment is in 2 tranches (20260616 and 20260616_02 hold different ones). The 10-06
  file has `associationscore`; the 12 older ones have `association_score`, `genetic_score`, `literature_score`.
  **Decided (user, 2026-10-26):** z = `px_ms_score_glues.msscore` for a validation target, else the max FBX primary
  `ms_score` (all primary screens), else 0; fix the legacy p = 0 bug (round_trip parse + df_raw rebuild).
  **Decided and built later the same day** (see "Where we are now", New MS score): raw scale (0-212), FBX wins
  and the legacy score fills only the genes with no FBX score (about 830), no cut at 100, the MS slider filters
  each experiment (positions fixed). Facts for it: the FBX exports hold no validation-suffix plate; the highest export score
  outside the 40 targets is 211.7 (EFNA1), and 69 non-target genes are above 100; the legacy fill max is 206.0
  (FEM1A); exports-only vs the current RDS formula: 9,867 genes equal, 352 lower, 67 higher (re-analysed
  experiments and rows that the exports skip). Scripts: scratchpad `ms_plan_facts.py`, `ms_scale_facts.py`.
  **Built (2026-10-26): the legacy exact parse.** `fn.load_proteomics_data` reads the raw table with
  `float_precision='round_trip'` (its only caller is `build_old_df`; test `TestExactPvalueParse.
  test_legacy_export_exact`, where the default parser gives p = 0 for 5.9e-31; 125 tests OK). The df_raw file
  keeps the old p until a rebuild with `DFRAW_OVERWRITE: true` (back up `DFRAW_PATH` + `MS_PATH` first).
  Notebook cell 8f8f9afb of `RDS_extraction.claude.ipynb`: `leg` = df_raw of the 3 exports with the exact p
  (`dropna`, as `load_old_df`), `leg_ms` = `fn.ms_score_rows` on it (significant down, not clipped). Checked on
  fake exports only (scratchpad `test_leg_cell.py`). `leg_ms` keeps the legacy experiments that an FBX copy
  replaces in the build (`combine_datasets` drops those rows).
- 2026-10-26 — **Association score of the FBX exports: one value per gene, from the RDS `opentarget` table (STE;
  counts and gene names only).** User: are all genes covered, can a gene have different values? No FBX REPORT has
  the score. It is in the FBX MSSCORE exports: `association_score` in 12 tranches, `associationscore` in 20261006,
  so `fbx_ms` (cell 5e4b6f85) holds two columns. **One value per gene:** 10,045 genes, each with one value in all
  340,042 rows (no change across rows, plates, experiments or tranches). Every value equals
  `opentarget.associationscore` in RDS (one row per gene, 30,468 genes; `nameassociation` = its disease), in all 13
  tranches. **Coverage:** 242 `fbx_ms` genes (1,995 rows) have no value: 37 multi-gene groups (`;`) and old or
  alias symbols (e.g. AES, ADSSL1) that neither OpenTargets source holds; a gene has the value in all its rows or
  in none. Interface genes (11,342): FBX value 10,045; RDS `opentarget` 11,013; `OT_CACHE` (the y-axis now)
  10,553, so 789 get y = 0; none of the three 329 (69 with `;`). **Versus the y-axis now** (`OT_CACHE` max
  `overall_score`; equal to `iface_df.association_score` for all 11,342 genes): 10,553 genes in both, Spearman
  0.930; the RDS value is lower for 10,080 (median |diff| 0.067, p90 0.165); genes above 0.6: RDS 2,778, OT
  3,807. In `mscore`, `association_score` is empty on the legacy rows, and in rds mode also on the formula rows
  (`fn.ms_score_rows` has no such column). Scripts: scratchpad `assoc_check.py`, `assoc_check2.py`.
  **Chain checked (2026-10-26):** `px_fbx_msscore` has no association column (its 2,932 genes with a value via
  the `opentarget` join equal the exports); `px_ms_score_glues.associationscore` = `opentarget` for 39 of 40
  targets, and the 40th (HSPB11) is not in `opentarget`. Interface coverage: `px_ms_score_glues` > `px_fbx_msscore`
  > Dropbox exports = 10,046 of 11,342 genes (1,296 missing: genes no FBX export holds); `px_ms_score_glues` >
  RDS `opentarget` = 11,014 (328 missing: 69 multi-gene `;` groups + old or alias symbols such as ADSSL1, AES,
  ARNTL, ASNA1; 313 have an MS score > 0, 18 > 50); `OT_CACHE` (y now) = 10,553 (789 at y = 0). User decision:
  `px_ms_score_glues` > `opentarget`; built the same day (`ASSOC_SOURCE`). Scripts: scratchpad `assoc_chain.py`,
  `assoc_code_check.py`.
- 2026-11-19 — **CDD dates for the undated database experiments (STE; the port of the MS_ML change of the same
  day, user request).** See "Where we are now". Changed: `fn.cdd_px_sources`, `fn.cdd_pair_value`, `fn.fbx_dates`
  (new; the same code as MS_ML), `DATA.load_rds_fbx` (scope + `CDD_DATES`), `OUTPUT.combine_datasets` (rds plate
  dates), `DATA.__init__` (`CDD_DATES = {}`), config `PX_DATES_FROM_CDD` / `CDD_PX_PROTOCOL`, README ("CDD
  dates"). `CDD_VAULT` / `CDD_TOKEN_FILE` are read with defaults (7108, `~/.cdd_token`). Checks: 158 tests OK;
  on real data 823 experiments dated, 20 new plates. No notebook change: the notebook calls the same methods.
- 2026-11-19 — **Publication dates of the Px plates (user question; read-only, counts only).** Searched RDS,
  Dropbox and CDD; only Dropbox has them (see "Where we are now"). The CDD `Date` is a batch date, not the
  screen day: corrected the docstrings (`fn.cdd_px_sources`, `fn.fbx_dates`, `load_rds_fbx`), the config
  comment, the README and the test text. No code change.
- 2026-11-25 — **Explorer plot PNG button (STE; user request).** See "Where we are now". Changed: `_INTERFACE_INJECT`
  (CSS `.disp-dl`, the `#plot-dl` button, JS `plotPng` / `drawKey` / `trimWhite`), README ("Save the plot"),
  docs/INTERFACE.md ("PNG button"), test `test_plot_png_button`. No change to the build or the data.
- 2026-11-25 — **Modebar dock (STE; user request).** See "Where we are now". Changed: `_INTERFACE_INJECT`
  (JS `positionModebar`, called by `positionSizeLegend`; CSS for the upward modebar tips), README, docs/INTERFACE.md
  ("Modebar dock"), test `test_modebar_docked_above_size_key`. No change to the build or the data.
- 2026-11-25 — **Modebar camera saves the plot only, at 300 dpi (STE; user request).** See "Where we are now".
  Changed: `_INTERFACE_INJECT` (JS `modeBarButtons` with `plotOnly`, `savePngHook`, `plotPng(only)`, `tagDpi`;
  CSS `.modebar-btn.busy`), `plot_3d_interface(png_dpi=300)` -> `__PNG_DPI__`, `build_interface` reads config
  `PNG_DPI`, config `PNG_DPI: 300`, README, docs/INTERFACE.md ("Modebar camera", `PNG_DPI`), test
  `test_modebar_camera_saves_plot_only`. No change to the data.
- 2026-11-25 — **Pin search: paste a list (STE; user request).** See "Where we are now". Changed:
  `_INTERFACE_INJECT` (the `#gene-search` placeholder and tip; a `paste` listener after `wireSearch`), README
  ("Pin a list of genes"), docs/INTERFACE.md ("Pin search: paste a list"), test `test_pin_search_pastes_a_list`.
  No change to the build or the data.
- 2026-11-25 — **Hot-target count (user question "86 targets?"; counts only).** The config `HOT_TARGETS` CSV has
  89 rows and 89 different genes: no blank, no repeat, also in any case. `genes_ori` also has 89 different names;
  `genes` differs from `genes_ori` in 16 rows. The page built 2026-11-25 08:56 holds 70 of the 89 in
  `__HOT_TARGETS__`; the other 19 are not in the page data.
- 2026-12-01 — **RDS check for the Compound tab v2 (STE; user request; aggregates only).** See "Where we are now".
  Found the empty `target` (genes in `target_`), the ubi / shared differences inside molecules and the two
  `batch` forms. No code change.
- 2026-12-01 — **`target_` fallback (STE; user decision).** `load_rds_fbx` fills the empty `target` of
  `px_fbx_glues_report` from `target_` and drops `target_`. Changed: Px_interface.py (`load_rds_fbx` + docstring),
  README (`rds` source), test `test_glues_report_target_from_target_`. The next build with `IFACE_OVERWRITE: true`
  keeps the validation targets.
- 2026-12-01 — **Compound tab report columns (STE; user decisions).** See "Where we are now". Changed:
  functions.py (`REPORT_STATUS_COLUMNS`, `REPORT_TEXT_COLUMNS`, `plot_3d_interface` columns default + `rep` + codes;
  page JS `CT_WAIT`, `ctCell`, `ctRank`, Next step / Comment cells and text sort), Px_interface.py
  (`tested_target_pairs`, `_cols`, `rep_st`, a note for an old checkpoint), config `COMPOUND_TABLE_COLUMNS`,
  tests/make_synthetic.py (report columns), tests, README, docs/INTERFACE.md.
- 2026-12-01 — **What ko_1 / ko_2 mean (user question; aggregates only).** Not per batch: ko_2 is YES also in the
  131 rows of molecules with one batch. Not two KO proteomics runs: each batch has at most one KO contrast (66
  batches have one; the contrast names end in KO, never KO1 / KO2). wt, ko_1, ko_2 are YES in all 151 rows, written
  by the loader (no column default), so the data cannot separate the meanings. bind_1 / bind_2 are always opposite
  (exactly one YES per row) and do not follow the BIND experiments (3 of 16 molecules with one have bind_1 YES; 5
  without one have it). Best reading: report-sheet flags (two KO lines or repeats; one binding choice in two
  columns). Only the table owner can confirm.
- 2026-12-01 — **How to read a Compound tab row (STE; user question; no gene, compound or plate named, user
  request).** See Interface conventions. Checks: RDS and checkpoint queries with flags and counts only (scratchpad
  `row_trace.py`, `ko_presence.py`, `old_target_check.py`, `target_loss_check.py`).
- 2026-12-01 — **px_ubiquitinomics format (STE; user questions; aggregates only).** New section "Px database: the
  ubiquitinomics table": columns, gene names (';', repeats from isoforms), how to query a gene and a molecule, name
  counts. The ubiquitinomics item of "Where we are now" now holds only decisions, open points, plan and notebook state.
  Scratchpad checks: `ubi_check*.py`, `ubi_names.py`, `ubi_ambiguity.py`, `multi_gene_check.py`, `multi_gene_pg.py`,
  `user_query_check*.py`.
- 2026-12-02 — **px_fbx_glues_report reloaded; two-gene rows stay as they are (STE; user proposal; aggregates only).**
  The user proposed one row per gene. The checks show that the build already splits `target` at ';', and that one
  row per gene would lose 2 of 37 Compound tab rows. The table changed: `target` filled, `target_` gone, the 38
  molecules without a target removed (72 experiments in no table). See "Where we are now". No code change.
  Scratchpad checks: `glues_multi_gene2.py`, `glues_coverage.py`, `glues_rename_check.py`, `glues_gone_main.py`,
  `glues_user_row*.py`, `target_loss_check2.py`.
- 2026-12-02 — **Cause of the "no volcano" two-gene row (STE; user report; no names).** The 2026-12-01 target of that
  batch used ':' between its two genes, so the build made one gene with the joined name. Today's table uses ';'.
  See "Where we are now". Scratchpad checks: `glues_pg_names.py`, `ct_panel_match.py`, `ct_bad_row*.py`,
  `two_gene_scope.py`.
- 2026-12-02 — **':' guard in `_glues_report` (STE; user decision).** A ':' in a px_fbx_glues_report target reads
  as ';'. Changed: Px_interface.py (`_glues_report` + docstring, `load_rds_fbx` docstring), README (`rds` source),
  new test `test_glues_report_colon_separator` (negative check: it fails with the old function). 166 tests OK.
  Not committed.
- 2026-12-02 — **Ubiquitinomics report table found (STE; user request; aggregates only).** The report is
  `px_ubiquitinomics_glues_report`; `px_ubiquitinomics` now holds only its 29 experiments (the old 147 are in
  `px_ubiquitinomics_backup`). It covers all 31 Compound tab rows, one experiment each, all '15min'. Open point (a)
  closed; (b) and the Bz time stay open. Correction: `significant` is 'true' / 'false' in lower case. See "Where we
  are now" and "Px database: the ubiquitinomics tables". No code change. Scratchpad checks: `ubi_glues_schema.py`,
  `ubi_glues_counts*.py`, `ubi_sig*.py`, `ubi_glues_ct.py`.
- 2026-12-02 — **Ubiquitinomics plots in the Compound tab built (STE; user go "please go ahead with
  implementation"; aggregates only).** User decisions: show the 2 Bz experiments (" · Bz" in the title); the report
  time wins over the `_60` in their names; cell `eefcf55c` lists the conflict rows for the table owner. Changed:
  Px_interface.py (`ubi_experiments`, `DATA.load_rds_ubi`, `load_new_df`, `get_iface` checkpoint, `build_interface`),
  functions.py (`write_ubi_plots`, `_ubi_plot_svg`, `_ubi_site_positions`, `_ubi_site_label`, `plot_3d_interface`
  args, CSS, JS `ubiHtml` / `placeUbi` / `loadUpos`, `ctDetailHtml`), config (`UBI_REPORT_TABLE`, `UBI_SITES_TABLE`),
  README (rds source, Compound tab, Notebook, prune), tests (178 OK). Headless check of a synthetic page (fake ids):
  the two bars, time order, the Bz title, red sites, pins, "no site", no bar for a batch without plots, no console
  error (that check had no error collector; the re-run of 2026-12-03 with one found none). The scratch copy `vignettes/MS_Interface.claude.ipynb` was in commit e018f2b, so its delete after the apply
  shows as "D" in git status. Not published, not committed. See "Where we are now" and "Px database: the
  ubiquitinomics tables". Scratchpad: `ubi_page_build.py`, `ubi_page_check.py`, `ubi_other_check.py`, `cdp.py`,
  `ubi_real_render.py`.
- 2026-12-03 — **Compound tab "Explorer plates" box (STE; user request; user decisions in "Where we are now";
  aggregates only).** Changed: functions.py (filter line box + plate count, `ctPlateHit`, `ctPlateKey`, `ctVisible`,
  `ctDetailHtml`, `ctRender`, `ctShow`, the hash module `dec` / `linkPlates` / `parseHash` / `buildHash`, the session
  `apply`), README (Link to plates, Compound tab, Link button), tests (179 OK). `node --check` of the page scripts: OK.
  Headless check of the synthetic page (fake ids, with an error collector): a typed link with a space and a plate
  in lower case ticks the box and shows exactly the expected rows (214 = 214); the open rows show only these
  plates; untick = all rows; Link writes `cp=0` only with the box off; a new link in the open tab applies (117 =
  117); `cp=0` unticks; an unknown plate keeps the box and is named in the note; no console error. Not published,
  not committed. Scratchpad: `plate_check*.py`, `plate_filter_check.py`, `ubi_page_check2.py`.
- 2026-12-04 — **Compound tab search chips (STE; user request and decisions in "Where we are now"; aggregates
  only).** Changed: functions.py (CSS, the search line + chip line, the chip functions, `ctVisible`, `ctDetailHtml`,
  `ctPlateHit` takes a plate set, the hand-over from Explorer), README (Compound tab Pin bullet, the hand-over),
  tests (180 OK). `node --check` of the page scripts: OK. Headless check of the synthetic page (fake ids, error
  collector): each chip kind and their union give exactly the expected rows (computed from `__GENE_COMPOUNDS__`);
  a date as YYYYMMDD pins its 2 date-block plates; paste "2 of 3 pinned · not found"; × and clear; text + chips;
  Escape; plate-matched rows show only the pinned plate (8/8), gene-matched rows keep all volcanoes (4/4); the
  "Explorer plates" box check still passes; no console error. Not published, not committed. Scratchpad:
  `chip_check.py`, `chip_check2.py`.
- 2026-12-04 — **Compound PNG check (STE; user question).** The CDD PNG folder ends on 2026-10-19
  (`UPDATE_PNGS` false); the interface folder holds 595 RDKit drawings and no CDD PNG for them. Details in "Where
  we are now". Corrected the `SRB_PNG_DIR` note in "Interface conventions" (no longer the MS_ML folder).
- 2026-12-05 — **CDD PNG download fixed (STE; user error report).** HTTP 404: CDD removed the saved-search route
  `/searches/{id}/molecules`. `download_cdd_pngs` now asks `/molecules?names=` for the library compounds without a
  PNG; `CDD_SEARCH` removed from the config; docs and test updated; 180 OK; live check in a scratch folder OK.
  Also found: `data/srb_png` lost about 5,200 PNGs in a refill on 2026-10-19; the MS_ML folder has 4,092 of the
  7,623 missing library PNGs. Not committed.
- 2026-12-05 — **Load for 20 users at once (STE; user question).** Static site; the server only sends files;
  first load about 28 MB a person (25.3 MB of it the gzip data file). Details in "Deployment / webapp architecture".
- 2026-12-07 — **Link to the Compound tab (STE; user request "view=compound").** No code change: `#Tab=Compound`
  (2026-11-12) already does it, and the last build (2026-12-05) has it. Headless check of the synthetic page (fake
  ids, error collector): no key = Explorer; `#Tab=Compound` and `#tab=compound` open the tab with its rows; with
  `Plate=` the "Explorer plates" box is ticked; a new hash in an open page switches the tab both ways;
  `#View=Compound` and `?view=compound` open Explorer (not keys); no console error. Offered `View=` as a second
  name and a link that fills the Compound search; the user answered "Very good" and asked for the next change, so
  no `View=` for now. Scratchpad: `tab_link_check.py`.
- 2026-12-07 — **Compound tab: MLN column removed (STE; user request).** Changed: config
  `COMPOUND_TABLE_COLUMNS`, the code defaults in `Px_interface.py` and `functions.py`, the `tested_target_pairs`
  docstring, README (column table, default list, how to show MLN again), `docs/INTERFACE.md`, test
  `test_compound_table_page` (cols, rep). 180 tests OK. Headless check of the synthetic page (fake ids, error
  collector): 8 status columns without MLN; 13 header cells = the cells of each row = the colspan of an open
  row; sorts by SHARED and Primary; no console error. Not published, not committed. Scratchpad: `mln_col_check.py`.
- 2026-12-09 — **Ubiquitinomics plot download (STE; user request).** Changed: functions.py (`VDL_ICON`, `volEl`,
  new `ubiMarks`, `placeUbi` uses it, `volTitle`, `saveVolcanoPng`, `ubiHtml`), README (Save a volcano, the
  Ubiquitinomics bullet), `docs/INTERFACE.md` (Download), tests (`test_client_wired` no-site line, new
  `test_plot_download`; 181 OK). `node --check` OK. Headless check of the synthetic page (fake ids; the save dialog
  replaced by a stub that reads the PNG): 2 + 1 plots with an icon; PNG 1080 x 1170 with 3,038 red site pixels, and
  5,516 dark-blue pixels after a pin; the volcano PNG still saves; a row without a site of its gene gives "no site:
  …" in the PNG; no console error. Not published, not committed. Scratchpad: `ubi_dl_check.py`, `ubi_dl_*.png`.
- 2026-12-09 — **One batch not in the interface: undated experiments (STE; user question; no id; flags and counts).**
  Cause and the candidate date rules in "Where we are now". No code change. Scratchpad `batch_trace*.py`.
- 2026-12-09 — **A second batch not in the validation plates: the same cause (STE; user question; no id).** Rule B
  dates its one experiment, rule A does not. See "Where we are now". Scratchpad `batch_trace9.py`.
- 2026-12-09 — **Rule B built: the DG plate at the start of a plate name gives the CDD date (STE; user decision).**
  Changed: functions.py (`cdd_pair_value`), README (CDD dates), tests (new
  `TestCddDates.test_dg_plate_at_the_start_of_the_name`; 182 OK). Real flow: +11 dated experiments (9 validation,
  2 on `DG38_A01_Pw193`), none lost. Not rebuilt, not published, not committed. See "Where we are now".
- 2026-12-09 — **KO question for one batch (STE; user question; no id; flags and counts).** The batch has no KO
  experiment in any table or the archive. The status columns of `px_fbx_glues_report` are per molecule, so the
  Compound tab can show a KO status for a batch without a KO experiment. See "Where we are now".
- 2026-12-09 — **Showing the undated experiments: implications (STE; user question; counts only; not built).** +410
  experiments (405 validation, 5 primary), 34 new plates with no date, 339 gene dots rise on the z axis; rule A:
  +61, no new plate, 20 dots rise. Corrected "368 primary" (most are on validation plates). See "Where we are now".
- 2026-12-09 — **Config `PX_KEEP_UNDATED` built (STE; user decision).** Changed: Px_interface.py (`load_rds_fbx`,
  `resolve_plate_defaults` + its call), config (`PX_KEEP_UNDATED: true`), README, `docs/INTERFACE.md`, tests (2 new;
  184 OK). Side finding: 4 panel plates of the current build have no date, because the database name differs from
  the `PX_DATES` name by an underscore. Not rebuilt, not published, not committed. See "Where we are now".
- 2026-12-09 — **Compound tab validation box: only the rows with a validation ✓ (STE; user request + choice).**
  Changed: functions.py (`ctBuild` `r.vt`, `ctVisible` `mv`, the box tooltip), README, `docs/INTERFACE.md`, tests
  (2 lines; 184 OK). Headless check OK on the fixture page. Not published, not committed. See "Where we are now".
- 2026-12-09 — **KO volcanoes after the `PX_KEEP_UNDATED` rebuild (STE; user question; no id; plate names and
  flags).** The open row of the batch shows 3 KO volcanoes, all of the other batch of the molecule (2 new); the batch
  itself has only a WT volcano. An open row shows all batches of the molecule. The 08:38 build lacks the validation
  box change. See "Where we are now".
- 2026-12-09 — **Primary column against the primary box (STE; user question; no id; counts).** The column takes
  any batch and also a not-significant volcano; the box takes a significant hit of the row's own batch. 10 of 35
  tested-target rows have a ✓ and leave with only "primary". User decision: no change. See "Where we are now".
- 2026-12-09 — **1Password and the site login: research (STE; user request; no change).** 1Password fills a form
  in the page, not the Basic Auth sign-in box. A `/dev/login` page needs a cookie login on the server (small
  service + nginx `auth_request`). See "Where we are now".
- 2026-12-09 — **Dev site cookie login built (STE; user decision "yes please"; not applied, not committed).** New
  `aws-vpn/px_login.py`; changed `user_data.sh.tftpl` (key, nginx map + login locations + check server, unit),
  `ec2.tf`, `variables.tf` (`dev_login_hours`), `publish_interface` (EC2 check), README, `instructions.md`,
  `docs/aws_docs.md`, tests (5 new, 1 changed; 189 OK). See "Where we are now".
- 2026-12-09 — **EC2 replacement time (STE; user question; measured).** Second apply with the fixed template:
  sites down about 6 min (15:48:53-15:54:59 UTC), mostly the S3 copy of both sites before nginx starts. Both
  sites checked OK. `instructions.md` now says about 6 min (was 2-3 min). See "Where we are now".
- 2026-12-09 — **Login page look + production login (STE; user request + choices "One upload to S3",
  "Production too"; built; not applied, not committed).** `px_login.py` (both sites, the mockup look), template
  (production cookie check, `^(/dev)?/log(in|out)$`, `/login/` files, S3 `login/` sync), `login_hours` (was
  `dev_login_hours`), `publish_interface` docstring, README, `instructions.md` (upload commands), `aws_docs.md`,
  the two architecture docs, tests (`TestLogin`, 5; 189 OK). See "Where we are now".
- 2026-12-09 — **Login pages applied (STE).** The user applied the login page change (new EC2 19:07 UTC):
  "It works great".
- 2026-12-09 — **Compound tab: "validation" also shows the primary volcanoes (STE; user request; built; not in the
  page yet).** Changed: functions.py (`ctDetailHtml` rule, validation box tooltip), README, `docs/INTERFACE.md`,
  test line in `test_compound_table_page` (189 OK). Headless check on the synthetic validation fixture OK. See
  "Where we are now".
- 2026-12-09 — **A no-level hit that the volcano draws as not significant (STE; user question; no change).** No
  activity in the REPORT -> `CT_NOLVL` passes every Activity state; 3 GNAS rows in the experiment, the volcano
  draws their mean; the report names a target, so only the target is red. See "Where we are now".
- 2026-12-09 — **A PLCB1 row with no activity level and a red "not significant" point (STE; user question; no
  change).** Same no-level cause (a hit on Pw147, the primary-screen attach row, no activity); the red point is a
  target context row (colour: adjpval < 0.05; label: `significant`); on 91 of 392 plates the `significant` flag
  has almost no logfc limit (68.9 % of hit rows inside ±1). See "Where we are now".
- 2026-12-09 — **The "no level" Activity box (STE; user request; built, not published).** Compound tab: the last
  Activity box shows or hides the hits with no activity and the tested targets with no experiment; "none" now
  hides every row; start state from config `ACTIVITY_NO_LEVEL` (default true). Tests 190 OK; the headless counts
  match a separate count. See "Where we are now".
- 2026-12-09 — **Compound tab "-" rows (STE; user request; built, not published).** One row with gene "-" for
  each batch with no hit (no significant-down gene with a non-Silent REPORT activity in any experiment), its
  volcanoes under the Silent Activity box (unticked at load); controls and contaminants out; config
  `COMPOUND_SILENT_ROWS`; checkpoint `silent_df.parquet` (needs an `IFACE_OVERWRITE` build). Tests 192 OK; headless
  check on synthetic pages only. See "Where we are now".
