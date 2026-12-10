# Px_interface

Standalone repo for building the **per-gene 3D Px interface** — the interactive
`Serac_Px_interface.html` (dots = one per gene on SAR predictability × OpenTargets
association × MS score, with compound panels, volcanoes, structure thumbnails,
pin/hide, filters, session save/load, and CSV export).

Extracted from `MS_ML` so the interface can be built and iterated on its own. The
rendering engine is [`python/functions.py`](python/functions.py) (`fn.plot_3d_interface`);
the driver is [`vignettes/MS_Interface.ipynb`](vignettes/MS_Interface.ipynb).

## Setup

```bash
# dedicated env (never use base conda)
conda create -n px python=3.12
conda activate px
pip install -r requirements.txt
python -m ipykernel install --user --name px --display-name "Python (Px)"
```

One external dependency: `serac_df` in the build cell calls `get_df` from the
sibling **CDD_Vault_API** repo, reached via `sys.path` → `~/CDD_Vault_API/python`.
Clone that repo next to this one (and set up its `~/.cdd_token`) if you run the
build branch. The load branch (`IFACE_OVERWRITE=False`) does not need it.

## Run

### CLI

The build/render pipeline runs headless via [`python/Px_interface.py`](python/Px_interface.py).
The script self-locates the repo root and `chdir`s there, so it can be launched from **any**
working directory:

```bash
conda activate px
python python/Px_interface.py
```

| Flag | Default | Purpose |
|---|---|---|
| `--config` | `config/config.yaml` | path to the YAML config |
| `--output_dir` | `output` | base dir for the HTML + volcanoes (`interfaces/` is created under it), or the config `PUBLISH_DEV_URL` to build and publish to the dev site on AWS (see "Publish the interface") |
| `--promote` | off | no build: push the `PUBLISH_STAGE_DIR` build to production (`PUBLISH_URL`); stops if the dev site does not show that build |
| `--show_plate` | config `SHOW_PLATE` | Plates that start ticked, comma-separated: a date (`YYYYMMDD`), `validation` (all validation plates) or `validation YYYYMMDD` |

Four config flags set what the CLI rebuilds (the notebook uses the same flags):

- **`CHEMLIB_OVERWRITE`** — get the compound library from CDD Vault again; `false` loads the saved CSV.
- **`UPDATE_PNGS`** — get new or missing compound PNGs from CDD Vault into `SRB_PNG_DIR`. It does not
  download a PNG again if the file already exists.
- **`DFRAW_OVERWRITE`** — rebuild `df_raw` and `MS` from the three old proteomics exports (2026-04-29,
  2026-05-20, 2026-05-29), and write them over `DFRAW_PATH` and `MS_PATH`. The FBX tranches are not in
  these files; the build loads them separately.
- **`IFACE_OVERWRITE`** — rebuild the render inputs, the compound panels, the volcanoes and the thumbnails
  (see below).

> **CAUTION:** `DFRAW_OVERWRITE: true` replaces the files at `DFRAW_PATH` and `MS_PATH`. Make a copy of
> them before the first run.

The build reads two kinds of tranche folders (date-named subfolders, `YYYYMMDD…`):

- **`FBX_DIR`** — screen tranches (`*_FBX_REPORT.csv`, `*_FBX_MEASURE.csv`, `*_FBX_MSSCORE.csv`). A plate
  gets the date of its folder. If two folders hold the same plate, the later folder gives the date.
- **`VALIDATION_DIR`** — validation exports (`*_REPORT.csv`, `*_MEASURE.csv`, with the plate in the
  contrast name). A folder date goes only to plates that have no date yet, so re-runs and primary-screen
  references keep their first date. The Plates filter shows all validation stems in one "validation"
  dropdown, in plate-number order, with no dates (2026-11-04).

If a contrast is in more than one folder, the build keeps the rows of the newest folder. It skips a
per-target MSSCORE (no contrast column) and drops a contrast with no plate in the file or in its name.
The REPORT `target` column names the gene(s) that each experiment tests (`;` between genes). Each target
gene's panel shows that experiment, also when the gene is not significant ("not significant" tag), and
it shows every batch of a compound. A change to this data needs a build with `IFACE_OVERWRITE: true`.

### Dropbox access (the cluster)

The Dropbox path keys in the config (`DROPBOX_*`, `PX_2026*`, `FBX_DIR`, `VALIDATION_DIR`, `PX_PARQUET_DIR`) keep
the laptop paths (`/mnt/c/Users/gtamo/Serac Biosciences Dropbox/...`). The cluster has no Dropbox client, so the
build reads these files with `rclone`, the same way as MS_ML. `DROPBOX_BACKEND` selects the method:

- **`rclone`** (the cluster) — a path under `DROPBOX_LOCAL_ROOT` maps to the remote `DROPBOX_REMOTE`
  (`.../Serac Biosciences Dropbox/Serac_team/x` → `dropbox:Serac_team/x`). `rclone cat` streams the file into
  memory, so nothing goes to the local disk. A path outside `DROPBOX_LOCAL_ROOT` stays a local path.
- **`local`** (or no key) — read every path from the disk: a laptop with the Dropbox client, or the test fixture.

`load_params` binds three readers: `params.dbx(path)` opens a file for pandas, `params.dbx_glob(dir, pattern)`
lists a folder, and `params.dbx_push(df, path)` writes a DataFrame (`.csv` or `.parquet`). The build lists each
tranche folder one time (about 1 s for each `rclone lsf`). It streams all the tranches and the two DB exports,
about 13 GB (2026-10). The one-time setup of the `dropbox:` remote and its team `root_namespace` is in the MS_ML
README, "Pulling data files from Dropbox".

> **CAUTION:** `params.dbx_push` to a Dropbox path (for example `EXPORT_COMBINED`) writes into the company Dropbox.

On the cluster, `--output_dir` is a local folder, because there is no Dropbox folder to write into. To put the
interface in the Dropbox ML folder, see "Publish the interface".

### Px data from RDS

The FBX tables (measure, report, MS score) can come from the Px database `px-seracbio-prod` (PostgreSQL,
over the VPN) instead of the Dropbox tranche folders. `PX_SOURCE` in the config selects the source:

- **`rds`** — `load_new_df` reads `px_fbx_measure` + `px_fbx_glues` (the validation exports, with the plate
  in the contrast name) and `px_fbx_report` + `px_fbx_glues_report`. `fn.rds_table` streams each table in a
  read-only session with a verified certificate (`RDS_*` keys; the password file is `RDS_CRED_FILE`). A
  contrast that was uploaded two times keeps its newest insert. Since 2026-12, `px_fbx_glues_report` keeps its
  batch ids in `molecule_batch_id` (no `srbnumber`). On 2026-12-01 it also kept its genes in `target_` and left
  `target` empty, and one target joined its two genes with `:`. `_glues_report` takes `target_` where `target`
  is empty, reads a `:` in a target as `;` and reads `molecule_batch_id` as `srbnumber`. The build splits a
  target at `;` only: with `:`, it looks for one gene with the joined name, and the page shows no volcano. The
  build finds the compound of an experiment from `srbnumber`: without it, the build drops every validation
  experiment of the table. The MS score is `-log10(p) × -logfc` on the
  significant, down-regulated rows of the main table: the formula of the platform's MSSCORE exports. A
  glues contrast gets no formula score; it keeps the score of an older FBX export from the archive, as in
  the last build. The validation MS score (one per target) comes from `px_ms_score_glues`. The plate dates
  come from `PX_DATES`, and from CDD for a new plate (see `PX_DATES_FROM_CDD` below). `PX_KEEP_UNDATED` also
  keeps the experiments that no source dates (see below). A build in this mode
  reads nothing from Dropbox. With config `UBI_REPORT_TABLE` (2026-12-02), `load_new_df` also reads the
  ubiquitinomics report and the sites of its experiments from `UBI_SITES_TABLE` (`load_rds_ubi`), for the
  Ubiquitinomics plots of the Compound tab (see "Tabs: Explorer and Compound").

**The association of a gene dot** (y; config `ASSOC_SOURCE: opentarget`, 2026-10-26) is the
`px_ms_score_glues` value for a validation target, else the value in the RDS `opentarget` table, else 0. The
FBX MSSCORE exports hold the same `opentarget` values. `ASSOC_SOURCE: ot_cache` gives the old y (the highest
`OT_CACHE` overall_score). The disease-area colours always come from `OT_CACHE`.

**The MS score of a gene dot** (z; user decision 2026-10-26) is the validation score for a validation
target, else the highest FBX score, else the highest April-May (`df_raw`) score, else 0, on the raw scale
(0 to about 212). The hover names the source. The z values do not change: the MS slider filters each
experiment by its own score, and a target's experiments on its validation plates use its validation score.
The top of the z axis sits a little above the highest gene that shows, pins included (config `Z_FIT_PAD`,
default 0.05 of the span; `null` fits all genes). It changes with the filters, so the plot then stretches.
- **`dropbox`** (also when the key is absent) — the `FBX_DIR` / `VALIDATION_DIR` tranche folders, as before.

The database has no date column yet, and it lacks some older experiments. `px.build_px_archive` reads
Dropbox one time and writes two things:

- `PX_DATES` (`data/PX_dates.csv`): one row per experiment of the last Dropbox build, with `uniquecontrast`,
  `molecule_batch_id`, `plate`, `date` and `source`. The RDS mode keeps the FBX experiments in this file. A
  new database experiment shows only when it has a date (a row here, the CDD date below, or later a
  datestamp in the database).
- `PX_ARCHIVE_DIR` (`data/px_archive/`): the FBX rows (measure, report, MS score) of the experiments that
  the database lacks, and the exported MS score rows of the experiments that only the glues tables hold.
  If a contrast is in both, the database wins.

**CDD dates (`PX_DATES_FROM_CDD: true`, 2026-11-19; absent = false).** `PX_DATES` knows only the experiments
of the last Dropbox build, so the build skipped every newer database experiment (1,194 on 2026-11-19). With
the key on, a database experiment that `PX_DATES` does not date takes the `Date` readout of its (batch, plate)
pair in the CDD protocol `CDD_PX_PROTOCOL` (121861, `MSData - Proteomics activities`; GET only, with
`CDD_VAULT` and `CDD_TOKEN_FILE`). The match is the exact pair, then the `PwNN` plate inside the name, then
the DG plate at the start of the name (`DG45VDA01KO` -> `DG45_A01`, `DG38_A01_Pw193` -> `DG38_A01`; 2026-12-09:
CDD lists the batch of a DG validation experiment only on its primary DG plate, and lists some batches of a DG
primary plate only under the DG name; on 2026-12-09 this dated 9 validation and 2 primary experiments more)
(`fn.fbx_dates`, `fn.cdd_pair_value`, `fn.cdd_px_sources`; the helpers of MS_ML, plus the DG plate). A new plate of these
experiments takes their CDD day; a plate that `PX_DATES` dates keeps that date, and `PLATE_DATE_OVERRIDES`
still wins. On 2026-11-19 this added 823 experiments on 20 new plates (2026-08-18: 18, 2026-10-07: 2). A
`PX_DATES` day is the Dropbox export day of the plate. The CDD `Date` is a batch date (one value for a group
of plates, so neither the screen day nor the export day), but the database inserted these plates after the
2026-08-14 plates and before the 2026-10-06 plates, so 2026-08-18 sorts them in the right place. The page
shows the new experiments after a build with `IFACE_OVERWRITE: true`.

**Experiments with no date (`PX_KEEP_UNDATED: true`, 2026-12-09; absent = false).** The build also keeps a
database experiment that neither `PX_DATES` nor CDD dates. On a plate that has a date, the experiment shows
under that date. A plate with no date is not in `plate2date`. The Plates filter shows such a primary plate in a
"(no date)" block at the end, and such a validation plate in the validation block. A date entry (`SHOW_PLATE`,
`#Plate=YYYYMMDD`) never ticks a plate with no date. A plate name ticks it, and `validation` ticks every
validation plate. To give a plate a date, add it to `PLATE_DATE_OVERRIDES`. The MS score of a gene dot (z) is
its highest score over all experiments, so these experiments can also move the dots of the default view. On
2026-12-09 the key added 410 experiments (405 on validation plates, 5 on primary plates; 34 new plates with no
date) and moved 339 of the 11,359 gene dots up. The line `> RDS report: … database experiments without a date
kept` gives the count.

The steps are in `vignettes/RDS_extraction.ipynb`. To publish, use the CLI (see "Publish the interface").
To read any query result, use `fn.rds_query(sql, ...)`: the same read-only session and exact parse as
`fn.rds_table`, for example `SELECT * FROM px_ms_score_glues`. Filter `px_fbx_measure` (55M rows) with a
`WHERE` clause or a `LIMIT`.

### Notebook

Launch Jupyter **from the repo root** (the notebook's first cell `%cd ../.` sets the
working dir to the root so `import python.functions` resolves):

```bash
jupyter lab    # or: jupyter notebook
```

Open `vignettes/MS_Interface.ipynb` and run top to bottom.

- **`IFACE_OVERWRITE = True`** — rebuild the render inputs (`iface_df`, `compounds_df`,
  `meas`, `plate2date`) from the source tables and the FBX tranches, then save them to
  `IFACE_DIR` and render. The build writes the volcanoes and the thumbnails next to the HTML.
- **`IFACE_OVERWRITE = False`** — load the saved inputs and the saved compound panels, and render
  only (fast; skips the heavy combine cells). This path does not write volcanoes or thumbnails, so
  the output folder must already hold `interfaces/volcanoes_px/` and `interfaces/srb_png/`. It writes
  the Ubiquitinomics plots that `interfaces/ubiquitinomics_px/` does not hold yet.

All tunable parameters and data paths live in [`config/config.yaml`](config/config.yaml).
The notebook writes under `OUTPUT_DIR` (`output`, the same as the CLI default).

## Layout

| Path | Purpose |
|---|---|
| `python/functions.py` | Rendering engine + data-ingest/volcano helpers (`plot_3d_interface`, `load_proteomics_data`, `recompute_volcanoes`, the Dropbox readers `dbx_open` / `dbx_glob` / `dbx_push`, the RDS readers `rds_table` / `rds_query`, `ms_score_rows`, …) |
| `python/nb_edit.py` | Edit notebook cells without touching the other cells' outputs (copied from ADME_ML; can also insert new cells) |
| `python/prune_volcanoes.py` | Delete the volcano SVGs that the page does not use (dry run unless `--apply`; see "Publish the interface") |
| `vignettes/RDS_extraction.ipynb` | The Px data from RDS: connect, archive, load, build the interface inputs |
| `vignettes/MS_Interface.ipynb` | Step-by-step build + render driver |
| `config/config.yaml` | All parameters and data paths |
| `wiki/wiki.md` | Durable repo notes — read at session start |
| `CLAUDE.md` | Collaboration rules + local-only data policy |

## AWS — common commands

The interface is served from a **private EC2 box inside a VPC**, reachable only over the
FortiGate↔VPC Site-to-Site VPN. There is no public IP and **no SSH** — management is via
**SSM Session Manager**, file transfer via **S3 over the gateway endpoint**. The Terraform
stack lives in [`aws-vpn/`](aws-vpn/); the full runbook is
[`aws-vpn/instructions.md`](aws-vpn/instructions.md), decisions are in
[`docs/aws_docs.md`](docs/aws_docs.md).

Resource IDs are never hard-coded here — fetch them live from Terraform. Region is `eu-north-1`.

```bash
terraform -chdir=aws-vpn output            # all outputs
terraform -chdir=aws-vpn output -raw ec2_instance_id
terraform -chdir=aws-vpn output -raw webapp_url
```

### Prerequisites

```bash
aws configure                              # once — credentials + region eu-north-1
aws sts get-caller-identity                # verify the CLI is authenticated
```

Needs the `session-manager-plugin` installed alongside the AWS CLI. FortiClient VPN must be
connected for anything that talks to the box over HTTPS (the AWS API calls themselves do not
need the VPN).

> **Security:** `aws configure` stores a long-lived access key. To replace it with short-lived SSO
> credentials and MFA (IAM Identity Center), follow the local runbook `docs/pwd_security.md`
> (gitignored, so it exists only on the admin's machine).

### Access the instance

```bash
# interactive shell on the box
aws ssm start-session --region eu-north-1 \
  --target "$(terraform -chdir=aws-vpn output -raw ec2_instance_id)"

# one-off command without a shell
aws ssm send-command --region eu-north-1 \
  --instance-ids "$(terraform -chdir=aws-vpn output -raw ec2_instance_id)" \
  --document-name AWS-RunShellScript \
  --parameters 'commands=["systemctl status nginx --no-pager"]'

# read that command's output back
aws ssm get-command-invocation --region eu-north-1 \
  --command-id <COMMAND_ID> \
  --instance-id "$(terraform -chdir=aws-vpn output -raw ec2_instance_id)"
```

Useful on-box diagnostics: `systemctl status provision-webapp`,
`journalctl -u provision-webapp`, `ls /var/www/webapp/Px_interface/ /var/www/webapp/dev/Px_interface/`.

### Publish the interface (AWS or Dropbox)

**AWS: the dev site, then production (2026-11-09).** Real Px interface data can go on this box (see the note
under "Browse the interface"). One EC2 serves two sites, with the same username and password. Each site asks
for them on its login page (see "Browse the interface"):

| Site | URL | S3 prefix | EC2 folder |
|---|---|---|---|
| dev | `https://advantedge.seracbio.com/dev/Px_interface/` | `dev/interfaces/` | `/var/www/webapp/dev/Px_interface/` |
| production | `https://advantedge.seracbio.com/Px_interface/` | `interfaces/` | `/var/www/webapp/Px_interface/` |

A publish goes to the dev site. Production gets a build only through the promote step:

1. Build the interface and publish it to the dev site:

   ```bash
   python python/Px_interface.py --config config/config.yaml \
     --output_dir "https://advantedge.seracbio.com/dev/Px_interface/"
   ```

2. Check the dev site. The page shows a "DEV" tag at the top and "DEV - " in the tab title.
3. Push the same build to production (no build):

   ```bash
   python python/Px_interface.py --config config/config.yaml --promote
   ```

The promote first runs a dry-run `aws s3 sync` of the local build against the dev prefix. If a file is new or
changed after the dev publish, the promote stops. Then publish to the dev site and check it again. Thus
production gets only the build that you checked. The promote cannot copy the files inside S3, because the
bucket refuses object reads from outside the VPC. Thus it uploads the changed files from the local build, as
the publish does. `--output_dir` with the production URL stops the CLI.

The page finds the dev path (from `PUBLISH_DEV_URL`) when it loads, so the same build shows the tag only on
the dev site.

**AWS from the notebook** (2026-11-03; dev site 2026-11-09). In `vignettes/MS_Interface.ipynb`, the publish cell
after the build cell calls the same `publish_interface` and goes to the dev site. The next cell promotes to
production. Both push `OUTPUT_DIR/interfaces`, so keep `OUTPUT_DIR` equal to `PUBLISH_STAGE_DIR`. The kernel
keeps the data:

- After a change to the page code only, run the build cell and the publish cell again.
- After a change to the data code (for example the MS score rule), run the data and output cells again first.
- To promote, set `PROMOTE = True` in the promote cell, run the cell, then set it back to `False`.

"Run All" also runs the publish cell (to the dev site). With `PROMOTE = False`, it does not promote.

**Dropbox ML folder (two commands).** The cluster has no Dropbox folder to write into. Build into the local
`output` folder, then copy `output/interfaces` to Dropbox with rclone (quote the path: it contains spaces):

```bash
python python/Px_interface.py --config config/config.yaml --output_dir output
rclone copy output/interfaces "dropbox:Serac_team/4_Data_Sciences/15_ML/interfaces" --checksum --transfers 32
```

The folder holds about 13,000 small files (volcanoes and thumbnails), and Dropbox limits the write operations
in the team space. `--checksum` skips each file that Dropbox already holds with the same content. Without it,
rclone uploads each file again, because Dropbox cannot change a file time. `--transfers 32` commits the uploads
in batches of 32, not 4. On `too_many_requests`, rclone waits and tries again. A second run completes a
stopped copy.

> **CAUTION:** `rclone copy` replaces each file of the same name in the Dropbox folder (for example the HTML).
> It does not delete the other files.

On a laptop with the Dropbox client, one command does the same: set `--output_dir` to the Dropbox folder
`".../Serac Biosciences Dropbox/Serac_team/4_Data_Sciences/15_ML"`.

**Remove the unused volcano images (after a publish with new data).** The volcano file names carry a hash of
their data (2026-10-23), so each data change renders new files and leaves the old ones. The same applies to
the gene-search position files in `volcanoes_px/gpos/` (2026-11-04). The publish never deletes. After the new
page works, remove the old files with `python/prune_volcanoes.py`:

```bash
python python/prune_volcanoes.py output/interfaces --s3 --target dev             # dry run: counts only
python python/prune_volcanoes.py output/interfaces --s3 --target dev --apply     # delete: the local folder, S3, then the box
python python/prune_volcanoes.py output/interfaces --s3 --target prod --apply    # after the promote
```

Without `--s3`, it changes only the local folder. `--target` selects the site (default `dev`). Prune production
only after the promote. Before the promote, production uses the old files, and the script stops because the
production `data.js` is different. The script finds the image names in the page (HTML and
`data.js`) and deletes only the `volcanoes_px` SVGs that the page does not use. It uses the publish targets
(`aws_publish_targets`) and deletes on S3 with `delete_objects`. Then it makes the box remove the same files
with an `aws s3 sync --delete` of `volcanoes_px/` only. It stops before any delete in these conditions:

- The page is older than `python/functions.py`.
- The page uses a file that the local folder or S3 lacks.
- The `data.js` on S3 or on the box has another size (the published page is not this page).

The bucket keeps a deleted file as an old version for `interface_noncurrent_days` (`aws-vpn/s3.tf`).

The script does not touch `interfaces/ubiquitinomics_px/` (the Ubiquitinomics plots of the Compound tab). Their
names also carry a hash, so a data change leaves the old files there.

> **CAUTION:** `--apply` deletes files. Run the dry run first, and check the new page before you delete.

When `--output_dir` is the config `PUBLISH_DEV_URL`, the CLI:

1. Finds the bucket (from the AWS account) and the EC2 (by its `Name` tag), and checks that SSM is
   Online. It does this before the build, so a problem stops it in seconds.
2. Builds in `PUBLISH_STAGE_DIR` (default `output`), as a normal build does.
3. Runs `aws s3 sync` from `interfaces/` to `s3://<bucket>/dev/interfaces/`. The sync sends only the
   changed files, and it skips the build-only files in `PUBLISH_EXCLUDE`.
4. Sends one SSM command. The EC2 first makes sure that nginx asks for the password at the site path
   (without it: HTTP 401 in production, or a 302 to the dev login page). If not, it stops and copies nothing. Then it copies the files into
   `/var/www/webapp/dev/Px_interface/`, the HTML last, and sets the nginx owner and the file modes.

`--promote` does steps 1, 3 and 4 for production (`interfaces/`, `/var/www/webapp/Px_interface/`), after the
dry-run check. The CLI prints counts only, because the file names hold compound IDs. It needs AWS credentials that
can write to the bucket and send SSM commands. It does not need the VPN. The `PUBLISH_*` keys in
`config/config.yaml` hold the settings.

### Move files to the instance

The publish command above does these two steps for the interface. Use them by hand for other files.

SSM Session Manager has no native file transfer. Stage through the **interface S3 bucket** —
the instance role already has read access, and traffic stays on the S3 gateway endpoint.

```bash
BUCKET=$(terraform -chdir=aws-vpn output -raw interface_bucket)
IID=$(terraform -chdir=aws-vpn output -raw ec2_instance_id)

# 1. laptop -> S3
aws s3 sync tmp/out/interfaces/ "s3://$BUCKET/interfaces/" --region eu-north-1

# 2. S3 -> box (the boot script does the same sync, so a reboot also works)
#    --exact-timestamps: else the sync skips a changed file of the same size, for example a new HTML
aws ssm send-command --region eu-north-1 --instance-ids "$IID" \
  --document-name AWS-RunShellScript \
  --parameters "commands=[\"aws s3 sync s3://$BUCKET/interfaces/ /var/www/webapp/Px_interface/ --region eu-north-1 --exact-timestamps\",\"chown -R root:nginx /var/www/webapp\"]"
```

For a **small** file (< ~100 KB) and no S3 round-trip, base64 it into a `send-command`
instead. Anything larger must go through S3.

**Bucket rules** (`aws-vpn/s3.tf`): only the EC2 can read files from the bucket, because the bucket
policy denies `s3:GetObject` unless the request comes through the VPC's S3 gateway endpoint. From your
laptop you can list and write, but `aws s3 cp s3://…`, `head-object` and console downloads fail with
`AccessDenied`. S3 deletes an old (replaced or deleted) file version after `interface_noncurrent_days`
(7) days.

To pull a file **off** the box, use the base64 method above in reverse: print the file as base64 in a
`send-command`, and decode the output locally. This works only for a small file.

### Check the stack is healthy

```bash
bash aws-vpn/healthcheck.sh     # read-only: EC2, SSM, VPC endpoints, VPN tunnels, nginx
```

Expect `7 ok / 0 fail`. Tunnels reading `1/2 UP` is normal (one active, one standby).

### Rebuild / change the infrastructure

```bash
cd aws-vpn
terraform init -backend-config=backend.hcl   # -reconfigure if the backend changed
terraform validate
terraform plan                                # always read the plan first
terraform apply
```

Two files must exist locally before an apply (both gitignored, neither is in the repo):

- **`aws-vpn/backend.hcl`** — remote state bucket + lock table; copy
  `backend.hcl.example` and fill from `terraform -chdir=aws-vpn/bootstrap output`.
  Without it, `init` fails with "file could not be read".
- **`~/.serac_aws`** — one line, `serac_user:$2y$…`, created with
  `htpasswd -nB serac_user > ~/.serac_aws && chmod 600 ~/.serac_aws` (it asks for the password from
  1Password two times, so the password does not go into the shell history). Without it the placeholder
  hash is baked in and nginx returns **HTTP 500** after the password prompt.

**Change the interface login** (user name and password). `~/.serac_aws` holds only a bcrypt hash
of the password. Nobody can get the password back from it, so keep the password in 1Password.

1. In 1Password, make a random password of 20 or more characters, and save it.
2. `cp -p ~/.serac_aws ~/.serac_aws.bak`, then `htpasswd -nB <user> > ~/.serac_aws && chmod 600 ~/.serac_aws`.
   It asks for the password two times: paste it from 1Password. Keep the default cost (`-B` = 05):
   nginx checks the hash on each file request, and on the box cost 10 takes 61 ms a file (cost 05: 2 ms).
3. `terraform plan` (expect `aws_ssm_parameter.htpasswd` to change in place), then `terraform apply`.
   The apply writes the new line to the SSM parameter `/<project>/webapp/htpasswd`.
4. The box reads that parameter only at boot. If the apply did not replace the EC2, run the boot
   steps again (they read the parameters, sync from S3 and restart nginx; about one minute):
   ```bash
   IID=$(terraform output -raw ec2_instance_id)
   CID=$(aws ssm send-command --region eu-north-1 --instance-ids "$IID" --document-name AWS-RunShellScript \
     --parameters 'commands=["systemctl restart provision-webapp"]' --query Command.CommandId --output text)
   sleep 90; aws ssm get-command-invocation --region eu-north-1 --instance-id "$IID" --command-id "$CID" \
     --query Status --output text    # Success
   ```
5. Log in from a private browser window, then tell the users.

> **An `apply` that touches `user_data` or the private IP REPLACES the EC2.** The replacement
> re-provisions itself from S3 at boot, so upload the interface to S3 *before* applying.
>
> **Keep the AMI pinned** (`ec2_ami_id` in `terraform.tfvars`). A floating `most_recent`
> AL2023 once shipped a broken SSM agent and locked the box out — nginx kept serving while
> management was dead. When bumping the pin, confirm `SSM ping: Online` before trusting it.

### Tear down

```bash
cd aws-vpn && terraform destroy              # main stack
cd aws-vpn/bootstrap && terraform destroy    # only when done with the project entirely
```

The state bucket and lock table carry `prevent_destroy = true` — remove those lifecycle
blocks first or the bootstrap destroy errors out.

### Browse the interface

```bash
terraform -chdir=aws-vpn output -raw webapp_url    # https://advantedge.seracbio.com/Px_interface/
terraform -chdir=aws-vpn output -raw ec2_private_ip # fallback if DNS isn't forwarded yet
```

Requires the VPN connected, then the login page (`serac_user` + the shared password). The
self-signed cert warning is expected; install the CA from
`terraform -chdir=aws-vpn output -raw tls_cert_pem` to silence it.

**The login pages (2026-12-09).** Each site shows a login page in place of the browser's sign-in box,
because 1Password can fill a form in a page but not the browser's box: `/login` for production, `/dev/login`
for the dev site. Both use the same username and password, and both show the Serac photo and logo.
1. In 1Password, add `https://advantedge.seracbio.com/login` and `https://advantedge.seracbio.com/dev/login`
   as websites of the login item.
2. Open a page of a site. The login page opens, and 1Password shows its "Sign in" prompt. Press Enter.
3. The page that you asked for opens, with its `#` link part.

Each site has its own sign-in, so a sign-in on production does not open the dev site. A sign-in lasts 12 hours
(Terraform variable `login_hours`), and a server restart ends all sign-ins. `/logout` and `/dev/logout` sign out.
The server side is in `aws-vpn/instructions.md` (Step 8).

The page shows a spinner while it loads, and it shows the interface only when the interface is
ready. nginx compresses the HTML, JS and SVG files (gzip), so a load moves about 25 MB, not the
112 MB on disk (`Serac_Px_interface_data.js` is 104 MB on disk and about 22 MB on the VPN).

**Link to plates.** Add `#Plate=` to the URL. The entries follow the `SHOW_PLATE` rule, with commas
between entries:

| Link | Plates ticked |
|---|---|
| `…/Px_interface/#Plate=20261006` | the date block 2026-10-06 (primary plates) |
| `…/Px_interface/#Plate=validation` | all validation plates |
| `…/Px_interface/#Plate=validation20261006` | the validation stems first dated 2026-10-06 |
| `…/Px_interface/#Plate=20261006,validation20261006` | both blocks |
| `…/Px_interface/#Plate=Pw50,Pw63` | these plates only |

A plate name matches in any case, and the spaces at a comma do not matter (`#Plate=DG31_A01, dg31_a02`,
2026-12-03). A link with a plate that matches also ticks the "Explorer plates" box of the Compound tab (see
"Tabs: Explorer and Compound"). To open that tab, add `Tab=Compound`, e.g.
`…/Px_interface/#Tab=Compound&Plate=DG31_A01,DG31_A02,DG30_B02`.

Add `&Labels=false` to start with the Labels eye shut (only FBXO31-dependent and pinned genes keep
their labels), e.g. `…/Px_interface/#Plate=20261006&Labels=false`; `Labels=true` opens the eye. The
link wins over the config default (`LABELS_ON`).

Add `&Other=false` to hide the "other" genes, as a click on the "other" legend key does. The "FBXO31
independent" box starts unticked (`FBXO31_INDEPENDENT_TICKED: false`), so only the FBXO31-dependent genes
show, e.g. `…/Px_interface/#Plate=validation20261006&Other=false`. `Other=true` shows the "other" genes
again. The key acts in the V colour mode (the default). The **Link** button writes `other=false` while
the "other" genes are hidden.

**Pin a list of genes** (2026-11-25). Paste a list of names into the box "search or paste a list to pin…",
for example `BRAF, EGFR`. Commas, semicolons, spaces or new lines can separate the names. The page pins every
gene or compound of the list that it holds, with the same rule as Enter: the exact name, in any case. A note
under the box gives the count and the names that it did not find, for example "3 of 4 pinned · not found: XYZ".
A pin shows even when the filters hide the gene. One name with no separator works as before (suggestions).

**Find a gene in the volcanoes** (2026-11-04). Click a ligand image in the compound panel to pin its
volcanoes. A search box then shows under the ligand row:

1. Type a gene name, then push Enter (or click a suggestion, or **Pin**).
2. The gene shows on every volcano like a hit: a red dot (logfc < 0) or a blue dot (logfc > 0), with its name.
3. Hover the dot to see its logfc and p-value. The values are approximate (logfc to about ±0.03), because
   the files keep 1 byte for each axis.
4. Remove a gene with its ×, or remove all with **clear**.

The pinned genes stay when you pin another ligand or another gene. A volcano that does not measure a pinned
gene shows "not measured: …". The build writes one small position file per volcano
(`volcanoes_px/gpos/`, about 250 MB for the 7,200 volcanoes) when config `VOLCANO_GENE_SEARCH: true`.

**Save a volcano.** The icon at the top right of each volcano saves a PNG of it as shown: a title (gene,
compound, plate, condition), the ring and the pinned genes. On the Dropbox copy (`file://`), the browser
does not let the page make the PNG, so the icon opens the volcano image instead. The ubiquitinomics plots of the
Compound tab have the same icon.

**Save the plot** (2026-11-25). The icon at the end of the Display row (after the Labels eye) saves the
Explorer plot as a PNG image. The image shows the plot as you see it, in 2D or 3D: the dots, the gene labels,
the gene legend and the size key. It has 300 dpi at the screen size (config `PNG_DPI`) and a white background,
and the page removes the empty margin. The browser asks for the file name first. Then the page makes the image,
in about 3 to 4 s on the full data. The file name is `Px_explorer_2D_<YYYYMMDD>_<HHMM>.png` (or `3D`). A browser
without a save dialog (Firefox, Safari) downloads the file. The icon also works on the Dropbox copy (`file://`).
The Plotly buttons (camera, zoom, pan, rotation, home) show just above the size key when the mouse is on the
plot. Their tips open upward. The camera button saves **the plot only** (the axes, the dots and the gene
labels, with no gene legend and no size key), also at 300 dpi: `Px_explorer_2D_plot_<YYYYMMDD>_<HHMM>.png`.
In 3D, the image cuts the cube where the screen view cuts it. Zoom out before you save to get the full cube.

**Tabs: Explorer and Compound** (2026-11-12). The bar at the
top of the page has two tabs. A click changes the view immediately; each tab keeps its state. Explorer is the plot
with its panels. Compound is a table with one row per Molecule-Batch ID and gene:

- **Tested targets** (listed first): each gene that the validation reports of the batch name as the target.
- **Significant pairs**: each gene that an experiment of the batch significantly down-modulated (the hits of the
  Explorer panel; about 374,000 rows). Where the data has no batch ID, the row shows the compound ID.
- **"-" rows** (2026-12-09, user request): one row for each batch with no hit at all, with "-" in the gene
  column. A batch has a hit when one of its experiments has a significant-down gene and a REPORT activity that is
  not Silent. A "-" row shows only when the **Silent** Activity box is ticked, so it does not show at load (config
  `ACTIVITY_DEFAULTS`). Its open row shows the volcanoes of the batch on the ticked plate kinds, with no ring. The
  controls, the contaminants, the tested-target batches and the compounds outside the library get no "-" row.
  Config `COMPOUND_SILENT_ROWS: false` removes the "-" rows and their volcanoes from the build.

| Column | Source | It shows |
|---|---|---|
| Primary | the plates | a green tick: the compound has an experiment on a primary-screen plate for the gene (any batch); a red cross: none |
| WT, KO_1, KO_2, BIND_1, BIND_2, UBI | the validation report (`px_fbx_glues_report`, 2026-12-01) | a green tick: YES; a yellow hourglass: IN PROGRESS; a red cross: NO |
| SHARED | the validation report | as WT |
| Next step, Comment | the validation report | the text (empty when the report has none) |

The report has one row per experiment (WT, KO, BIND …) of a batch, and these rows can disagree. A status is YES
when one row of the batch says YES, else IN PROGRESS when one row says so, else NO. A text joins the different
texts with ` | `. A significant pair has no report row, so its report cells are empty.

The filter area above the table:

- **Plates**: tick "primary", "validation" or both. "primary" shows the rows whose gene went down significantly
  in a primary-screen experiment of the batch. "validation" shows only the rows with a ✓ in a status column
  other than Primary (a YES in the validation report; 2026-12-09, user request: no row with only Primary ✓). A
  row with only crosses or hourglasses there does not show. With both boxes ticked, "primary" still adds its
  rows, so untick "primary" to see only the validated rows. An open row shows the volcanoes of the ticked
  plate kinds, but "validation" also shows the primary-screen volcanoes (2026-12-09, user request): "validation"
  alone shows the validation and the primary-screen volcanoes, and "primary" alone shows only the primary-screen
  volcanoes. As in Explorer, the primary-screen volcano leads each validation stem. The status columns do not
  change.
- **Explorer plates** (2026-12-03): tick it to show only the rows whose gene went down significantly on a plate
  that the Explorer Plates filter ticks. For example, tick the date block of a new screen in Explorer. The label
  shows the number of these plates. The hit must also be of a ticked plate kind and have a ticked activity level.
  For "validation" (a row with a validation ✓ only), a tested-target experiment on such a plate also counts. An open row then shows only the
  volcanoes of these plates. The box starts unticked (all plates, as before). A link with `Plate=` ticks it (see
  "Link to plates"). If Explorer ticks no plate, no row shows, the same as in Explorer.
- **Compounds: devalidated**: untick it to hide the rows of the compounds in the devalidated list (the
  compounds that Explorer calls "FBXO31 independent"). It starts as the Explorer Validation filter, which is
  ticked by default. The box does not show when the page has no devalidated compound.
- **Activity**: the levels of the Explorer Activity filter, ticked as in Explorer at load (config
  `ACTIVITY_DEFAULTS`). A row shows when one of its hits on a ticked plate kind has a ticked level. For
  "validation", the experiments of a tested target also count. As in Explorer, a condition where the gene is not
  significant does not count. The last box, "no level", is for a hit that has no activity in its report, and
  for a tested target that has no experiment in the page. Untick it to hide these rows. It starts ticked
  (config `ACTIVITY_NO_LEVEL`). "all" and "none" tick or clear all boxes, "no level" too. The "Silent" box
  shows the "-" rows (the batches with no hit). "validation" keeps a "-" row that has a validation-plate
  experiment. A sort on the gene column puts the "-" rows last.
- **Targets**: a toggle with two positions. "all" shows every gene (no filter). "🔥" shows only the rows of the
  hot targets: the genes of the CSV in config `HOT_TARGETS` (column `genes`, any case), with their compounds. The
  toggle starts on "all". It does not show when no hot target is in the page.
- A thin `|` divides the sections of the filter line, as in the Explorer Display row.
- **Search**: the table keeps the rows that hold each word, for example `-002 BTK` (batch 002, gene BTK).
- **Pin** (2026-12-04): the search also pins names as chips, as the Explorer PIN/HIDE box does. Type a name, then
  push Enter or click a suggestion. The suggestions are the genes, the Molecule-Batch IDs, the compounds (all
  their batches), the plates and the plate dates of the page, with a tag for each kind that is not a gene. A
  date also works as `YYYYMMDD`, and it pins the plates of its date block (no validation plate). Paste a list
  (commas, spaces or new lines between the names) to pin every exact name, in any case; the list under the
  search tells how many it pinned and which names it did not find. The chips show under the search, with ×
  and **clear**. A row shows when it matches any chip: its gene, its batch, its compound, or a significant hit
  of its batch on a pinned plate (of a ticked kind and level). The typed text, the boxes and the toggle still
  apply. An open row that matched through a pinned plate shows only the volcanoes of the pinned plates; a row
  that matched through another chip shows all its volcanoes. The chips are not the Explorer pins, and a link
  does not hold them.
- **Pages**: 100 rows per page (config `COMPOUND_TABLE_PAGE_SIZE`), with ◀ and ▶. The count shows the rows that
  pass, and the rows that the filters hide.

- Click a column title to sort the table. Click it again to reverse the order. The first sort of a text column
  takes about 0.5 s on the full table. A status column puts the ticks first, then the hourglasses, the crosses
  and the empty cells. Next step and Comment sort as text, with the empty cells last.
- Click the arrow at the left of a row to show the volcanoes of the compound for the gene on the ticked
  plates. A search bar under the arrow works as in Explorer: the pinned genes show in every open volcano and in
  Explorer.
- **Ubiquitinomics** (2026-12-02). When the batch of an open row has ubiquitinomics experiments, the row shows a
  PROTEOMICS bar above the volcanoes and an UBIQUITINOMICS bar under them, with one plot for each experiment
  against DMSO of the batch. The plots show log2(foldchange) against log10(Standard Error), the shortest time
  first. The title is the batch and the time point, with ` · Bz` for an experiment with Bz. The blue points are
  the significant sites that went up. Red points and labels show the sites of the row's gene. Point at one to
  see its site name, logfc and standard error. Point at a blue point to see its site name. The pinned genes of
  the search bar show in dark blue. A plot without a site of the row's gene or of a pinned gene shows
  "no site: …" with the gene names. A row of a batch
  without ubiquitinomics experiments shows no bar. The icon at the top right of a plot saves a PNG of it as shown,
  as for a volcano (2026-12-09). The first title line is the row's gene. The second line is "Ubiquitinomics", the
  batch and the time point. The PNG shows the sites of the row's gene and of the pinned genes.
- Point at a Molecule-Batch ID to see the structure of the compound (the same image as in Explorer).
- To open a compound from Explorer, click-pin it in the compound panel, then click the Compound tab. The
  search then holds the compound and the gene, the chips are cleared, and their rows are open.
- A link with `#Tab=Compound` opens the Compound tab, e.g. `…/Px_interface/#Tab=Compound`.

Config `COMPOUND_TABLE_COLUMNS` sets the status columns and their order (default `[Primary, WT, KO_1, KO_2,
BIND_1, BIND_2, UBI, SHARED]`). A report column name (WT, KO_1, KO_2, BIND_1, BIND_2, UBI, SHARED, any case)
takes its value from the report. Primary and any other name come from the plates (a validation plate suffix).
The list has no MLN column since 2026-12-07. To show it again, add `MLN` to the list. It shows a green tick when
the same batch has a validation plate with the suffix MLN for the gene, and a red cross when it has none.
Next step and Comment always come last. The page builds the significant rows from the panel data when the tab
opens (about 1 s on the full data), so they need no extra download. The tested targets and their report values
need a build with `IFACE_OVERWRITE: true`, which writes `IFACE_DIR/compound_table.parquet`. A build from an older
checkpoint prints a note and leaves the report cells empty.

The Ubiquitinomics plots need `PX_SOURCE: rds`, config `UBI_REPORT_TABLE` (`px_ubiquitinomics_glues_report`) and
`UBI_SITES_TABLE` (`px_ubiquitinomics`), and one build with `IFACE_OVERWRITE: true`. That build writes
`IFACE_DIR/ubi_experiments.parquet` and `ubi_sites.parquet`, and a build from the checkpoint reads them back.
An empty `UBI_REPORT_TABLE` gives no section. The report has one row per experiment, batch and time point. When
an experiment and batch have two rows, the newest insert wins, and the report time point wins over a time in the
experiment name. Each build writes one SVG and one site-position file (`upos/`) per experiment in
`interfaces/ubiquitinomics_px/`. The file names carry a hash of the data, so a build renders only the new plots.
On 2026-12-02, the 35 plots (29 experiments) took 15 s to render, and their files took about 35 MB (34 MB of
site files). The page loads a site file only when a row shows its plot. The gene search also lists the genes that only the ubiquitinomics plots hold.

The browser does not send the part after `#` to the server, so the link needs no server change.
It also works on the Dropbox copy (`Serac_Px_interface.html#Plate=…`). A changed link in an open tab
applies at once. If no plate matches, the page keeps its default plates and the Session note tells
you. The **Link** button copies the full view (exact plates, pins, hides, colour mode and, when it
differs from the config default, the Labels eye). When the Compound tab "Explorer plates" box is unticked, the
Link button adds `cp=0`, so the link does not tick that box.

> **You can put real Px interface files on this box** (decision of 2026-10-01). Three controls
> protect them: the box is reachable only over the VPN (no public IP), nginx asks for the
> Basic-Auth password (shared through 1Password), and TLS encrypts the traffic. All users share
> one password, so the logs cannot show which person opened the interface. M365 SSO stays the
> upgrade for that. This rule applies to the Px interface only. The assistant still never reads
> real data (see [CLAUDE.md](CLAUDE.md)).

### PostgreSQL RDS (`aws-rds/`)

Two private PostgreSQL 18.3 databases run in the VPN VPC. They share two subnets (`172.20.6.0/24`,
`172.20.7.0/24`), one security group and one parameter group (`rds.force_ssl=1`). A change to one of
those three changes both databases.

| | `px-seracbio-prod` | `px-seracbio-dev` |
|---|---|---|
| Content | a copy of `seracbio-prod` (real data), restored from a snapshot (`restore.tf`) | empty, made new (`dev.tf`) |
| Class and storage | `db.m7g.large`, 600 GB gp3, Multi-AZ | `db.t4g.micro`, 20 GB gp3, single-AZ |
| Deletion protection | on | off, because dev is disposable |
| Login | user `seracbio`, database `postgres`, port 5432 | the same |
| Password file | `~/.px_db_password` | `~/.px_db_dev_password` |
| Test script | `python/20261001_test_prod_connect.py` | `python/20261001_test_dev_connect.py` |

`aws-rds/` is a **separate Terraform stack**. It reads the VPC and the VPN gateway, but it does not
manage them, so a destroy of `aws-rds/` cannot touch `aws-vpn/`. Port 5432 accepts only the office LAN
and the FortiClient pool. The server refuses connections without TLS.

```bash
cd aws-rds
cp ../aws-vpn/backend.hcl .                  # same bucket + lock table, own state key
terraform init -backend-config=backend.hcl
terraform plan -out=tfplan                   # read the plan first
terraform apply tfplan
terraform output                             # restored_endpoint, dev_endpoint, ...
```

**Passwords.** Each database has one fixed password, shared through 1Password. RDS does not rotate it.
The password file holds one line, `user:password`. Terraform and the test scripts read it. Use printable
ASCII, 8 to 128 characters, and never `/`, `@`, `"` or a space.

> **CAUTION — the passwords are in the Terraform state.** Anyone who can read the state bucket can read
> them. Keep that access narrow.

**Connect.** You need the VPN, `psycopg2-binary`, `global-bundle.pem` (repo root) and the password.
You do not need an AWS account, because the test scripts make no AWS call.

```bash
conda activate ML                                     # --prompt fails under `conda run` (stdin is closed)
python python/20261001_test_dev_connect.py            # reads ~/.px_db_dev_password
python python/20261001_test_dev_connect.py --prompt   # type the password instead
python python/20261001_test_prod_connect.py --prompt  # runs a query and prints the first 10 rows; --out file.csv
```

Each connection uses `sslmode=verify-full` with `global-bundle.pem`. Client settings (DBeaver, pgAdmin,
psql): host = the endpoint from `terraform -chdir=aws-rds output`, port 5432, database `postgres`, SSL
mode `verify-full`, root certificate `global-bundle.pem` (from a Windows client:
`\\wsl$\<distro>\<repo path>\global-bundle.pem`).

> **CAUTION — `px-seracbio-prod` holds real data.** Never write a query result into `python/` or another
> tracked folder: `uniquecontrast` holds compound identifiers.
>
> **CAUTION — tear down.** A `terraform destroy` removes both databases. To remove only dev, set
> `create_dev = false` and apply. Prod has deletion protection, so apply with
> `restore_deletion_protection = false` before a destroy. Each destroy keeps a final snapshot
> (`px-seracbio-prod-final`, `px-seracbio-dev-final`); delete it by hand when you do not need it.
> Without that snapshot, all data in the database is lost.

## Data policy

Chemistry data (SMILES, compound IDs, structures, screening results) **stays on this
machine** — see [CLAUDE.md](CLAUDE.md). `data/`, `output/`, and rendered `interfaces/`
are gitignored. The one exception is the Px interface publish to AWS (see "Publish the
interface").
